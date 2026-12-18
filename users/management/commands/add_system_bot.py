import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from users.models import PendingUser, Roles


class Command(BaseCommand):
    help = 'Создает бота системы, если он не существует'

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()

        bot_username = os.getenv('BOT_USERNAME')
        bot_email = os.getenv('BOT_EMAIL')
        bot_password = os.getenv('BOT_PASSWORD')

        missing_vars = [
            name
            for name, val in (
                ('BOT_USERNAME', bot_username),
                ('BOT_EMAIL', bot_email),
                ('BOT_PASSWORD', bot_password),
            )
            if not val
        ]
        if missing_vars:
            self.stderr.write(
                self.style.ERROR(
                    'Не заданы переменные окружения: '
                    f'{", ".join(missing_vars)}'
                )
            )
            return

        # Проверяем наличие бота или суперпользователя
        # как по username, так и по email
        existing_staff = User.objects.filter(
            Q(username=bot_username) | Q(email__iexact=bot_email),
            Q(is_staff=True) | Q(is_superuser=True),
        ).first()
        if existing_staff:
            self.stdout.write(
                f'Бот "{existing_staff.username}" ({existing_staff.email}) '
                'уже существует.'
            )
            return

        pending_deleted, _ = PendingUser.objects.filter(
            Q(username=bot_username) | Q(email__iexact=bot_email)
        ).delete()
        if pending_deleted:
            self.stdout.write(
                self.style.WARNING(
                    f'Удалены записи PendingUser с username={bot_username} '
                    f'или email={bot_email}.'
                )
            )

        user_deleted, _ = (
            User.objects.filter(
                Q(username=bot_username) | Q(email__iexact=bot_email)
            )
            .exclude(Q(is_staff=True) | Q(is_superuser=True))
            .delete()
        )
        if user_deleted:
            self.stdout.write(
                self.style.WARNING(
                    f'Удалены обычные пользователи с username={bot_username} '
                    f'или email={bot_email}.'
                )
            )

        User.objects.create_user(
            username=bot_username,
            email=bot_email,
            password=bot_password,
            role=Roles.USER,
            is_staff=True,
        )

        self.stdout.write(
            self.style.SUCCESS(
                f'Бот "{bot_username}" успешно создан.'
            )
        )
