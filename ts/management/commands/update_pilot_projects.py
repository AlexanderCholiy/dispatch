from django.core.management.base import BaseCommand

from core.loggers import ts_logger
from core.wraps import timer
from ts.services import PilotProjectImporter


class Command(BaseCommand):
    help = 'Обновление данных с ответсвенными за Пилотный проект'

    @timer(ts_logger)
    def handle(self, *args, **kwargs):
        PilotProjectImporter().run()
