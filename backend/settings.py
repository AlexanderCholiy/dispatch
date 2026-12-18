import os
from datetime import timedelta
from logging import Filter
from pathlib import Path

from celery.schedules import crontab
from dotenv import load_dotenv

load_dotenv(override=True)

# Отключаем проверку версии БД:
# from django.db.backends.postgresql.base import DatabaseWrapper
# DatabaseWrapper.check_database_version_supported = lambda self: None

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-e68v&dizcxaw&)21bcs&+5')

DEBUG = os.getenv('DEBUG', 'False') == 'True'

ALLOWED_HOSTS = [
    host.strip() for host in os.getenv('DJANGO_ALLOWED_HOSTS', '*').split(',')
    if host.strip()
]

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

INTERNAL_IPS = ['127.0.0.1', 'localhost']

CSRF_TRUSTED_ORIGINS = [
    dom.strip() for dom in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',')
    if dom.strip()
]

CSRF_FAILURE_VIEW = 'core.views.csrf_failure'

DATA_UPLOAD_MAX_MEMORY_SIZE = 100 * 1024 * 1024  # 100 MB

FILE_UPLOAD_MAX_MEMORY_SIZE = 100 * 1024 * 1024  # 100 MB

CSRF_COOKIE_AGE = 31449600  # 1 год

SESSION_EXPIRE_AT_BROWSER_CLOSE = False

SESSION_COOKIE_AGE = 7 * 24 * 3600  # Неделя

SESSION_SAVE_EVERY_REQUEST = True

INSTALLED_APPS = [
    'daphne',
    'channels',  # до всех приложений
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.gis',
    'debug_toolbar',
    'django_prometheus',
    'core.apps.CoreConfig',
    'users.apps.UsersConfig',
    'pages.apps.PagesConfig',
    'emails.apps.EmailsConfig',
    'ts.apps.TsConfig',
    'incidents.apps.IncidentsConfig',
    'yandex_tracker.apps.YandexTrackerConfig',
    'api.apps.ApiConfig',
    'monitoring.apps.MonitoringConfig',
    'monitoring_2.apps.Monitoring2Config',
    'energy.apps.EnergyConfig',
    'stats.apps.StatsConfig',
    'metrics.apps.MetricsConfig',
    'notifications.apps.NotificationsConfig',
    'mqtt.apps.MqttConfig',
    'planned_work.apps.PlannedWorkConfig',
    'max.apps.MaxConfig',
    'assets.apps.AssetsConfig',
    'rest_framework',
    'rest_framework_simplejwt.token_blacklist',
    'django_filters',
    'djoser',
    'drf_yasg',
    'dal',
    'dal_select2',
    'phonenumber_field',
    'axes',  # после всех приложений
    'django_cleanup.apps.CleanupConfig',  # после всех приложений
    'django_celery_results',
]

MIDDLEWARE = [
    'django_prometheus.middleware.PrometheusBeforeMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'users.middleware.SafeSessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'axes.middleware.AxesMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'debug_toolbar.middleware.DebugToolbarMiddleware',
    'django_ratelimit.middleware.RatelimitMiddleware',
    'django_prometheus.middleware.PrometheusAfterMiddleware',
]

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': (
            'django.contrib.staticfiles.storage.ManifestStaticFilesStorage'
        ),
    },
}

AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesBackend',
    'django.contrib.auth.backends.ModelBackend',
]

ROOT_URLCONF = 'backend.urls'

LOGIN_REDIRECT_URL = 'incidents:index'

LOGIN_URL = 'login'

TEMPLATES_DIR = os.path.join(BASE_DIR, 'templates')

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [TEMPLATES_DIR],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# WSGI_APPLICATION = 'backend.wsgi.application'

ASGI_APPLICATION = 'backend.asgi.application'

CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {
            'hosts': [(
                f'redis://{os.getenv("REDIS_USER", "default")}:'
                f'{os.getenv("REDIS_PASSWORD", "")}@'
                f'{os.getenv("REDIS_HOST", "localhost")}:'
                f'{os.getenv("REDIS_PORT", 6379)}/2'
            )],
        },
    },
}

DATABASES = {
    'default': {
        'ENGINE': 'django_prometheus.db.backends.postgresql',
        'NAME': os.getenv('POSTGRES_DB', 'django'),
        'USER': os.getenv('POSTGRES_USER', 'django'),
        'PASSWORD': os.getenv('POSTGRES_PASSWORD', ''),
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': int(os.getenv('DB_PORT', 5432)),
        'CONN_MAX_AGE': 180,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'connect_timeout': 3,
            'options': '-c statement_timeout=10000'
        },
    },
    'monitoring': {
        'ENGINE': 'mssql',
        'NAME': os.getenv('MONITORING_DB_NAME', 'django'),
        'USER': os.getenv('MONITORING_DB_USER', 'django'),
        'PASSWORD': os.getenv('MONITORING_DB_PASSWORD', ''),
        'HOST': os.getenv('MONITORING_DB_HOST', 'localhost'),
        'PORT': int(os.getenv('MONITORING_DB_PORT', 1433)),
        'CONN_MAX_AGE': 30,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'driver': 'ODBC Driver 17 for SQL Server',
            'Encrypt': 'no',
            'TrustServerCertificate': 'yes',
            'Connection Timeout': 5,
            'Query Timeout': 15,
        },
    },
    'monitoring_2': {
        'ENGINE': 'django.contrib.gis.db.backends.postgis',
        'NAME': os.getenv('MONITORING_2_DB_NAME', 'django'),
        'USER': os.getenv('MONITORING_2_DB_USER', 'django'),
        'PASSWORD': os.getenv('MONITORING_2_DB_PASSWORD', ''),
        'HOST': os.getenv('MONITORING_2_DB_HOST', 'localhost'),
        'PORT': int(os.getenv('MONITORING_2_DB_PORT', 5432)),
        'CONN_MAX_AGE': 30,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'connect_timeout': 5,
            'options': '-c statement_timeout=15000'
        },
    },
    'ts': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('TS_DB_NAME'),
        'USER': os.environ.get('TS_DB_USER'),
        'PASSWORD': os.environ.get('TS_DB_PASSWORD'),
        'HOST': os.environ.get('TS_DB_HOST'),
        'PORT': int(os.environ.get('TS_DB_PORT', 5432)),
        'CONN_MAX_AGE': 30,
        'CONN_HEALTH_CHECKS': True,
    },
    'energy': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('ENERGY_DB_NAME'),
        'USER': os.environ.get('ENERGY_DB_USER'),
        'PASSWORD': os.environ.get('ENERGY_DB_PASSWORD'),
        'HOST': os.environ.get('ENERGY_DB_HOST'),
        'PORT': int(os.environ.get('ENERGY_DB_PORT', 5432)),
        'CONN_MAX_AGE': 30,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': {
            'connect_timeout': 5,
            'options': '-c statement_timeout=15000'
        },
    }
}

DATABASE_ROUTERS = [
    'monitoring.routers.ReadOnlyRouter',
    'monitoring_2.routers.WithoutMigrationsRouter',
    'energy.routers.WithoutMigrationsRouter',
]

MIGRATION_MODULES = {
    'monitoring': None,
    'monitoring_2': None,
    'energy': None,
}

CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL')
CELERY_RESULT_BACKEND = 'django-db'
CELERY_CACHE_BACKEND = 'django-cache'
CELERY_RESULT_EXTENDED = True
CELERY_TRACK_STARTED = True
CELERY_RESULT_EXPIRES = 7 * 24 * 3600  # Очистка записей

CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Europe/Moscow'

# Подтверждаем задачу после выполнения.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
# Максимальное количество задач, которые один процесс воркера выполнит перед
# перезапуском. Полезно для очистки памяти после долгих задач.
CELERY_WORKER_MAX_TASKS_PER_CHILD = 100
# Сколько задач воркер берёт сразу из очереди для обработки
# (предотвращает "захват" многих задач одним воркером).
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Если задача выполняется дольше, Celery выбрасывает исключение
# SoftTimeLimitExceeded внутри задачи, которое можно поймать и корректно
# завершить обработку.
CELERY_TASK_SOFT_TIME_LIMIT = 300
# Если задача превышает это время, Celery принудительно завершает процесс,
# который её выполняет. Используется для защиты от «зависших» задач, которые
# могут блокировать воркеры.
CELERY_TASK_TIME_LIMIT = 600

CELERY_BEAT_SCHEDULE = {
    'cleanup_old_task_results': {
        'task': 'core.tasks.cleanup_old_task_results',
        'schedule': crontab(hour=0, minute=0),
    },
    'rebuild_archives_incidents_reports': {
        'task': 'api.tasks.rebuild_all_archives',
        'schedule': 600,  # каждые 10 мин (cache 20 мин)
    },
    'rebuild_actual_incidents_report': {
        'task': 'api.tasks.rebuild_actual_incidents',
        'schedule': 300,  # каждые 5 мин (cache 10 мин)
    },
    'rebuild_energy_reports': {
        'task': 'api.tasks.rebuild_energy_reports',
        'schedule': 900,  # каждые 15 мин (cache 30 мин)
    },
    'check_overdue_notifications': {
        'task': 'notifications.tasks.check_overdue_notifications',
        'schedule': 600,  # каждые 10 минут
    },
    'schedule_birthday_notifications': {
        'task': 'notifications.tasks.schedule_birthday_notifications',
        'schedule': crontab(hour=9, minute=0),
    },
    'check-stale-auto-closes': {
        'task': 'incidents.tasks.check_stale_auto_closes',
        # Запускаем каждые 2 минуты (120 сек), так как сигнал
        # handle_auto_close_signal
        # не ставит в очередь RabbitMQ задачи с eta дальше
        # RABBITMQ_SAFE_ETA_THRESHOLD
        # (из-за ограничения consumer_timeout = 30 мин), полностью делегируя
        # закрытие долгосрочных инцидентов этой периодической проверке.
        'schedule': 120,
    },
    'check-stale-on-hold': {
        'task': 'incidents.tasks.check_stale_on_hold',
        # Запускаем каждые 2 минуты (120 сек), так как сигнал не ставит в
        # очередь
        # RabbitMQ задачи с eta дальше RABBITMQ_SAFE_ETA_THRESHOLD
        # (из-за ограничения
        # consumer_timeout = 30 мин), полностью делегируя возврат долгосрочных
        # инцидентов из отсрочки этой периодической проверке.
        'schedule': 120,
    },
    'update-user-last-online': {
        'task': 'users.tasks.update_user_last_online',
        'schedule': 150,  # каждые 5 мин (cache 5 мин)
    },
}

CACHES = {
    'default': {
        'BACKEND': 'django_prometheus.cache.backends.redis.RedisCache',
        'LOCATION': (
            f'redis://{os.getenv("REDIS_USER", "default")}:'
            f'{os.getenv("REDIS_PASSWORD", "")}@'
            f'{os.getenv("REDIS_HOST", "localhost")}:'
            f'{os.getenv("REDIS_PORT", 6379)}/1'
        ),
        'OPTIONS': {
            'CLIENT_CLASS': 'django_redis.client.DefaultClient',
        },
        'TIMEOUT': 3600,
    }
}

SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': (
            'django.contrib.auth.password_validation'
            '.UserAttributeSimilarityValidator'
        ),
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.MinimumLengthValidator'
        ),
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.CommonPasswordValidator'
        ),
    },
    {
        'NAME': (
            'django.contrib.auth.password_validation.NumericPasswordValidator'
        ),
    },
]

LANGUAGE_CODE = 'ru-RU'

TIME_ZONE = 'Europe/Moscow'

USE_I18N = True

USE_TZ = True

STATIC_URL = 'static/'

STATIC_ROOT = os.path.join(BASE_DIR, 'collected_static')

STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]

MEDIA_URL = '/media/'

MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

AUTH_USER_MODEL = 'users.User'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REGISTRATION_ACCESS_TOKEN_LIFETIME = timedelta(days=1)

AXES_FAILURE_LIMIT = 3

AXES_COOLOFF_TIME = timedelta(seconds=30)

AXES_LOCKOUT_TEMPLATE = 'core/429_account_locked.html'

AXES_USERNAME_FORM_FIELD = 'username'

AXES_LOCKOUT_PARAMETERS = ['ip_address', 'username']

AXES_RESET_ON_SUCCESS = True

RATELIMIT_VIEW = 'core.views.too_many_requests'

EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.yandex.ru')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD')
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER

REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'user': '10000/day',
        'anon': '1000/day',
        'stats_request': '600/minute',
        'comment_request': '600/minute'
    },
    'DEFAULT_PAGINATION_CLASS': (
        'rest_framework.pagination.PageNumberPagination'
    ),
    'PAGE_SIZE': 10,
}

DJOSER = {
    'LOGIN_FIELD': 'username',
    'USER_CREATE_PASSWORD_RETYPE': False,
    'SEND_ACTIVATION_EMAIL': False,
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN': False,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

SWAGGER_SETTINGS = {
    'SECURITY_DEFINITIONS': {
        'Bearer': {
            'type': 'apiKey',
            'name': 'Authorization',
            'in': 'header'
        }
    }
}


class ServerErrorFilter(Filter):
    def filter(self, record):
        return getattr(record, 'status_code', None) == 500


LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'server_error_filter': {
            '()': ServerErrorFilter,
        },
    },
    'formatters': {
        'verbose': {
            'format': '%(asctime)s | %(levelname).1s | %(name)s | %(funcName)s | %(message)s',  # noqa: E501
        },
    },
    'handlers': {
        **({'console': {
            'class': 'logging.StreamHandler',
            'level': 'WARNING',
            'formatter': 'verbose',
        }} if DEBUG else {}),
        'rotating_file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'level': 'WARNING',
            'formatter': 'verbose',
            'filename': os.path.join(BASE_DIR, 'logs', 'django', 'django.log'),
            'maxBytes': 10 * 1024 * 1024,
            'backupCount': 3,
            'encoding': 'utf-8',
        },
        'rotating_500_file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'level': 'ERROR',
            'formatter': 'verbose',
            'filename': os.path.join(BASE_DIR, 'logs', 'django', '500.log'),
            'maxBytes': 10 * 1024 * 1024,
            'backupCount': 3,
            'encoding': 'utf-8',
            'filters': ['server_error_filter'],
        },
        'rotating_celery_file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'level': 'WARNING',
            'formatter': 'verbose',
            'filename': os.path.join(BASE_DIR, 'logs', 'celery', 'celery.log'),
            'maxBytes': 10 * 1024 * 1024,
            'backupCount': 5,
            'encoding': 'utf-8',
        }
    },
    'loggers': {
        'django': {
            'handlers': [
                'rotating_file', 'console'
            ] if DEBUG else ['rotating_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.request': {
            'handlers': [
                'rotating_file', 'console'
            ] if DEBUG else ['rotating_500_file'],
            'level': 'ERROR',
            'propagate': False,
        },
        'celery': {
            'handlers': [
                'rotating_celery_file', 'console'
            ] if DEBUG else ['rotating_celery_file'],
            'level': 'WARNING',
            'propagate': False,
        }
    },
}
