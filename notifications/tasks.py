from datetime import timedelta

from asgiref.sync import async_to_sync
from celery import shared_task
from channels.layers import get_channel_layer
from django.utils import timezone

from core.constants import POLLING_OVERDUE_THRESHOLD
from core.loggers import celery_logger
from users.models import User

from .constants import OLD_NOTIFICATIONS_TTL
from .models import Notification, NotificationLevel


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    queue='medium',
    soft_time_limit=5,
    time_limit=10,
    ignore_result=True,
    acks_late=True,
)
def send_notification_task(self, notification_id: int):
    try:
        notification = Notification.objects.get(pk=notification_id)
    except Notification.DoesNotExist:
        celery_logger.warning(f'Уведомление {notification_id} отсутствует')
        return

    now = timezone.now()
    week_ago = now - OLD_NOTIFICATIONS_TTL

    if (
        notification.level == NotificationLevel.LOW
        or notification.send_at < week_ago
        or notification.read
    ):
        if not notification.scheduled:
            Notification.objects.filter(
                pk=notification.pk, scheduled=False
            ).update(scheduled=True)
        celery_logger.warning(
            (
                f'Уведомление {notification_id} игнорируется (low / старое / '
                'прочитано)'
            )
        )
        return

    channel_layer = get_channel_layer()
    group_name = f'user_{notification.user.id}'

    try:
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                'type': 'send_notification',
                'data': {
                    'id': notification.id,
                    'title': notification.title,
                    'message': notification.message,
                    'level': notification.level,
                    'read': notification.read,
                    'data': notification.data,
                    'created_at': notification.created_at.isoformat(),
                    'send_at': notification.send_at.isoformat(),
                },
            },
        )
        Notification.objects.filter(pk=notification.pk).update(scheduled=True)
    except Exception as e:
        celery_logger.error(
            f'Ошибка отправки уведомления {notification.id}: {e}'
        )
        Notification.objects.filter(pk=notification.pk).update(scheduled=False)
        raise self.retry(exc=e)


@shared_task(
    queue='low',
    ignore_result=True,
    soft_time_limit=30,
    time_limit=45,
)
def check_overdue_notifications():
    """
    Периодическая задача опроса (polling).
    Проверяет уведомления с наступившим send_at (включая долгосрочные,
    которые сигнал не ставил в RabbitMQ) и отправляет их в очередь.
    """
    now = timezone.now()
    check_threshold = now + timedelta(seconds=1)
    ago = now - OLD_NOTIFICATIONS_TTL

    notifications = (
        Notification.objects.filter(
            read=False,
            scheduled=False,
            send_at__lte=check_threshold,
            send_at__gte=ago,
        )
        .exclude(level=NotificationLevel.LOW)
        .only('id', 'send_at')
    )

    sent_count = 0
    for notification in notifications:
        delay = now - notification.send_at

        if delay > POLLING_OVERDUE_THRESHOLD:
            celery_logger.warning(
                f'Уведомление {notification.id}: '
                f'отправка просрочена на {delay} '
                f'(план: {notification.send_at}). '
                'Принудительная постановка в очередь.'
            )
        else:
            celery_logger.debug(
                f'Уведомление {notification.id}: наступило время отправки '
                f'({notification.send_at}). Постановка в очередь.'
            )

        send_notification_task.delay(notification.id)
        sent_count += 1

    if sent_count > 0:
        celery_logger.debug(
            f'Отправлено в очередь на отправку {sent_count} уведомлений.'
        )
    else:
        celery_logger.debug('Уведомлений для отправки не найдено.')


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    queue='low',
    soft_time_limit=30,
    time_limit=60,
    ignore_result=True,
    acks_late=True,
)
def schedule_birthday_notifications(self):
    now = timezone.now()
    today = now.date()

    users_with_bday = User.objects.filter(
        date_of_birth__isnull=False,
        is_active=True,
        date_of_birth__month=today.month,
        date_of_birth__day=today.day
    )

    created_count = 0

    for user in users_with_bday:
        existing_notification = Notification.objects.filter(
            user=user,
            title__startswith='🎉 С Днем Рождения',
            send_at__date=today
        ).exists()

        if existing_notification:
            celery_logger.debug(
                f'Пользователь {user} уже был поздравлен сегодня.'
            )
            continue

        try:
            Notification.objects.create(
                user=user,
                title=f'🎉 С Днем Рождения, {user}!',
                message=(
                    'Наша команда поздравляет Вас с днем рождения.\n\n'
                    'Мы ценим Ваш вклад в нашу общую работу '
                    'и искренне желаем Вам крепкого здоровья, '
                    'профессионального долголетия '
                    'и неизменных успехов во всех начинаниях. '
                    'Пусть каждый рабочий день будет продуктивным, '
                    'а личные цели достигаются с легкостью.\n\n\n'
                    'С наилучшими пожеланиями,\n'
                    'Администрация системы'
                ),
                level=NotificationLevel.HIGH,
                send_at=now,
            )

            created_count += 1

        except Exception as e:
            celery_logger.exception(
                f'Ошибка создания уведомления для пользователя {user.id}: {e}'
            )

    if created_count:
        celery_logger.info(
            f'Поздравели с днём рождения {created_count} пользователей'
        )
