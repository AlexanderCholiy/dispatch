from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.constants import MAX_LG_DESCRIPTION, MAX_ST_DESCRIPTION
from emails.constants import MAX_EMAIL_LEN

from .constants import (
    MAX_PHONE_LEN,
    MAX_POLE_LEN,
    UNDEFINED_CASE,
    UNDEFINED_ID,
)


def get_default_contractor():
    contractor, _ = AVRContractor.objects.get_or_create(
        contractor_name=UNDEFINED_CASE,
        defaults={'is_excluded_from_contract': False}
    )
    return contractor.pk


def get_default_region():
    region, _ = Region.objects.get_or_create(region_en='Moscow')
    return region.pk


class PoleContractorEmail(models.Model):
    pole = models.ForeignKey(
        'Pole',
        on_delete=models.CASCADE,
        related_name='pole_emails',
        db_index=True
    )
    contractor = models.ForeignKey(
        'AVRContractor',
        on_delete=models.CASCADE,
        related_name='contractor_emails'
    )
    email = models.ForeignKey(
        'ContractorEmail',
        on_delete=models.CASCADE,
    )

    class Meta:
        unique_together = ('pole', 'contractor', 'email')
        verbose_name = 'АВР email подрядчика для опоры'
        verbose_name_plural = 'АВР emails подрядчиков для опор'


class PoleContractorPhone(models.Model):
    pole = models.ForeignKey(
        'Pole',
        on_delete=models.CASCADE,
        related_name='pole_phones',
        db_index=True
    )
    contractor = models.ForeignKey(
        'AVRContractor',
        on_delete=models.CASCADE,
        related_name='contractor_phones'
    )
    phone = models.ForeignKey('ContractorPhone', on_delete=models.CASCADE)

    class Meta:
        unique_together = ('pole', 'contractor', 'phone')
        verbose_name = 'АВР телефон подрядчика для опоры'
        verbose_name_plural = 'АВР телефоны подрядчиков для опор'


class ContractorEmail(models.Model):
    """Email адрес подрядчика."""
    email = models.EmailField(
        'email',
        max_length=MAX_EMAIL_LEN,
        unique=True,
        db_index=True,
    )

    class Meta:
        verbose_name = 'Email подрядчика'
        verbose_name_plural = 'Email подрядчиков'

    def __str__(self):
        return self.email


class ContractorPhone(models.Model):
    """Телефон подрядчика"""
    phone = models.CharField(
        'Телефон',
        max_length=MAX_PHONE_LEN,
        unique=True,
        db_index=True,
    )

    class Meta:
        verbose_name = 'Телефон подрядчика'
        verbose_name_plural = 'Телефоны подрядчиков'

    def __str__(self):
        return self.phone


class AVRContractor(models.Model):
    """Подрядчики ответственные за выполнение АВР на опорах."""
    contractor_name = models.CharField(
        'Подрядчик',
        max_length=MAX_ST_DESCRIPTION,
        unique=True,
    )
    is_excluded_from_contract = models.BooleanField('Исключен из договора')

    class Meta:
        verbose_name = 'подрядчик по АВР'
        verbose_name_plural = 'Подрядчики по АВР'

    def __str__(self):
        return self.contractor_name


class Region(models.Model):
    region_en = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        verbose_name='Регион',
        unique=True,
    )
    region_ru = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Регион (ru)',
    )
    rvr_email = models.ForeignKey(
        ContractorEmail,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='regions',
        verbose_name='Базовый Email подрядчика по РВР (по умолчанию)',
        db_index=True
    )
    macroregion = models.ForeignKey(
        'MacroRegion',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='regions',
        verbose_name='Макрорегион',
        db_index=True
    )
    responsible_manager = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        verbose_name='Ответстенный',
        null=True,
        blank=True,
        db_index=True
    )

    class Meta:
        verbose_name = 'регион'
        verbose_name_plural = 'Регионы'

    def __str__(self):
        return self.region_ru or self.region_en


class MacroRegion(models.Model):
    name = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        verbose_name='Макрорегион НБ',
        unique=True,
    )

    class Meta:
        verbose_name = 'макрорегион'
        verbose_name_plural = 'Макрорегионы'

    def __str__(self):
        return self.name


class Pole(models.Model):
    """Модель опоры TowerStore."""
    site_id = models.IntegerField(
        unique=True,
        null=False,
        verbose_name='ID опоры в TS'
    )
    pole = models.CharField(
        max_length=MAX_POLE_LEN,
        null=False,
        verbose_name='Шифр опоры',
        db_index=True,
    )
    bs_name = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        null=False,
        verbose_name='Базовая станция',
        db_index=True,
    )
    pole_status = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Статус опоры'
    )
    pole_latitude = models.FloatField(
        null=True,
        blank=True,
        verbose_name='Широта опоры'
    )
    pole_longtitude = models.FloatField(
        null=True,
        blank=True,
        verbose_name='Долгота опоры'
    )
    pole_height = models.FloatField(
        null=True,
        blank=True,
        verbose_name='Высота опоры'
    )
    region = models.ForeignKey(
        Region,
        on_delete=models.PROTECT,
        related_name='poles',
        verbose_name='Регион',
        default=get_default_region,
        db_index=True
    )
    address = models.CharField(
        max_length=MAX_LG_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Адрес'
    )
    infrastructure_company = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Инфраструктурная компания'
    )
    anchor_operator = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Якорный оператор'
    )
    avr_contractor = models.ForeignKey(
        'AVRContractor',
        on_delete=models.SET_DEFAULT,
        default=get_default_contractor,
        related_name='poles',
        verbose_name='Подрядчик по АВР',
        db_index=True
    )
    avr_emails = models.ManyToManyField(
        'ContractorEmail',
        through='PoleContractorEmail',
        related_name='poles',
        verbose_name='Emails подрядчиков АВР на опоре'
    )
    avr_phones = models.ManyToManyField(
        'ContractorPhone',
        through='PoleContractorPhone',
        related_name='poles',
        verbose_name='Телефоны подрядчиков АВР на опоре'
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['pole', 'bs_name'],
                name='unique_pole_ts'
            )
        ]
        verbose_name = 'опора TS'
        verbose_name_plural = 'Опоры TowerStore'

    @staticmethod
    def add_default_value():
        region, _ = Region.objects.get_or_create(
            region_en='Moscow'
        )
        pole, _ = Pole.objects.get_or_create(
            site_id=UNDEFINED_ID,
            defaults={
                'pole': UNDEFINED_CASE,
                'bs_name': UNDEFINED_CASE,
                'pole_status': None,
                'pole_latitude': None,
                'pole_longtitude': None,
                'pole_height': None,
                'region': region,
                'address': None,
                'infrastructure_company': None,
                'anchor_operator': None,
            },
        )
        return pole

    def __str__(self):
        return self.pole


class BaseStation(models.Model):
    """Базовые станции/оборудование."""
    asset_kit_id = models.IntegerField(
        unique=True,
        null=True,
        verbose_name='ID базовой станции в TS (EI.Размещённые арендаторы)',
    )
    bs_name = models.CharField(
        'Имя БС / оборудования',
        max_length=MAX_ST_DESCRIPTION,
        null=False,
        db_index=True
    )
    pole = models.ForeignKey(
        Pole,
        on_delete=models.CASCADE,
        related_name='base_stations',
        verbose_name='Связанная опора',
        db_index=True,
    )
    operator = models.ManyToManyField(
        'BaseStationOperator',
        related_name='base_stations',
        verbose_name='Операторы',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['pole', 'bs_name',],
                name='unique_base_station_ts'
            )
        ]
        verbose_name = 'базовая станция'
        verbose_name_plural = 'Базовые станции'

    def __str__(self):
        return self.bs_name


class BaseStationOperator(models.Model):
    """Операторы привязанные к базовым станциям."""
    operator_name = models.CharField(
        'Оператор',
        max_length=MAX_ST_DESCRIPTION,
    )
    operator_group = models.CharField(
        'Группа операторов',
        max_length=MAX_ST_DESCRIPTION,
        null=True,
        blank=True,
        db_index=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['operator_name', 'operator_group'],
                name='unique_operator_ts'
            )
        ]
        verbose_name = 'оператор БС'
        verbose_name_plural = 'Операторы на БС'

    def __str__(self):
        return self.operator_name


class BaseStationOperatorContract(models.Model):
    """Договорные условия оператора на конкретной БС."""
    base_station = models.ForeignKey(
        BaseStation,
        on_delete=models.CASCADE,
        related_name='operator_contracts',
        verbose_name='Базовая станция',
        db_index=True,
    )
    operator = models.ForeignKey(
        BaseStationOperator,
        on_delete=models.CASCADE,
        related_name='bs_contracts',
        verbose_name='Оператор',
        db_index=True,
    )
    sla_contract_deadline = models.IntegerField(
        'Срок устранения аварии по договору (мин)',
        null=True,
        blank=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['base_station', 'operator'],
                name='unique_bs_operator_contract',
            ),
        ]
        verbose_name = 'договор оператора на БС'
        verbose_name_plural = 'Договора операторов на БС'

    def __str__(self):
        sla = (
            f'{self.sla_contract_deadline} мин'
            if self.sla_contract_deadline is not None
            else 'SLA не задан'
        )
        return f'{self.base_station} — {self.operator} ({sla})'


class VolsContractor(models.Model):
    """Подрядчик ВОЛС."""
    name = models.CharField(
        'Имя подрядчика',
        max_length=MAX_ST_DESCRIPTION,
        unique=True,
        db_index=True
    )
    email = models.ManyToManyField(
        ContractorEmail,
        related_name='vols_contractors',
        verbose_name='Email адреса',
        blank=True
    )
    is_avr_contractor = models.BooleanField(
        'Выполняет работы по АВР',
        default=False,
    )

    class Meta:
        verbose_name = 'подрядчик ВОЛС'
        verbose_name_plural = 'Подрядчики ВОЛС'
        ordering = ('name',)

    def __str__(self):
        return self.name


class Vols(models.Model):
    """Волоконно-оптическая линия связи (ВОЛС)."""
    site_id = models.IntegerField(
        unique=True,
        null=False,
        verbose_name='ID ВОЛС в TS'
    )
    name = models.CharField(
        'Название ВОЛС',
        max_length=MAX_ST_DESCRIPTION,
        unique=True,
    )
    contractor = models.ForeignKey(
        VolsContractor,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='vols',
        verbose_name='Подрядчик ВОЛС',
    )
    base_stations = models.ManyToManyField(
        BaseStation,
        related_name='vols',
        verbose_name='Базовые станции',
        blank=True
    )

    class Meta:
        verbose_name = 'ВОЛС'
        verbose_name_plural = 'ВОЛСы'

    def __str__(self):
        return self.name


class PilotProject(models.Model):
    """Пилотные проекты подрядчиков на опорах."""
    pole = models.ForeignKey(
        Pole,
        on_delete=models.CASCADE,
        related_name='pilot_projects',
        verbose_name='Опора',
        db_index=True,
    )
    contractor = models.ForeignKey(
        AVRContractor,
        on_delete=models.PROTECT,
        related_name='pilot_projects',
        verbose_name='Подрядчик',
        db_index=True,
    )
    start_date = models.DateField(
        verbose_name='Дата начала пилота',
        db_index=True,
    )
    end_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='Дата завершения пилота',
        help_text='Если не заполнено — пилот действует по текущий момент',
        db_index=True,
    )

    class Meta:
        verbose_name = 'пилотный проект'
        verbose_name_plural = 'Пилотные проекты'
        ordering = ['-start_date', '-id']
        constraints = [
            # 1. Уникальность пары: опора + подрядчик
            models.UniqueConstraint(
                fields=['pole', 'contractor'],
                name='unique_pole_contractor_pilot',
            ),
            # 2. На одной опоре не может быть двух пилотов с одинаковой датой
            # начала
            models.UniqueConstraint(
                fields=['pole', 'start_date'],
                name='unique_pole_pilot_start_date',
            ),
            # 3. На одной опоре не может быть двух пилотов с одинаковой датой
            # завершения
            models.UniqueConstraint(
                fields=['pole', 'end_date'],
                condition=Q(end_date__isnull=False),
                name='unique_pole_pilot_end_date',
            ),
            # 4. На одной опоре не может быть двух бессрочных (активных)
            # пилотов одновременно
            models.UniqueConstraint(
                fields=['pole'],
                condition=Q(end_date__isnull=True),
                name='unique_active_pilot_per_pole',
            ),
            # 5. Дата завершения не может быть раньше даты начала
            models.CheckConstraint(
                check=(
                    Q(end_date__isnull=True)
                    | Q(end_date__gte=models.F('start_date'))
                ),
                name='pilot_end_date_after_start_date',
            ),
        ]

    def clean(self):
        super().clean()

        if (
            self.end_date is not None
            and self.start_date
            and self.end_date < self.start_date
        ):
            raise ValidationError({
                'end_date': (
                    'Дата завершения пилота не может быть раньше даты начала.'
                )
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        end = self.end_date.strftime('%d.%m.%Y') if self.end_date else 'н.в.'
        return (
            f'{self.pole.pole} — {self.contractor.contractor_name} '
            f'({self.start_date:%d.%m.%Y} - {end})'
        )

    @property
    def is_active(self) -> bool:
        """Проверяет, актуален ли пилот на текущую дату."""
        today = timezone.localdate()
        if self.start_date > today:
            return False
        if self.end_date is not None and self.end_date < today:
            return False
        return True
