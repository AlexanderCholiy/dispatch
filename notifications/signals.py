from datetime import timedelta

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from core.constants import RABBITMQ_SAFE_ETA_THRESHOLD
from core.loggers import celery_logger

from .constants import OLD_NOTIFICATIONS_TTL
from .models import Notification, NotificationLevel
from .tasks import send_notification_task


@receiver(post_save, sender=Notification)
def notify_notification_change(sender, instance: Notification, **kwargs):
    def schedule():
        now = timezone.now()

        if (
            instance.read
            or instance.level == NotificationLevel.LOW
            or instance.send_at < now - OLD_NOTIFICATIONS_TTL
        ):
            if not instance.scheduled:
                Notification.objects.filter(
                    pk=instance.pk, scheduled=False
                ).update(scheduled=True)
            return

        # Если уведомление уже запланировано — не дублируем постановку
        if instance.scheduled:
            return

        delay = instance.send_at - now

        if delay <= timedelta(0):
            send_notification_task.delay(instance.id)
            celery_logger.debug(
                f'Уведомление {instance.id}: время отправки наступило '
                f'({instance.send_at}), запуск немедленно.'
            )
        elif delay <= RABBITMQ_SAFE_ETA_THRESHOLD:
            send_notification_task.apply_async(
                args=[instance.id],
                countdown=int(delay.total_seconds()),
            )
            celery_logger.debug(
                f'Уведомление {instance.id}: задача запланирована через '
                f'countdown на {instance.send_at}.'
            )
        else:
            # Оставляем scheduled=False — уведомление подхватит
            # периодическая задача check_overdue_notifications
            celery_logger.debug(
                f'Уведомление {instance.id}: '
                f'дата отправки ({instance.send_at}) '
                f'превышает порог {RABBITMQ_SAFE_ETA_THRESHOLD}. '
                'Обработает check_overdue_notifications.'
            )

    transaction.on_commit(schedule)
