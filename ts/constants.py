import os
from pathlib import Path

from core.constants import DATA_DIR

MAX_POLE_LEN = 32
MAX_PHONE_LEN = 11

POLES_PER_PAGE = 32
VOLS_PER_PAGE = 32
BASE_STATIONS_PER_PAGE = 32
AVR_CONTRACTORS_PER_PAGE = 32
BASE_STATION_OPERATORS_PER_PAGE = 32
REGIONS_PER_PAGE = 32
CONTRACTOR_EMAILS_PER_PAGE = 32

UNDEFINED_CASE = 'undefined'
UNDEFINED_ID = 0
UNDEFINED_EMAILS = [
    eml.strip()
    for eml in os.getenv('DEFAULT_CONTRACTOR_EMAILS', '').split(',')
    if eml.strip()
]

TS_DATA_DIR = os.path.join(DATA_DIR, 'ts')
POLES_FILE = os.path.join(TS_DATA_DIR, 'poles.json')
BASE_STATIONS_FILE = os.path.join(TS_DATA_DIR, 'base_stations.json')
AVR_FILE = os.path.join(TS_DATA_DIR, 'avr.json')
RVR_FILE = os.path.join(TS_DATA_DIR, 'rvr.json')
PILOT_FILE = Path(TS_DATA_DIR) / 'pilot_projects.xlsx'

TS_POLES_TL_URL = os.getenv('TS_POLES_TL_URL')
TS_AVR_REPORT_URL = os.getenv('TS_AVR_REPORT_URL')
TS_BS_REPORT_URL = os.getenv('TS_BS_REPORT_URL')

COLUMNS_TO_KEEP_POLES_TL: list[str] = [
    'SiteId',
    'Шифр',
    'Имя БС',
    'Статус опоры',
    'Широта',
    'Долгота',
    'Высота опоры',
    'Регион',
    'Адрес',
    'Инфраструктурная компания',
    'Якорный оператор',
    'RegionRu',
    'Макрорегион НБ',
]
COLUMNS_TO_KEEP_AVR_REPORT: list[str] = [
    'Подрядчик',
    'Исключен из договора',
    'Шифр опоры',
    'Контактные данные подрядчика Email',
    'Контактные данные подрядчика Телефон',
]
COLUMNS_TO_KEEP_BS_OPERATORS_REPORT: list[str] = [
    'AssetKitId',
    'Шифр опоры',
    'Имя БС/Оборудование',
    'Оператор',
    'Группа операторов',
    'Статус кита',
]

COLUMNS_TO_KEEP_RVR_REPORT = [
    'region_en',
    'rvr_email',
]

DB_CHUNK_UPDATE = 500

UNVALID_DEBUG_MSG_LIMIT = 10
TS_BASE_STATION_TABLE = 'EI.Размещённые арендаторы'
TS_AVR_TABLE = 'АВР'
TS_POLE_TABLE = 'Таблица опор'
TS_REGION_RESPONSIBLE_MANAGER_TABLE = 'Nrg'
TS_VOLS_TABLE = 'FL. Модификации'
TS_ADD_VOLS_TABLE = 'FL'

RAISE_TS_POLE_TABLE_LIMIT = 50_000
RAISE_TS_AVR_TABLE_LIMIT = 30_000
RAISE_TS_BASE_STATION_TABLE_LIMIT = 80_000
RAISE_TS_REGION_RESPONSIBLE_MANAGER_TABLE_LIMIT = 10
RAISE_TS_VOLS_TABLE_LIMIT = 1000

RAISE_TS_POLE_DEL_LIMIT = 5_000
RAISE_TS_AVR_DEL_LIMIT = 3_000
RAISE_TS_BASE_STATION_DEL_LIMIT = 5_000
RAISE_TS_VOLS_DEL_LIMIT = 100

POLE_CACHE_TTL = 1500  # Чаще чем синхронизация с TS
BASE_STATION_CACHE_TTL = 1500  # Чаще чем синхронизация с TS
VOLES_CACHE_TTL = 1500  # Чаще чем синхронизация с TS
OPERATORS_CACHE_TTL = 1500  # Чаще чем синхронизация с TS
REGION_RESPONSIBLE_MANAGER_CACHE_TTL = 1500  # Чаще чем синхронизация с TS

BS_SLA_OPERATORS_FILE = Path(DATA_DIR) / 'ts' / 'sla_operators.xlsx'

# Сверху самые актуальные:
TS_BS_STATUS_PRIORITY: tuple[str, ...] = (
    'Mounted',
    'Dismantled',
    'Mounting',
    'Draft',
    'Terminated',
)
