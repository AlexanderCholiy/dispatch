from typing import Optional

from celery import shared_task
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from core.constants import DATETIME_FORMAT, POLLING_OVERDUE_THRESHOLD
from core.loggers import celery_logger
from notifications.models import Notification, NotificationLevel

from .constants import (
    AVR_CATEGORY,
    DGU_CATEGORY,
    EKS_CATEGORY,
    END_STATUS_NAME,
    ON_HOLD_STATUS_NAME,
    RVR_CATEGORY,
    STATUSES_FOR_AUTOCLOSE,
    WAIT_ACCEPTANCE_STATUS_NAME,
)
from .models import Incident, IncidentStatus, IncidentStatusHistory


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=15,
    queue='low',
    soft_time_limit=30,
    time_limit=40,
    ignore_result=True,
    acks_late=True,
)
def close_incident_auto(self, incident_id: int):
    """Задача для автоматического закрытия инцидента."""
    try:
        status_history_qs = (
            IncidentStatusHistory.objects
            .select_related('status', 'status__status_type')
            .order_by('-insert_date', '-id')
        )

        incident = (
            Incident.objects
            .select_related('responsible_user')
            .prefetch_related(
                'categories',
                Prefetch(
                    'status_history',
                    queryset=status_history_qs,
                    to_attr='prefetched_status_history'
                ),
            )
            .get(pk=incident_id)
        )

        last_status: Optional[IncidentStatus] = (
            incident.prefetched_status_history[0].status
            if incident.prefetched_status_history
            else None
        )

        if not incident.auto_close_date:
            celery_logger.debug(
                f'Инцидент {incident} не имеет даты автозакрытия. Пропуск.'
            )
            return

        if not last_status or last_status.name not in STATUSES_FOR_AUTOCLOSE:
            celery_logger.debug(
                f'Статус инцидента {incident}: {last_status}. Пропуск.'
            )
            return

        now = timezone.now()

        if now < incident.auto_close_date or incident.is_incident_finish:
            return

        closed_status, _ = IncidentStatus.objects.get_or_create(
            name=END_STATUS_NAME
        )

        close_time = timezone.localtime(incident.auto_close_date)
        formatted_time = close_time.strftime(DATETIME_FORMAT)

        comments = (
            f'Автоматическое закрытие по таймеру ({formatted_time})'
        )

        incident.is_incident_finish = True
        incident.statuses.add(closed_status)

        category_names = {
            c.name for c in incident.categories.all()
        }

        IncidentStatusHistory.objects.create(
            incident=incident,
            status=closed_status,
            comments=comments,
            is_avr_category=AVR_CATEGORY in category_names,
            is_rvr_category=RVR_CATEGORY in category_names,
            is_dgu_category=DGU_CATEGORY in category_names,
            is_eks_category=EKS_CATEGORY in category_names,
        )

        if AVR_CATEGORY in category_names:
            incident.avr_end_date = (
                now
                if (
                    incident.avr_start_date
                    and not incident.avr_end_date
                )
                else incident.avr_end_date
            )
        if RVR_CATEGORY in category_names:
            incident.rvr_end_date = (
                now
                if (
                    incident.rvr_start_date
                    and not incident.rvr_end_date
                )
                else incident.rvr_end_date
            )
        if DGU_CATEGORY in category_names:
            incident.dgu_end_date = (
                now
                if (
                    incident.dgu_start_date
                    and not incident.dgu_end_date
                )
                else incident.dgu_end_date
            )
        if EKS_CATEGORY in category_names:
            incident.eks_end_date = (
                now
                if (
                    incident.eks_start_date
                    and not incident.eks_end_date
                )
                else incident.eks_end_date
            )

        incident.auto_close_date = None
        incident.save()

        if incident.responsible_user:
            Notification.objects.create(
                user=incident.responsible_user,
                title=f'Автозакрытие инцидента: {incident}',
                message=comments,
                level=NotificationLevel.MEDIUM,
                data={'incident_id': incident.id},
            )

        celery_logger.debug(f'Инцидент {incident}: {comments}')

    except Incident.DoesNotExist:
        celery_logger.error(f'Инцидент ID: {incident_id} не найден.')
    except Exception as e:
        celery_logger.exception(
            f'Ошибка при автозакрытии инцидента {incident_id}: {e}'
        )
        raise self.retry(exc=e, countdown=60)


@shared_task(
    queue='low',
    ignore_result=True,
    soft_time_limit=30,
    time_limit=45,
)
def check_stale_auto_closes():
    """
    Периодическая задача опроса (polling).
    Проверяет инциденты с наступившей auto_close_date (включая долгосрочные,
    которые сигнал не ставил в RabbitMQ) и запускает их закрытие.
    """
    now = timezone.now()

    stale_incidents = Incident.objects.filter(
        auto_close_date__isnull=False,
        auto_close_date__lte=now,
        is_incident_finish=False,
    ).only('id', 'auto_close_date')

    count = 0
    for incident in stale_incidents:
        delay = now - incident.auto_close_date

        if delay > POLLING_OVERDUE_THRESHOLD:
            celery_logger.warning(
                f'Инцидент {incident.id}: автозакрытие просрочено на {delay} '
                f'(план: {incident.auto_close_date}). Принудительное закрытие.'
            )
        else:
            celery_logger.debug(
                f'Инцидент {incident.id}: наступило время автозакрытия '
                f'({incident.auto_close_date}). Запуск задачи.'
            )

        close_incident_auto.delay(incident.id)
        count += 1

    if count > 0:
        celery_logger.debug(
            f'Отправлено на автозакрытие {count} инцидентов.'
        )
    else:
        celery_logger.debug('Инцидентов для автозакрытия не найдено.')

    updated_count = Incident.objects.filter(
        auto_close_date__isnull=False,
        is_incident_finish=True,
    ).update(auto_close_date=None)

    if updated_count:
        celery_logger.debug(
            f'Успешно очищено auto_close_date у {updated_count} закрытых '
            'инцидентов.'
        )
    else:
        celery_logger.debug(
            'Нет закрытых инцидентов с выставленной датой автозакрытия.'
        )


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=15,
    queue='low',
    soft_time_limit=30,
    time_limit=40,
    ignore_result=True,
    acks_late=True,
)
def wake_up_incident_from_hold(self, incident_id: int):
    """Задача для возврата инцидента в работу по истечении времени отсрочки."""
    try:
        status_history_qs = (
            IncidentStatusHistory.objects
            .select_related('status')
            .order_by('-insert_date', '-id')
        )

        with transaction.atomic():
            incident = (
                Incident.objects
                .select_for_update()
                .prefetch_related(
                    'categories',
                    Prefetch(
                        'status_history',
                        queryset=status_history_qs,
                        to_attr='prefetched_status_history',
                    ),
                )
                .get(pk=incident_id)
            )

            # Если другая задача уже успела обработать инцидент — выходим
            if not incident.on_hold_until or incident.is_incident_finish:
                celery_logger.debug(
                    f'Инцидент {incident}: отсрочка уже снята или инцидент '
                    'завершен. Пропуск.'
                )
                return

            now = timezone.now()
            if now < incident.on_hold_until:
                celery_logger.debug(
                    f'Инцидент {incident}: время отсрочки перенесено на '
                    f'{incident.on_hold_until}. Пропуск.'
                )
                return

            last_status: IncidentStatus | None = (
                incident.prefetched_status_history[0].status
                if incident.prefetched_status_history
                else None
            )

            hold_time = timezone.localtime(incident.on_hold_until)
            formatted_time = hold_time.strftime(DATETIME_FORMAT)
            comment_text = (
                f'Истек срок отсрочки ({formatted_time}). '
                'Инцидент возвращен в работу.'
            )

            incident.was_read = False
            incident.on_hold_until = None

            if last_status and last_status.name == ON_HOLD_STATUS_NAME:
                wait_status, _ = IncidentStatus.objects.get_or_create(
                    name=WAIT_ACCEPTANCE_STATUS_NAME
                )

                category_names = {c.name for c in incident.categories.all()}

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=wait_status,
                    comments=comment_text,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )

            incident.save(
                update_fields=['was_read', 'on_hold_until', 'update_date']
            )

            celery_logger.debug(f'Инцидент {incident}: {comment_text}')

    except Incident.DoesNotExist:
        celery_logger.error(f'Инцидент ID: {incident_id} не найден.')
    except Exception as e:
        celery_logger.exception(
            f'Ошибка при снятии инцидента {incident_id} с отсрочки: {e}'
        )
        raise self.retry(exc=e, countdown=60)


@shared_task(
    queue='low',
    ignore_result=True,
    soft_time_limit=30,
    time_limit=45,
)
def check_stale_on_hold():
    """
    Периодическая задача опроса (polling).
    Проверяет инциденты с наступившей on_hold_until (включая долгосрочные,
    которые сигнал не ставил в RabbitMQ) и запускает их возврат в работу.
    """
    now = timezone.now()

    stale_incidents = Incident.objects.filter(
        on_hold_until__isnull=False,
        on_hold_until__lte=now,
        is_incident_finish=False,
    ).only('id', 'on_hold_until')

    count = 0
    for incident in stale_incidents:
        delay = now - incident.on_hold_until

        if delay > POLLING_OVERDUE_THRESHOLD:
            celery_logger.warning(
                f'Инцидент {incident.id}: '
                f'снятие с отсрочки просрочено на {delay} '
                f'(план: {incident.on_hold_until}). '
                'Принудительный возврат в работу.'
            )
        else:
            celery_logger.debug(
                f'Инцидент {incident.id}: '
                'наступило время возврата из отсрочки '
                f'({incident.on_hold_until}). Запуск задачи.'
            )

        wake_up_incident_from_hold.delay(incident.id)
        count += 1

    if count > 0:
        celery_logger.debug(
            f'Отправлено на возврат из отсрочки {count} инцидентов.'
        )
    else:
        celery_logger.debug('Инцидентов для возврата из отсрочки не найдено.')

    updated_count = Incident.objects.filter(
        on_hold_until__isnull=False,
        is_incident_finish=True,
    ).update(on_hold_until=None)

    if updated_count:
        celery_logger.debug(
            f'Успешно очищено on_hold_until у {updated_count} закрытых '
            'инцидентов.'
        )
    else:
        celery_logger.debug(
            'Нет закрытых инцидентов с выставленной датой отсрочки.'
        )
