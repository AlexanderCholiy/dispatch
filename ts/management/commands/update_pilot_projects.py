import os
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand

from core.constants import UPDATE_DATA_FROM_TS_LOCK_FILE
from core.loggers import ts_logger
from core.wraps import timer
from ts.constants import TS_DATA_DIR
from ts.services.update_bs_sla_operators import BSSLAOperatorsSync
from ts.utils import TSManager
from ts.services import PilotProjectImporter


class Command(BaseCommand):
    help = 'Обновление данных с ответсвенными за Пилотный проект'

    @timer(ts_logger)
    def handle(self, *args, **kwargs):
        PilotProjectImporter().run()
