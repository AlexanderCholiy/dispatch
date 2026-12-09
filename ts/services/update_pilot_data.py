from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Union

import pandas as pd
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from tqdm import tqdm

from core.loggers import ts_logger
from ts.constants import PILOT_FILE, DB_CHUNK_UPDATE
from ts.models import AVRContractor, PilotProject, Pole


@dataclass
class PilotImportResult:
    """Результат выполнения импорта пилотных проектов."""
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)


class PilotProjectImporter:
    """Сервис для загрузки и обновления пилотных проектов из Excel."""

    REQUIRED_COLUMNS = {
        'Шифр опоры': 'pole_code',
        'Подрядчик': 'contractor_name',
        'Начало': 'start_date',
        'Завершение': 'end_date',
    }

    def __init__(self, file_path: Union[Path, str] = PILOT_FILE):
        self.file_path = Path(file_path)

    def run(self) -> PilotImportResult:
        """Запускает процесс чтения, валидации и сохранения данных."""
        result = PilotImportResult()

        if not self.file_path.exists():
            msg = f'Файл пилотных проектов не найден: {self.file_path}'
            ts_logger.error(msg)
            raise FileNotFoundError(msg)

        ts_logger.debug(f'Начат импорт пилотных проектов из {self.file_path}')

        df = self._read_and_validate_structure()
        if df.empty:
            ts_logger.warning('Файл пилотных проектов пуст, импорт завершен.')
            return result

        # Предзагрузка справочников в память
        poles_map, duplicate_pole_codes = (
            self._load_poles_map(df['pole_code'].unique())
        )
        contractors_map = {
            c.contractor_name: c
            for c in (
                AVRContractor.objects
                .filter(contractor_name__in=df['contractor_name'].unique())
            )
        }
        existing_pilots = {
            (p.pole_id, p.contractor_id): p
            for p in (
                PilotProject.objects.select_related('pole', 'contractor').all()
            )
        }

        to_create = []
        to_update = []
        seen_pairs = set()

        iterator = tqdm(
            df.itertuples(index=True),
            total=len(df),
            desc='Импорт пилотов',
            unit='строка',
            colour='blue',
            disable=not settings.DEBUG,
        )

        for row in iterator:
            excel_row_num = row.Index + 2
            pole_code = row.pole_code
            contractor_name = row.contractor_name
            start_date = row.start_date
            end_date = None if pd.isna(row.end_date) else row.end_date

            if not pole_code or not contractor_name or pd.isna(start_date):
                result.errors.append(
                    f'Строка {excel_row_num}: не заполнены обязательные поля '
                    '(Шифр, Подрядчик или Начало).'
                )
                continue

            if pole_code in duplicate_pole_codes:
                result.errors.append(
                    f'Строка {excel_row_num}: шифр «{pole_code}» привязан '
                    'к нескольким Pole в БД.'
                )
                continue

            pole = poles_map.get(pole_code)
            if not pole:
                result.errors.append(
                    f'Строка {excel_row_num}: '
                    f'опора «{pole_code}» не найдена в базе.'
                )
                continue

            contractor = contractors_map.get(contractor_name)
            if not contractor:
                result.errors.append(
                    f'Строка {excel_row_num}: '
                    f'подрядчик «{contractor_name}» не найден в базе.'
                )
                continue

            pair = (pole.id, contractor.id)
            if pair in seen_pairs:
                result.errors.append(
                    f'Строка {excel_row_num}: '
                    f'дубликат пары «{pole_code} — {contractor_name}» в файле.'
                )
                continue
            seen_pairs.add(pair)

            if pair in existing_pilots:
                pilot = existing_pilots[pair]
                if (
                    pilot.start_date == start_date
                    and pilot.end_date == end_date
                ):
                    result.skipped += 1
                    continue
                pilot.start_date = start_date
                pilot.end_date = end_date
                is_new = False
            else:
                pilot = PilotProject(
                    pole=pole,
                    contractor=contractor,
                    start_date=start_date,
                    end_date=end_date,
                )
                is_new = True

            try:
                pilot.full_clean()
            except ValidationError as exc:
                msg = '; '.join(exc.messages)
                result.errors.append(
                    f'Строка {excel_row_num} '
                    f'({pole_code} — {contractor_name}): {msg}'
                )
                continue

            if is_new:
                to_create.append(pilot)
            else:
                to_update.append(pilot)

        with transaction.atomic():
            if to_create:
                PilotProject.objects.bulk_create(
                    to_create, batch_size=DB_CHUNK_UPDATE
                )
            if to_update:
                PilotProject.objects.bulk_update(
                    to_update,
                    ['start_date', 'end_date'],
                    batch_size=DB_CHUNK_UPDATE
                )

        result.created = len(to_create)
        result.updated = len(to_update)

        ts_logger.info(
            f'Импорт пилотов завершен. Создано: {result.created}, '
            f'обновлено: {result.updated}, '
            f'пропущено без изменений: {result.skipped}, '
            f'ошибок: {len(result.errors)}.'
        )
        for err in result.errors:
            ts_logger.warning(f'[Импорт пилотов] {err}')

        return result

    def _read_and_validate_structure(self) -> pd.DataFrame:
        """Читает Excel, проверяет наличие колонок и приводит типы данных."""
        try:
            df = pd.read_excel(
                self.file_path,
                dtype={'Шифр опоры': str, 'Подрядчик': str},
            )
        except Exception:
            ts_logger.exception(f'Ошибка при чтении файла {self.file_path}')
            raise

        df.columns = [str(col).strip() for col in df.columns]

        missing_cols = set(self.REQUIRED_COLUMNS.keys()) - set(df.columns)
        if missing_cols:
            msg = (
                f'В файле {self.file_path.name} отсутствуют колонки: '
                f'{", ".join(missing_cols)}'
            )
            ts_logger.error(msg)
            raise ValueError(msg)

        df = (
            df[list(self.REQUIRED_COLUMNS.keys())]
            .rename(columns=self.REQUIRED_COLUMNS)
        )
        df.dropna(how='all', inplace=True)

        if df.empty:
            return df

        df['pole_code'] = df['pole_code'].fillna('').str.strip()
        df['contractor_name'] = df['contractor_name'].fillna('').str.strip()
        df['start_date'] = (
            pd.to_datetime(df['start_date'], dayfirst=True, errors='coerce')
            .dt.date
        )
        df['end_date'] = (
            pd.to_datetime(df['end_date'], dayfirst=True, errors='coerce')
            .dt.date
        )

        return df

    @staticmethod
    def _load_poles_map(pole_codes) -> tuple[dict, set]:
        """Загружает опоры в словарь и выявляет шифры с несколькими БС."""
        poles_map = {}
        duplicate_pole_codes = set()
        for pole in Pole.objects.filter(pole__in=pole_codes):
            if pole.pole in poles_map:
                duplicate_pole_codes.add(pole.pole)
            else:
                poles_map[pole.pole] = pole
        return poles_map, duplicate_pole_codes
