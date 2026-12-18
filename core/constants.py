import os
import re
from datetime import timedelta
from http import HTTPStatus
from logging import DEBUG, INFO

from django.conf import settings
from django.utils import timezone

from .exceptions import (
    ApiBadRequest,
    ApiForbidden,
    ApiMethodNotAllowed,
    ApiNotFound,
    ApiUnauthorizedErr,
)

BASE_DIR = settings.BASE_DIR
LOG_DIR = os.path.join(BASE_DIR, 'logs')
DATA_DIR = os.path.join(BASE_DIR, 'data')

TMP_DATA_DIR = os.path.join(DATA_DIR, 'tmp')
os.makedirs(TMP_DATA_DIR, exist_ok=True)

DEBUG_MODE: bool = settings.DEBUG

DEFAULT_LOG_FILE = os.path.join(LOG_DIR, 'log.log')
DEFAULT_ROTATING_LOG_FILE = os.path.join(LOG_DIR, 'default', 'log.log')
DEFAULT_LOG_MODE = 4 if DEBUG_MODE else 1
DEFAULT_LOG_LEVEL = DEBUG if DEBUG_MODE else INFO

EMAIL_PARSER_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'emails', 'email_parser.log'
)
EMAIL_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'emails', 'email.log'
)
TS_LOG_ROTATING_FILE = os.path.join(LOG_DIR, 'ts', 'ts.log')
MONITORING_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'monitoring', 'monitoring.log'
)
MONITORING_2_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'monitoring_2', 'monitoring_2.log'
)
MONITORING_PAAS_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'monitoring', 'monitoring_paas.log'
)
MONITORING_RVR_SMS_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'monitoring', 'monitoring_rvr_sms.log'
)
YANDEX_TRACKER_ROTATING_FILE = os.path.join(
    LOG_DIR, 'yandex_tracker', 'yandex_tracker.log')
INCIDENTS_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'incidents', 'incidents.log')
PLANNED_WORK_LOG_ROTATING_FILE = os.path.join(
    LOG_DIR, 'planned_work', 'planned_work.log')
TG_NOTIFICATIONS_ROTATING_FILE = os.path.join(
    LOG_DIR, 'telegram', 'telegram.log')
YANDEX_TRACKER_AUTO_EMAILS_ROTATING_FILE = os.path.join(
    LOG_DIR, 'yandex_tracker', 'yandex_tracker_auto_emails.log'
)
DJANGO_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'django', 'django.log'
)
CELLERY_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'celery', 'celery.log'
)
MQTT_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'mqtt', 'mqtt.log'
)
MQTT_PARSER_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'mqtt', 'mqtt_parser.log'
)
MAX_API_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'max', 'max_api.log'
)
ASSETS_LOG_ROTATING_FILE = os.path.join(
    BASE_DIR, 'logs', 'assets', 'assets.log'
)

os.makedirs(os.path.dirname(DEFAULT_ROTATING_LOG_FILE), exist_ok=True)
os.makedirs(os.path.dirname(EMAIL_PARSER_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(EMAIL_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(TS_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MONITORING_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MONITORING_2_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MONITORING_PAAS_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(YANDEX_TRACKER_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(INCIDENTS_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(PLANNED_WORK_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(TG_NOTIFICATIONS_ROTATING_FILE), exist_ok=True)
os.makedirs(
    os.path.dirname(YANDEX_TRACKER_AUTO_EMAILS_ROTATING_FILE), exist_ok=True
)
os.makedirs(os.path.dirname(DJANGO_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(CELLERY_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MQTT_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MQTT_PARSER_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(MAX_API_LOG_ROTATING_FILE), exist_ok=True)
os.makedirs(os.path.dirname(ASSETS_LOG_ROTATING_FILE), exist_ok=True)

UPDATE_DATA_FROM_TS_LOCK_FILE = os.path.join(
    DATA_DIR, 'lock', 'update_data_from_ts.lock'
)

os.makedirs(os.path.dirname(UPDATE_DATA_FROM_TS_LOCK_FILE), exist_ok=True)

MAX_FILE_URL_LEN = 512
MAX_ST_DESCRIPTION = 256
MAX_LG_DESCRIPTION = 1024
MAX_EMAIL_ID_LEN = 256

PUBLIC_SUBFOLDER_NAME = 'public'
SUBFOLDER_DATE_FORMAT = '%Y-%m-%d'
SUBFOLDER_EMAIL_NAME = 'emails_attachments'
SUBFOLDER_MIME_EMAIL_NAME = 'emails_mimes'
# Модель Attachment настроена на папку settings.MEDIA_ROOT:
INCIDENT_DIR = os.path.join(settings.MEDIA_ROOT, SUBFOLDER_EMAIL_NAME)
EMAIL_MIME_DIR = os.path.join(settings.MEDIA_ROOT, SUBFOLDER_MIME_EMAIL_NAME)
EMPTY_VALUE = 'Не задано'

API_STATUS_EXCEPTIONS = {
    HTTPStatus.UNAUTHORIZED: ApiUnauthorizedErr,
    HTTPStatus.FORBIDDEN: ApiForbidden,
    HTTPStatus.NOT_FOUND: ApiNotFound,
    HTTPStatus.BAD_REQUEST: ApiBadRequest,
    HTTPStatus.METHOD_NOT_ALLOWED: ApiMethodNotAllowed,
}

MIN_WAIT_SEC_WITH_CRITICAL_EXC = 60

DB_BACK_FILENAME_DATETIME_FORMAT = '%Y-%m-%d_%H-%M'
DB_BACK_FOLDER_DIR = os.path.join(DATA_DIR, 'backup_db')
REMOTE_DB_BACK_FOLDER_DIR = os.path.join(DATA_DIR, 'remote_backup_db')

os.makedirs(DB_BACK_FOLDER_DIR, exist_ok=True)
os.makedirs(REMOTE_DB_BACK_FOLDER_DIR, exist_ok=True)

MAX_DB_BACK = timedelta(days=1)
MAX_REMOTE_DB_BACK = timedelta(days=3)
DATETIME_FORMAT = '%d.%m.%Y %H:%M:%S'

INLINE_EXTS = {
    # images
    '.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg', '.jfif',

    # pdf
    '.pdf',

    # web
    '.html', '.htm',

    # text
    '.txt', '.rtf', '.json',

    # video
    '.mp4', '.webm', '.mov', '.avi', '.mkv',
    '.mp3', '.wav', '.ogg',

    # audio
    '.mp3', '.wav', '.ogg',
}

EMAIL_LOGO_PATH = os.path.join(
    settings.BASE_DIR, 'static', 'img', 'services', 'logo.png'
)

CONTROL_CHARS_RE = re.compile(r'[\r\n\t]+')

CURRENT_TZ = timezone.get_current_timezone()

FUNC_TIMEOUT = 5

DATETIME_LOCAL_FORMAT = '%Y-%m-%dT%H:%M'

MONTHS_RU = {
    1: 'янв',
    2: 'фев',
    3: 'мар',
    4: 'апр',
    5: 'май',
    6: 'июн',
    7: 'июл',
    8: 'авг',
    9: 'сен',
    10: 'окт',
    11: 'ноя',
    12: 'дек',
}

ZIP64_THRESHOLD = 4 * 1024 * 1024 * 1024

# Максимальный горизонт планирования задач через eta в RabbitMQ.
# По умолчанию consumer_timeout в RabbitMQ равен 30 минутам:
# если воркер забирает отложенную задачу в память и не подтверждает (ack)
# её выполнение за это время, брокер обрывает канал ошибкой PreconditionFailed
# (406). Запас в 5 минут защищает от рассинхронизации часов и очереди на
# выполнение, а задачи с более дальним сроком безопасно подхватывают
# периодические задачи опроса (check_* polling tasks).
RABBITMQ_SAFE_ETA_THRESHOLD = timedelta(minutes=25)

# Допустимое отставание фактического запуска от планового времени в БД.
# Поскольку периодическая задача опрашивает базу по расписанию
# (раз в несколько минут), небольшая задержка относительно точной секунды
# в БД — это штатная работа.
# Если просрочка превышает этот порог, значит сбойнул планировщик (Celery Beat)
# или воркеры не успевают разгребать очередь — пора писать warning в логи.
POLLING_OVERDUE_THRESHOLD = timedelta(minutes=10)
