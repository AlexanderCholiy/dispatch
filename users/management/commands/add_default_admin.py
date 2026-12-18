import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from users.models import PendingUser


class Command(BaseCommand):
    help = 'Создает дефолтного администратора, если он не существует'

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()

        admin_username = os.getenv('ADMIN_USERNAME')
        admin_email = os.getenv('ADMIN_EMAIL')
        admin_password = os.getenv('ADMIN_PASSWORD')

        missing_vars = [
            name
            for name, val in (
                ('ADMIN_USERNAME', admin_username),
                ('ADMIN_EMAIL', admin_email),
                ('ADMIN_PASSWORD', admin_password),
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

        # Проверяем наличие суперпользователя как по username, так и по email
        existing_superuser = User.objects.filter(
            Q(username=admin_username) | Q(email__iexact=admin_email),
            is_superuser=True,
        ).first()
        if existing_superuser:
            self.stdout.write(
                f'Администратор "{existing_superuser.username}" '
                f'({existing_superuser.email}) уже существует.'
            )
            return

        pending_deleted, _ = PendingUser.objects.filter(
            Q(username=admin_username) | Q(email__iexact=admin_email)
        ).delete()
        if pending_deleted:
            self.stdout.write(
                self.style.WARNING(
                    f'Удалены записи PendingUser с username={admin_username} '
                    f'или email={admin_email}.'
                )
            )

        user_deleted, _ = (
            User.objects.filter(
                Q(username=admin_username) | Q(email__iexact=admin_email)
            )
            .exclude(is_superuser=True)
            .delete()
        )
        if user_deleted:
            self.stdout.write(
                self.style.WARNING(
                    'Удалены обычные пользователи с '
                    f'username={admin_username} или email={admin_email}.'
                )
            )

        User.objects.create_user(
            username=admin_username,
            email=admin_email,
            password=admin_password,
            role='user',
            is_staff=True,
            is_superuser=True,
        )

        self.stdout.write(
            self.style.SUCCESS(
                f'Администратор "{admin_username}" успешно создан.'
            )
        )
