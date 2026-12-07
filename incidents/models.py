from datetime import datetime, timedelta
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import CheckConstraint, F, Q
from django.db.models.functions import Least
from django.utils import timezone

from core.constants import (
    DATETIME_FORMAT,
    MAX_LG_DESCRIPTION,
    MAX_ST_DESCRIPTION,
)
from core.models import Detail
from core.utils import timedelta_to_human_time
from ts.models import (
    AVRContractor,
    BaseStation,
    ContractorEmail,
    Pole,
    Region,
    Vols,
    VolsContractor,
)
from users.models import User

from .constants import (
    AVR_CATEGORY,
    DEFAULT_IS_YT_TRACKER_CONTROLLED,
    DGU_CATEGORY,
    DGU_SLA_IN_PROGRESS_DEADLINE_IN_HOURS,
    DGU_SLA_WAITING_DEADLINE_IN_HOURS,
    EKS_CATEGORY,
    EKS_SLA_IN_PROGRESS_DEADLINE_IN_HOURS,
    EKS_SLA_WAITING_DEADLINE_IN_HOURS,
    INCIDENT_CODE_PREFIX,
    INCIDENT_COMMENT_MAX_PREVIEW_LEN,
    MAX_CODE_LEN,
    MAX_COMMENT_TEXT_LEN,
    MAX_FUTURE_END_DELTA,
    MAX_INCIDENT_FAVORITE_PRIORITY,
    MAX_STATUS_COMMENT_LEN,
    RVR_CATEGORY,
)


def get_default_status_type():
    contractor, _ = StatusType.objects.get_or_create(
        name='По умолчанию',
        defaults={'css_class': 'default'}
    )
    return contractor.pk


class SLAStatus(models.TextChoices):
    # Используй value такой же как у классов IncidentStatus
    EMPTY = ('empty', 'Отсутсвует')
    IN_PROGRESS = ('in-progress', 'В работе')
    WAITING = ('waiting', 'Менее часа')
    EXPIRED_OPEN = ('expired-open', 'Просрочен (открыт)')
    EXPIRED_CLOSED = ('expired-closed', 'Просрочен (закрыт)')
    CLOSED_ON_TIME = ('closed', 'Закрыт вовремя')


class TimeStatus(models.TextChoices):
    EMPTY = ('empty', 'Отсутсвует')
    IN_PROGRESS = (
        'in-progress', f'Менее {DGU_SLA_IN_PROGRESS_DEADLINE_IN_HOURS} ч'
    )
    WAITING = ('waiting', 'Менее 15 дн')
    EXPIRED_OPEN = ('expired-open', 'Более 15 дн (открыт)')
    EXPIRED_CLOSED = ('expired-closed', 'Более 15 дн (закрыт)')
    CLOSED_ON_TIME = ('closed', 'Закрыт за 15 дн')


class FavoritePriority(models.TextChoices):
    NORMAL = ('normal', 'Обычный')
    IMPORTANT = ('important', 'Важный')


class IncidentLinkType(models.TextChoices):
    # Односторонняя связь (зеркало такое же):
    RELATED = ('related', 'Связана с')
    DUPLICATE = ('duplicate', 'Дублирует')
    # Двусторонняя связь (зеркало инвертируется):
    PARENT = ('parent', 'Родительская')
    SUBTASK = ('subtask', 'Подзадача')
    BLOCKS = ('blocks', 'Блокирует')
    DEPENDS_ON = ('depends_on', 'Зависит от')


class Incident(models.Model):
    """Таблица инцидентов"""
    insert_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата и время добавления',
        db_index=True,
    )
    update_date = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата и время редактирования'
    )
    incident_date = models.DateTimeField(
        null=False,
        verbose_name='Дата и время регистрации инцидента',
        db_index=True
    )
    is_incident_finish = models.BooleanField(
        default=False,
        verbose_name='Обработка заявки завершена',
        db_index=True
    )
    incident_finish_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время завершения инцидента',
        db_index=True
    )
    pole = models.ForeignKey(
        Pole,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Связанная опора',
        db_index=True
    )
    base_station = models.ForeignKey(
        BaseStation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Базовая станция',
        db_index=True
    )
    vols = models.ForeignKey(
        Vols,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='ВОЛС',
        db_index=True
    )
    vols_contractor = models.ForeignKey(
        VolsContractor,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Подрядчик ВОЛС',
    )
    responsible_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Ответственный пользователь',
        db_index=True
    )
    region_responsible_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='region_responsible_incidents',
        verbose_name='Ответственный по региону',
        db_index=True
    )
    incident_type = models.ForeignKey(
        'IncidentType',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Тип инцидента',
        db_index=True,
    )
    incident_subtype = models.ForeignKey(
        'IncidentSubType',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Подтип инцидента',
        db_index=True
    )
    rvr_priority = models.ForeignKey(
        'RVRPriority',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Приоритет РВР',
        db_index=True
    )
    statuses = models.ManyToManyField(
        'IncidentStatus',
        through='IncidentStatusHistory',
        blank=True,
        related_name='incidents',
        verbose_name='Статус инцидента',
    )
    is_auto_incident = models.BooleanField(
        default=True,
        verbose_name='Сформирован автоматически',
    )
    code = models.CharField(
        verbose_name='Код',
        max_length=MAX_CODE_LEN,
        null=True,
        blank=True,
        unique=True,
        help_text='Используется в заголовках писем'
    )
    categories = models.ManyToManyField(
        'IncidentCategory',
        through='IncidentCategoryRelation',
        blank=True,
        related_name='incidents',
        verbose_name='Категории инцидента',
    )
    avr_start_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время передачи на АВР',
    )
    avr_end_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время закрытия АВР',
    )
    rvr_start_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время передачи на РВР',
    )
    rvr_end_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время закрытия РВР',
    )
    dgu_start_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время передачи на ДГУ',
    )
    dgu_end_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время закрытия ДГУ',
    )
    eks_start_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время передачи на ЭКС',
    )
    eks_end_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время закрытия ЭКС',
    )
    disable_thread_auto_link = models.BooleanField(
        default=False,
        verbose_name='Запрет авто-привязки по email цепочке',
        help_text='Если True, инцидент исключается из авто-матчинга по thread'
    )
    is_yt_tracker_controlled = models.BooleanField(
        default=DEFAULT_IS_YT_TRACKER_CONTROLLED,
        verbose_name='Использовать web форму YandexTracker',
        help_text=(
            'Если True, управление этим инцидентом происходит из интерфейса '
            'YandexTracker'
        )
    )
    was_read = models.BooleanField(
        default=True,
        verbose_name='Прочитано',
        db_index=True,
        help_text='Был ли просмотрен диспетчером',
    )
    auto_close_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата и время автоматического закрытия',
        db_index=True,
    )
    related_incidents = models.ManyToManyField(
        'self',
        through='IncidentLink',
        symmetrical=False,
        blank=True,
        verbose_name='Связанные инциденты',
        help_text=(
            'Инциденты, входящие в группу (управляется через типы связей)'
        )
    )
    source_type = models.ForeignKey(
        'IncidentSourceType',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incidents',
        verbose_name='Источник регистрации',
        db_index=True,
    )
    on_hold_until = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Отложен до',
        db_index=True,
    )

    class Meta:
        verbose_name = 'инцидент'
        verbose_name_plural = 'Инциденты'
        constraints = [
            CheckConstraint(
                check=(
                    Q(avr_end_date__gte=F('avr_start_date'))
                    | Q(avr_end_date__isnull=True)
                    | Q(avr_start_date__isnull=True)
                ),
                name='avr_end_after_start',
            ),
            CheckConstraint(
                check=(
                    Q(rvr_end_date__gte=F('rvr_start_date'))
                    | Q(rvr_end_date__isnull=True)
                    | Q(rvr_start_date__isnull=True)
                ),
                name='rvr_end_after_start',
            ),
            CheckConstraint(
                check=(
                    Q(dgu_end_date__gte=F('dgu_start_date'))
                    | Q(dgu_end_date__isnull=True)
                    | Q(dgu_start_date__isnull=True)
                ),
                name='dgu_end_after_start',
            ),
            CheckConstraint(
                check=(
                    Q(eks_end_date__gte=F('eks_start_date'))
                    | Q(eks_end_date__isnull=True)
                    | Q(eks_start_date__isnull=True)
                ),
                name='eks_end_after_start',
            ),
            CheckConstraint(
                check=(
                    Q(
                        avr_start_date__gte=Least(
                            F('insert_date'), F('incident_date')
                        )
                    )
                    | Q(avr_start_date__isnull=True)
                ),
                name='avr_start_after_min_date',
            ),
            CheckConstraint(
                check=(
                    Q(
                        rvr_start_date__gte=Least(
                            F('insert_date'), F('incident_date')
                        )
                    )
                    | Q(rvr_start_date__isnull=True)
                ),
                name='rvr_start_after_min_date',
            ),
            CheckConstraint(
                check=(
                    Q(
                        dgu_start_date__gte=Least(
                            F('insert_date'), F('incident_date')
                        )
                    )
                    | Q(dgu_start_date__isnull=True)
                ),
                name='dgu_start_after_min_date',
            ),
            CheckConstraint(
                check=(
                    Q(
                        eks_start_date__gte=Least(
                            F('insert_date'), F('incident_date')
                        )
                    )
                    | Q(eks_start_date__isnull=True)
                ),
                name='eks_start_after_min_date',
            )
        ]

    def __str__(self):
        return self.code or f'ID-{self.pk}'

    def save(self, *args, **kwargs):
        if not self.incident_date:
            self.incident_date = timezone.now()

        self.full_clean()

        if self.is_incident_finish and not self.incident_finish_date:
            self.incident_finish_date = timezone.now()
        elif not self.is_incident_finish:
            # Если вдруг снова открыли:
            self.incident_finish_date = None

        if self.is_incident_finish and self.on_hold_until is not None:
            self.on_hold_until = None
            if (
                'update_fields' in kwargs
                and kwargs['update_fields'] is not None
            ):
                update_fields = set(kwargs['update_fields'])
                update_fields.add('on_hold_until')
                kwargs['update_fields'] = list(update_fields)

        is_new = self.pk is None
        super().save(*args, **kwargs)

        # Автогенерация кода:
        if not self.is_yt_tracker_controlled and not self.code:
            self.code = f'{INCIDENT_CODE_PREFIX}-{self.pk}'
            super().save(update_fields=['code'])

        # Категория по умолчанию:
        if is_new and not self.categories.exists():
            avr_category, _ = IncidentCategory.objects.get_or_create(
                name=AVR_CATEGORY
            )
            IncidentCategoryRelation.objects.get_or_create(
                incident=self,
                category=avr_category
            )

    def clean(self):
        errors = {}
        now = timezone.now()
        insert_date = self.insert_date or now
        incident_date = self.incident_date or insert_date
        min_date = timezone.localtime(min(insert_date, incident_date))

        max_future_date = now + MAX_FUTURE_END_DELTA

        if self.incident_subtype and not self.incident_type:
            errors['incident_subtype'] = (
                'Нельзя выбрать подтип без типа инцидента.'
            )

        if self.incident_type and self.incident_subtype:
            exists = TypeSubTypeRelation.objects.filter(
                incident_type=self.incident_type,
                incident_subtype=self.incident_subtype
            ).exists()

            if not exists:
                available_types_qs = TypeSubTypeRelation.objects.filter(
                    incident_subtype=self.incident_subtype
                ).select_related('incident_type')

                available_types = sorted(
                    [f'"{v.incident_type.name}"' for v in available_types_qs]
                )

                if available_types:
                    error_msg = (
                        'Выбранный подтип '
                        'не относится к данному типу инцидента. '
                        'Доступны следующие типы: '
                        f'{", ".join(available_types)}.'
                    )
                else:
                    error_msg = (
                        'Выбранный подтип '
                        'не привязан ни к одному типу инцидента.'
                        'Проверьте корректность данных в справочнике.'
                    )

                errors['incident_subtype'] = error_msg

        if self.region_responsible_user and self.pole and self.pole.region:
            available_users = list(
                User.objects
                .filter(
                    is_incident_responsible=True,
                    incident_regions__id=self.pole.region_id,
                )
                .order_by('last_name', 'first_name')
            )

            user_strs = [str(u) for u in available_users]

            if str(self.region_responsible_user) not in user_strs:
                available_list = ', '.join(
                    f'"{u}"' for u in user_strs
                ) or 'нет доступных пользователей'

                errors['region_responsible_user'] = (
                    f'Ответсвенный не назначен в регион '
                    f'"{self.pole.region}". '
                    f'Доступны: {available_list}.'
                )

        if self.avr_start_date and self.avr_end_date:
            if self.avr_end_date < self.avr_start_date:
                errors['avr_end_date'] = (
                    'Дата закрытия АВР не может быть раньше даты начала.'
                )

        if self.rvr_start_date and self.rvr_end_date:
            if self.rvr_end_date < self.rvr_start_date:
                errors['rvr_end_date'] = (
                    'Дата закрытия РВР не может быть раньше даты начала.'
                )

        if self.dgu_start_date and self.dgu_end_date:
            if self.dgu_end_date < self.dgu_start_date:
                errors['dgu_end_date'] = (
                    'Дата закрытия ДГУ не может быть раньше даты начала.'
                )

        if self.eks_start_date and self.eks_end_date:
            if self.eks_end_date < self.eks_start_date:
                errors['eks_end_date'] = (
                    'Дата закрытия ЭКС не может быть раньше даты начала.'
                )

        if self.avr_start_date and self.avr_start_date < min_date:
            errors['avr_start_date'] = (
                'Дата начала АВР не может быть раньше '
                f'{min_date.strftime(DATETIME_FORMAT)}'
            )

        if self.rvr_start_date and self.rvr_start_date < min_date:
            errors['rvr_start_date'] = (
                'Дата начала РВР не может быть раньше '
                f'{min_date.strftime(DATETIME_FORMAT)}'
            )

        if self.dgu_start_date and self.dgu_start_date < min_date:
            errors['dgu_start_date'] = (
                'Дата начала ДГУ не может быть раньше '
                f'{min_date.strftime(DATETIME_FORMAT)}'
            )

        if self.eks_start_date and self.eks_start_date < min_date:
            errors['eks_start_date'] = (
                'Дата начала ЭКС не может быть раньше '
                f'{min_date.strftime(DATETIME_FORMAT)}'
            )

        if self.avr_end_date and self.avr_end_date > max_future_date:
            errors['avr_end_date'] = (
                'Дата закрытия АВР не может быть позже '
                f'{max_future_date.strftime(DATETIME_FORMAT)}'
            )

        if self.rvr_end_date and self.rvr_end_date > max_future_date:
            errors['rvr_end_date'] = (
                'Дата закрытия РВР не может быть позже '
                f'{max_future_date.strftime(DATETIME_FORMAT)}'
            )

        if self.dgu_end_date and self.dgu_end_date > max_future_date:
            errors['dgu_end_date'] = (
                'Дата закрытия ДГУ не может быть позже '
                f'{max_future_date.strftime(DATETIME_FORMAT)}'
            )

        if self.eks_end_date and self.eks_end_date > max_future_date:
            errors['eks_end_date'] = (
                'Дата закрытия ЭКС не может быть позже '
                f'{max_future_date.strftime(DATETIME_FORMAT)}'
            )

        if errors:
            raise ValidationError(errors)

    @property
    def ttl_label(self) -> str:
        """TTL инцидента: от регистрации до закрытия (или текущего момента)."""
        end_date = self.incident_finish_date or timezone.now()
        return self._delta_label(self.incident_date, end_date)

    @property
    def is_sla_avr_expired(self) -> Optional[bool]:
        is_expired = None
        if (
            self.incident_type
            and self.incident_type.sla_deadline
            and self.avr_start_date
        ):
            check_date = self.avr_end_date or timezone.now()
            sla_deadline = self.avr_start_date + timedelta(
                minutes=self.incident_type.sla_deadline
            )
            is_expired = sla_deadline < check_date
        return is_expired
    is_sla_avr_expired.fget.short_description = 'Просрочен ли SLA (АВР)'

    @property
    def is_sla_rvr_expired(self) -> Optional[bool]:
        is_expired = None
        if (
            self.rvr_priority
            and self.rvr_priority.sla_deadline
            and self.rvr_start_date
        ):
            check_date = self.rvr_end_date or timezone.now()
            sla_deadline = self.rvr_start_date + timedelta(
                minutes=self.rvr_priority.sla_deadline
            )
            is_expired = sla_deadline < check_date
        return is_expired
    is_sla_rvr_expired.fget.short_description = 'Просрочен ли SLA (РВР)'

    @property
    def is_sla_dgu_expired(self) -> Optional[bool]:
        if not self.dgu_start_date:
            return None

        end_date = self.dgu_end_date or timezone.now()
        elapsed = end_date - self.dgu_start_date

        return elapsed > timedelta(
            hours=DGU_SLA_WAITING_DEADLINE_IN_HOURS
        )
    is_sla_dgu_expired.fget.short_description = 'Просрочен ли SLA (ДГУ)'

    @property
    def is_sla_eks_expired(self) -> Optional[bool]:
        if not self.eks_start_date:
            return None

        end_date = self.eks_end_date or timezone.now()
        elapsed = end_date - self.eks_start_date

        return elapsed > timedelta(
            hours=EKS_SLA_WAITING_DEADLINE_IN_HOURS
        )
    is_sla_eks_expired.fget.short_description = 'Просрочен ли SLA (ЭКС)'

    @property
    def avr_contractor(self) -> Optional[AVRContractor]:
        return self.pole.avr_contractor if self.pole else None
    avr_contractor.fget.short_description = 'Подрядчик по АВР'

    @property
    def sla_avr_deadline(self) -> Optional[datetime]:
        if (
            self.incident_type
            and self.incident_type.sla_deadline
            and self.avr_start_date
        ):
            return self.avr_start_date + timedelta(
                minutes=self.incident_type.sla_deadline
            )
        return None
    sla_avr_deadline.fget.short_description = 'Срок устранения АВР'

    @property
    def sla_rvr_deadline(self) -> Optional[datetime]:
        if (
            self.rvr_priority
            and self.rvr_priority.sla_deadline
            and self.rvr_start_date
        ):
            return self.rvr_start_date + timedelta(
                minutes=self.rvr_priority.sla_deadline
            )
        return None
    sla_rvr_deadline.fget.short_description = 'Срок устранения РВР'

    @property
    def sla_dgu_deadline(self) -> Optional[datetime]:
        if self.dgu_start_date:
            return self.dgu_start_date + timedelta(
                hours=DGU_SLA_WAITING_DEADLINE_IN_HOURS
            )
        return None
    sla_dgu_deadline.fget.short_description = 'Срок устранения ДГУ'

    @property
    def sla_eks_deadline(self) -> Optional[datetime]:
        if self.eks_start_date:
            return self.eks_start_date + timedelta(
                hours=EKS_SLA_WAITING_DEADLINE_IN_HOURS
            )
        return None
    sla_eks_deadline.fget.short_description = 'Срок устранения ЭКС'

    @property
    def avr_duration(self) -> Optional[timedelta]:
        """Длительность АВР."""
        if not self.avr_start_date:
            return None

        end_date = self.avr_end_date or timezone.now()
        return end_date - self.avr_start_date
    avr_duration.fget.short_description = 'Длительность АВР'

    @property
    def avr_duration_val_label(self) -> Optional[str]:
        """Длительность АВР в человекочитаемом виде."""
        avr_duration = self.avr_duration
        if avr_duration is None:
            return None
        return timedelta_to_human_time(avr_duration)

    @property
    def rvr_duration(self) -> Optional[timedelta]:
        """Длительность РВР."""
        if not self.rvr_start_date:
            return None

        end_date = self.rvr_end_date or timezone.now()
        return end_date - self.rvr_start_date
    rvr_duration.fget.short_description = 'Длительность РВР'

    @property
    def rvr_duration_val_label(self) -> Optional[str]:
        """Длительность РВР в человекочитаемом виде."""
        rvr_duration = self.rvr_duration
        if rvr_duration is None:
            return None
        return timedelta_to_human_time(rvr_duration)

    @property
    def dgu_duration(self) -> Optional[timedelta]:
        """Длительность дизеления (ДГУ)."""
        if not self.dgu_start_date:
            return None

        end_date = self.dgu_end_date or timezone.now()
        return end_date - self.dgu_start_date
    dgu_duration.fget.short_description = 'Длительность дизеления'

    @property
    def eks_duration(self) -> Optional[timedelta]:
        """Длительность проведения эксплуатационных работ (ЭКС)."""
        if not self.eks_start_date:
            return None

        end_date = self.eks_end_date or timezone.now()
        return end_date - self.eks_start_date
    eks_duration.fget.short_description = (
        'Длительность проведения эксплуатационных работ'
    )

    @property
    def sla_avr_status(self) -> Optional[SLAStatus]:
        return self._get_sla_status('avr')

    @property
    def sla_rvr_status(self) -> Optional[SLAStatus]:
        return self._get_sla_status('rvr')

    @property
    def sla_dgu_status(self) -> Optional[TimeStatus]:
        return self._get_sla_status('dgu')

    @property
    def sla_eks_status(self) -> Optional[TimeStatus]:
        return self._get_sla_status('eks')

    @property
    def dgu_duration_val_label(self) -> Optional[str]:
        dgu_duration = self.dgu_duration
        if dgu_duration is None:
            return

        return timedelta_to_human_time(dgu_duration)

    @property
    def eks_duration_val_label(self) -> Optional[str]:
        eks_duration = self.eks_duration
        if eks_duration is None:
            return

        return timedelta_to_human_time(eks_duration)

    def _get_sla_status(
        self, category: str
    ) -> Optional[SLAStatus | TimeStatus]:
        now = timezone.now()
        category = category.lower()

        # ---------- AVR ----------
        if category == 'avr':
            start = self.avr_start_date
            end = self.avr_end_date

            if (
                not start
                or not self.incident_type
                or not self.incident_type.sla_deadline
            ):
                return None

            sla_delta = timedelta(minutes=self.incident_type.sla_deadline)
            deadline = start + sla_delta

            if end:
                if self.is_sla_avr_expired:
                    return SLAStatus.EXPIRED_CLOSED
                return SLAStatus.CLOSED_ON_TIME

            remaining = (deadline - now).total_seconds()
            if remaining < 0:
                return SLAStatus.EXPIRED_OPEN
            if remaining <= 3600:
                return SLAStatus.WAITING
            return SLAStatus.IN_PROGRESS

        # ---------- RVR ----------
        if category == 'rvr':
            start = self.rvr_start_date
            end = self.rvr_end_date

            if (
                not start
                or not self.rvr_priority
                or not self.rvr_priority.sla_deadline
            ):
                return None

            sla_delta = timedelta(minutes=self.rvr_priority.sla_deadline)
            deadline = start + sla_delta

            if end:
                if self.is_sla_rvr_expired:
                    return SLAStatus.EXPIRED_CLOSED
                return SLAStatus.CLOSED_ON_TIME

            remaining = (deadline - now).total_seconds()
            if remaining < 0:
                return SLAStatus.EXPIRED_OPEN
            if remaining <= 3600:
                return SLAStatus.WAITING
            return SLAStatus.IN_PROGRESS

        # ---------- DGU ----------
        if category == 'dgu':
            start = self.dgu_start_date
            end = self.dgu_end_date

            if not start:
                return None

            end_date = end or now
            elapsed = end_date - start

            in_progress_limit = timedelta(
                hours=DGU_SLA_IN_PROGRESS_DEADLINE_IN_HOURS
            )
            waiting_limit = timedelta(hours=DGU_SLA_WAITING_DEADLINE_IN_HOURS)

            if end:
                if elapsed > waiting_limit:
                    return TimeStatus.EXPIRED_CLOSED
                return TimeStatus.CLOSED_ON_TIME

            if elapsed < in_progress_limit:
                return TimeStatus.IN_PROGRESS
            if elapsed < waiting_limit:
                return TimeStatus.WAITING
            return TimeStatus.EXPIRED_OPEN

        # ---------- EKS ----------
        if category == 'eks':
            start = self.eks_start_date
            end = self.eks_end_date

            if not start:
                return None

            end_date = end or now
            elapsed = end_date - start

            in_progress_limit = timedelta(
                hours=EKS_SLA_IN_PROGRESS_DEADLINE_IN_HOURS
            )
            waiting_limit = timedelta(hours=EKS_SLA_WAITING_DEADLINE_IN_HOURS)

            # Закрыт
            if end:
                if elapsed > waiting_limit:
                    return TimeStatus.EXPIRED_CLOSED
                return TimeStatus.CLOSED_ON_TIME

            # Открыт
            if elapsed < in_progress_limit:
                return TimeStatus.IN_PROGRESS
            if elapsed < waiting_limit:
                return TimeStatus.WAITING
            return TimeStatus.EXPIRED_OPEN

        return None

    def _delta_label(self, start_date, end_date) -> Optional[str]:
        """Человекочитаемая дельта между двумя датами или None."""
        if not start_date or not end_date:
            return None
        return timedelta_to_human_time(end_date - start_date)

    @property
    def avr_transfer_delta_label(self) -> Optional[str]:
        """Время от регистрации до передачи на АВР."""
        return self._delta_label(self.incident_date, self.avr_start_date)

    @property
    def rvr_transfer_delta_label(self) -> Optional[str]:
        """Время от регистрации до передачи на РВР."""
        return self._delta_label(self.incident_date, self.rvr_start_date)

    @property
    def eks_transfer_delta_label(self) -> Optional[str]:
        """Время от регистрации до передачи на ЭКС."""
        return self._delta_label(self.incident_date, self.eks_start_date)

    @property
    def dgu_transfer_delta_label(self) -> Optional[str]:
        """Время от регистрации до передачи на ДГУ."""
        return self._delta_label(self.incident_date, self.dgu_start_date)

    @property
    def avr_close_to_finish_delta_label(self) -> Optional[str]:
        """Время от закрытия АВР до завершения инцидента."""
        return self._delta_label(self.avr_end_date, self.incident_finish_date)

    @property
    def rvr_close_to_finish_delta_label(self) -> Optional[str]:
        """Время от закрытия РВР до завершения инцидента."""
        return self._delta_label(self.rvr_end_date, self.incident_finish_date)

    @property
    def eks_close_to_finish_delta_label(self) -> Optional[str]:
        """Время от закрытия ЭКС до завершения инцидента."""
        return self._delta_label(self.eks_end_date, self.incident_finish_date)

    @property
    def dgu_close_to_finish_delta_label(self) -> Optional[str]:
        """Время от закрытия ДГУ до завершения инцидента."""
        return self._delta_label(self.dgu_end_date, self.incident_finish_date)


class IncidentHistory(models.Model):
    incident = models.ForeignKey(
        'Incident',
        on_delete=models.CASCADE,
        related_name='history',
        verbose_name='Инцидент',
        db_index=True
    )
    action = models.CharField(
        verbose_name='Действие',
        help_text='Описание действия, совершённого с инцидентом',
        max_length=MAX_LG_DESCRIPTION
    )
    performed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Пользователь',
    )
    insert_date = models.DateTimeField(
        default=timezone.now,
        verbose_name='Дата и время добавления',
        db_index=True
    )

    class Meta:
        verbose_name = 'История инцидента'
        verbose_name_plural = 'История инцидентов'
        ordering = ['-insert_date']

    def __str__(self):
        return f'{self.action[:MAX_ST_DESCRIPTION]}'


class IncidentCategory(Detail):
    """Категории инцидентов"""

    class Meta:
        verbose_name = 'категория инцидента'
        verbose_name_plural = 'Категории инцидентов'
        ordering = ['name']

    def __str__(self):
        return self.name


class IncidentSubType(Detail):
    """Подкатегории инцидентов"""

    class Meta:
        verbose_name = 'подтип инцидента'
        verbose_name_plural = 'Подтипы инцидентов'
        ordering = ['name']

    def __str__(self):
        return self.name


class IncidentCategoryRelation(models.Model):
    """Связь инцидента и категории"""
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='incident_category_links',
        verbose_name='Инцидент',
        db_index=True
    )
    category = models.ForeignKey(
        IncidentCategory,
        on_delete=models.CASCADE,
        related_name='incident_category_links',
        verbose_name='Категория',
        db_index=True
    )

    class Meta:
        verbose_name = 'связь инцидента и категории'
        verbose_name_plural = 'Связи инцидентов и категорий'
        constraints = [
            models.UniqueConstraint(
                fields=['incident', 'category'],
                name='unique_incident_category'
            )
        ]
        ordering = ['category']

    def __str__(self):
        return f'{self.incident} - {self.category}'


class TypeSubTypeRelation(models.Model):
    """Связь типа и подтипа инцидента"""
    incident_type = models.ForeignKey(
        'IncidentType',
        on_delete=models.CASCADE,
        related_name='type_subtype_links',
        verbose_name=' Тип инцидента'
    )
    incident_subtype = models.ForeignKey(
        IncidentSubType,
        on_delete=models.CASCADE,
        related_name='type_subtype_links',
        verbose_name='Подтип инцидента'
    )

    class Meta:
        verbose_name = 'связь типа и подтипа инцидента'
        verbose_name_plural = 'Связи типов и подтипов инцидентов'
        constraints = [
            models.UniqueConstraint(
                fields=['incident_type', 'incident_subtype'],
                name='unique_subtype_per_type'
            ),
        ]

    def __str__(self):
        return f'{self.incident_type} - {self.incident_subtype}'


class IncidentType(Detail):
    """Типы инцидентов"""
    sla_deadline = models.IntegerField(
        'Срок устранения аварии (мин)',
        null=True,
        blank=True
    )

    class Meta:
        verbose_name = 'тип инцидента'
        verbose_name_plural = 'Типы инцидентов'
        ordering = ['name']

    def clean(self):
        super().clean()
        if self.sla_deadline is not None and self.sla_deadline <= 0:
            raise ValidationError('SLA должен быть больше 0')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class RVRPriority(Detail):
    """Приоритет инцидентов РВР"""
    sla_deadline = models.IntegerField(
        'Срок устранения аварии (мин)',
        null=True,
        blank=True
    )

    class Meta:
        verbose_name = 'ПР'
        verbose_name_plural = 'Приоритет РВР'
        ordering = ['name']

    def clean(self):
        super().clean()
        if self.sla_deadline is not None and self.sla_deadline <= 0:
            raise ValidationError('SLA должен быть больше 0')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class StatusType(Detail):
    css_class = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        verbose_name='CSS-класс',
        null=False,
        blank=False,
        default='default',
        help_text=(
            'Используется для визуального отображения статуса в интерфейсе.'
        )
    )

    class Meta:
        verbose_name = 'тип статуса'
        verbose_name_plural = 'Типы статусов'

    def __str__(self):
        return self.name


class IncidentStatus(Detail):
    """Таблица статусов"""

    class Meta:
        verbose_name = 'статус инцидента'
        verbose_name_plural = 'Статусы инцидентов'
        ordering = ['name']

    status_type = models.ForeignKey(
        StatusType,
        on_delete=models.SET_DEFAULT,
        default=get_default_status_type,
        related_name='status_types',
        verbose_name='Тип статуса'
    )


class IncidentStatusHistory(models.Model):
    """Таблица статусов инцидентов"""
    incident = models.ForeignKey(
        Incident,
        db_index=True,
        related_name='status_history',
        on_delete=models.CASCADE
    )
    status = models.ForeignKey(
        IncidentStatus,
        related_name='status_history',
        on_delete=models.CASCADE,
        db_index=True
    )
    insert_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата и время добавления',
        db_index=True
    )
    author = models.ForeignKey(
        User,
        null=True,
        blank=True,
        related_name='status_history',
        on_delete=models.SET_NULL,
        verbose_name='Автор'
    )
    comments = models.CharField(
        verbose_name='Комментарий',
        null=True,
        blank=True,
        max_length=MAX_STATUS_COMMENT_LEN,
    )
    is_avr_category = models.BooleanField(
        default=True,
        verbose_name='Категория АВР'
    )
    is_rvr_category = models.BooleanField(
        default=False,
        verbose_name='Категория РВР'
    )
    is_dgu_category = models.BooleanField(
        default=False,
        verbose_name='Категория ДГУ'
    )
    is_eks_category = models.BooleanField(
        default=False,
        verbose_name='Категория ЭКС'
    )

    class Meta:
        verbose_name = 'история статусов инцидента'
        verbose_name_plural = 'История статусов инцидентов'
        unique_together = ('incident', 'status', 'insert_date')

    def __str__(self):
        return f'{self.status.name} [{self.insert_date}]'

    def get_categories_list(self):
        """Возвращает список категорий на момент смены статуса."""
        cats = []
        if self.is_avr_category:
            cats.append(AVR_CATEGORY)
        if self.is_rvr_category:
            cats.append(RVR_CATEGORY)
        if self.is_dgu_category:
            cats.append(DGU_CATEGORY)
        if self.is_eks_category:
            cats.append(EKS_CATEGORY)
        return cats


class Comment(models.Model):
    """Комментарии к инцидентам"""
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='comments',
        verbose_name='Инцидент',
        db_index=True
    )
    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='comments',
        verbose_name='Автор комментария',
        db_index=True
    )
    content = models.CharField(
        max_length=MAX_COMMENT_TEXT_LEN,
        verbose_name='Сообщение',
        db_index=True,
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания',
        db_index=True
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата обновления'
    )

    class Meta:
        ordering = ['created_at']
        verbose_name = 'комментарий'
        verbose_name_plural = 'Комментарии'
        constraints = [
            models.CheckConstraint(
                check=~Q(content__regex=r'^\s|\s$') & ~Q(content=''),
                name='content_not_empty_or_whitespace_edges'
            )
        ]

    def __str__(self):
        return (
            self.content[:INCIDENT_COMMENT_MAX_PREVIEW_LEN] + '...'
            if len(self.content) > INCIDENT_COMMENT_MAX_PREVIEW_LEN
            else self.content
        )


class IncidentChangeLog(models.Model):
    """Детальный журнал изменений полей инцидента."""
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='change_logs',
        verbose_name='Инцидент',
        db_index=True
    )
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Изменил пользователь',
        db_index=True
    )
    field_name = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        verbose_name='Поле',
        help_text='Название поля модели'
    )
    old_value = models.CharField(
        max_length=MAX_LG_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Старое значение',
        help_text='JSON строка или текст старого значения'
    )
    new_value = models.CharField(
        max_length=MAX_LG_DESCRIPTION,
        null=True,
        blank=True,
        verbose_name='Новое значение',
        help_text='JSON строка или текст нового значения'
    )
    created_at = models.DateTimeField(
        default=timezone.now,
        verbose_name='Дата изменения',
        db_index=True
    )

    class Meta:
        verbose_name = 'журнал'
        verbose_name_plural = 'Журналы изменений'
        ordering = ['-created_at', 'field_name', 'id']
        indexes = [
            models.Index(fields=['incident', '-created_at']),
        ]
        unique_together = ('incident', 'field_name', 'created_at')

    def clean(self):
        """Запрещает записи, если старое и новое значение идентичны."""
        super().clean()

        if not self.pk and self.old_value == self.new_value:
            raise ValidationError({
                'old_value': (
                    'Невозможно записать лог, '
                    'так как старое и новое значение идентичны.'
                ),
                'new_value': ('Значение не изменилось.')
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f'{self.incident} | {self.field_name}: '
            f'{self.old_value} → {self.new_value}'
        )


class IncidentLink(models.Model):
    """Промежуточная таблица для связей между инцидентами"""
    source_incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='source_links',
        verbose_name='Инициатор связи',
        db_index=True
    )
    target_incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='target_links',
        verbose_name='Целевой инцидент',
        db_index=True
    )
    link_type = models.CharField(
        max_length=MAX_ST_DESCRIPTION,
        choices=IncidentLinkType.choices,
        verbose_name='Тип связи'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания связи'
    )

    class Meta:
        verbose_name = 'cвязь инцидентов'
        verbose_name_plural = 'Связи инцидентов'
        unique_together = ('source_incident', 'target_incident')
        indexes = [
            models.Index(fields=['source_incident', 'target_incident']),
            models.Index(fields=['target_incident', 'source_incident']),
        ]

        constraints = [
            models.CheckConstraint(
                check=~models.Q(
                    source_incident_id=models.F('target_incident_id')
                ),
                name='no_self_link'
            ),
        ]

    def __str__(self):
        return (
            f'{self.source_incident} ({self.get_link_type_display()}) → '
            f'{self.target_incident}'
        )

    def clean(self):
        super().clean()
        if self.source_incident_id == self.target_incident_id:
            raise ValidationError(
                'Нельзя установить связь инцидента с самим собой.'
            )

        src = None
        if self.source_incident_id:
            try:
                src = self.source_incident
            except IncidentLink.source_incident.RelatedObjectDoesNotExist:
                src = Incident.objects.filter(
                    pk=self.source_incident_id
                ).first()

        tgt = None
        if self.target_incident_id:
            try:
                tgt = self.target_incident
            except IncidentLink.target_incident.RelatedObjectDoesNotExist:
                tgt = Incident.objects.filter(
                    pk=self.target_incident_id
                ).first()

        if not src or not tgt:
            return

        l_type = self.link_type
        src_finished = src.is_incident_finish or bool(src.auto_close_date)
        tgt_finished = tgt.is_incident_finish or bool(tgt.auto_close_date)

        # Все ПОДЗАДАЧИ должны быть закрыты.
        if (
            l_type == IncidentLinkType.PARENT
            and src_finished and not tgt_finished
        ) or (
            l_type == IncidentLinkType.SUBTASK
            and tgt_finished and not src_finished
        ):
            parent_incident = src if l_type == IncidentLinkType.PARENT else tgt
            subtask_incident = (
                tgt if l_type == IncidentLinkType.PARENT else src
            )

            raise ValidationError(
                'Нельзя установить связь, '
                f'так как родительский инцидент {parent_incident} '
                f'уже завершен, а подзадача {subtask_incident} еще открыта.'
            )

        # Все Блокирующие задачи должны быть закрыты:
        if (
            l_type == IncidentLinkType.DEPENDS_ON
            and src_finished and not tgt_finished
        ) or (
            l_type == IncidentLinkType.BLOCKS
            and tgt_finished and not src_finished
        ):
            dependent_incident = (
                src if l_type == IncidentLinkType.DEPENDS_ON else tgt
            )
            blocking_incident = (
                tgt if l_type == IncidentLinkType.DEPENDS_ON else src
            )

            raise ValidationError(
                'Нельзя установить связь, '
                f'так как инцидент {dependent_incident} уже завершен, но он '
                f'зависит от незавершенного {blocking_incident}.'
            )

    @staticmethod
    def get_inverse_type(link_type: str) -> str:
        """Возвращает обратный тип связи"""
        mapping = {
            # Односторонняя связь (зеркало такое же):
            IncidentLinkType.RELATED: IncidentLinkType.RELATED,
            IncidentLinkType.DUPLICATE: IncidentLinkType.DUPLICATE,
            # Двусторонняя связь (зеркало инвертируется):
            IncidentLinkType.SUBTASK: IncidentLinkType.PARENT,
            IncidentLinkType.PARENT: IncidentLinkType.SUBTASK,
            IncidentLinkType.DEPENDS_ON: IncidentLinkType.BLOCKS,
            IncidentLinkType.BLOCKS: IncidentLinkType.DEPENDS_ON,
        }
        return mapping.get(link_type, IncidentLinkType.RELATED)

    def save(self, *args, changed_by: Optional[User] = None, **kwargs):
        """
        1. Если меняются source/target: удаляем старую пару, создаем новую.
        2. Если меняется только link_type: обновляем основную и зеркальную
        связи.
        """
        logs_to_create = []

        is_new = self.pk is None
        type_changed = False
        old_instance = None

        with transaction.atomic():
            if not is_new:
                try:
                    old_instance = IncidentLink.objects.select_related(
                        'source_incident', 'target_incident'
                    ).get(pk=self.pk)

                    old_source_id = old_instance.source_incident_id
                    old_target_id = old_instance.target_incident_id
                    old_link_type = old_instance.link_type

                    new_source_id = self.source_incident_id
                    new_target_id = self.target_incident_id
                    new_link_type = self.link_type

                    if (
                        old_source_id != new_source_id
                        or old_target_id != new_target_id
                    ):

                        if changed_by:
                            logs_to_create.append(IncidentChangeLog(
                                incident=old_instance.source_incident,
                                changed_by=changed_by,
                                field_name=(
                                    f'Связь с {old_instance.target_incident}'
                                ),
                                old_value=(
                                    f'{old_instance.get_link_type_display()}'
                                ),
                                new_value=None,
                            ))

                            old_inverse_type = old_instance.get_inverse_type(
                                old_link_type
                            )
                            old_inverse_type_val = (
                                IncidentLinkType(old_inverse_type).label
                            )
                            logs_to_create.append(IncidentChangeLog(
                                incident=old_instance.target_incident,
                                changed_by=changed_by,
                                field_name=(
                                    f'Связь от {old_instance.source_incident}'
                                ),
                                old_value=old_inverse_type_val,
                                new_value=None,
                            ))

                        IncidentLink.objects.filter(
                            source_incident_id=old_target_id,
                            target_incident_id=old_source_id
                        ).delete()

                        IncidentLink.objects.filter(
                            pk=old_instance.pk
                        ).delete()

                        self.pk = None
                        is_new = True

                    elif old_link_type != new_link_type:
                        type_changed = True

                except IncidentLink.DoesNotExist:
                    self.pk = None
                    is_new = True

            self.full_clean()
            super().save(*args, **kwargs)

            if is_new:
                inverse_type = self.get_inverse_type(self.link_type)
                mirror_link, created = IncidentLink.objects.get_or_create(
                    source_incident=self.target_incident,
                    target_incident=self.source_incident,
                    defaults={'link_type': inverse_type}
                )

                if not created:
                    self._update_mirror_if_needed(mirror_link, inverse_type)

                if changed_by:
                    logs_to_create.append(IncidentChangeLog(
                        incident=self.source_incident,
                        changed_by=changed_by,
                        field_name=f'Связь с {self.target_incident}',
                        old_value=None,
                        new_value=(
                            f'{self.get_link_type_display()}'
                        )
                    ))

                    logs_to_create.append(IncidentChangeLog(
                        incident=self.target_incident,
                        changed_by=changed_by,
                        field_name=f'Связь от {self.source_incident}',
                        old_value=None,
                        new_value=(
                            f'{IncidentLinkType(inverse_type).label}'
                        )
                    ))

            elif type_changed:
                inverse_type = self.get_inverse_type(self.link_type)

                try:
                    mirror_link = IncidentLink.objects.get(
                        source_incident_id=self.target_incident_id,
                        target_incident_id=self.source_incident_id
                    )
                    self._update_mirror_if_needed(mirror_link, inverse_type)
                except IncidentLink.DoesNotExist:
                    IncidentLink.objects.create(
                        source_incident_id=self.target_incident_id,
                        target_incident_id=self.source_incident_id,
                        link_type=inverse_type,
                    )

                if old_instance and changed_by:
                    logs_to_create.append(IncidentChangeLog(
                        incident=self.source_incident,
                        changed_by=changed_by,
                        field_name=f'Тип связи с {self.target_incident}',
                        old_value=old_instance.get_link_type_display(),
                        new_value=self.get_link_type_display(),
                    ))

                    old_inv = self.get_inverse_type(old_instance.link_type)
                    new_inv = self.get_inverse_type(self.link_type)

                    logs_to_create.append(IncidentChangeLog(
                        incident=self.target_incident,
                        changed_by=changed_by,
                        field_name=f'Тип cвязи от {self.source_incident}',
                        old_value=IncidentLinkType(old_inv).label,
                        new_value=IncidentLinkType(new_inv).label,
                    ))

            if logs_to_create:
                IncidentChangeLog.objects.bulk_create(logs_to_create)

    def _update_mirror_if_needed(self, mirror_link, expected_type):
        update_fields = []

        if mirror_link.link_type != expected_type:
            mirror_link.link_type = expected_type
            update_fields.append('link_type')

        if update_fields:
            mirror_link.save(update_fields=update_fields)

    def delete(self, *args, **kwargs):
        """
        Переопределяем удаление, чтобы гарантированно удалить
        и зеркальную связь (обратное направление).
        """
        # Находим ID зеркальной связи (где source и target поменяны местами):
        mirror_id = IncidentLink.objects.filter(
            source_incident=self.target_incident,
            target_incident=self.source_incident
        ).values_list('id', flat=True).first()

        # Если зеркало существует, удаляем его напрямую через QuerySet
        # Это обходит метод self.delete(), предотвращая бесконечный цикл:
        if mirror_id:
            IncidentLink.objects.filter(id=mirror_id).delete()

        # Удаляем текущую связь стандартным способом:
        super().delete(*args, **kwargs)


class IncidentFavorite(models.Model):
    """Избранные инциденты пользователей."""
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='favorite_incidents',
        verbose_name='Пользователь',
        db_index=True,
    )
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='favorited_by',
        verbose_name='Инцидент',
        db_index=True,
    )
    priority = models.CharField(
        max_length=MAX_INCIDENT_FAVORITE_PRIORITY,
        choices=FavoritePriority.choices,
        default=FavoritePriority.NORMAL,
        verbose_name='Важность',
        db_index=True,
    )

    class Meta:
        verbose_name = 'Избранный инцидент'
        verbose_name_plural = 'Избранные инциденты'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'incident'],
                name='uniq_user_incident_favorite',
            ),
        ]

    def __str__(self):
        return f'{self.user}: {self.incident}'


class IncidentSourceType(Detail):
    """Источник регистрации инцидента"""

    class Meta:
        verbose_name = 'Источник регистрации'
        verbose_name_plural = 'Источники регистрации'
        ordering = ['name']

    def __str__(self):
        return self.description if self.description else self.name


class RegionRvrEmailAssignment(models.Model):
    """
    Назначение email'ов подрядчика РВР на уровне
    регион / тип / подтип.

    Уровень специфичности определяется заполненностью полей:
      - только region            -> переопределение для региона по всем типам
      - region + type            -> переопределение для типа в регионе
      - region + type + subtype  -> точечное переопределение
    Пустые поля = «наследуем с уровня выше», вплоть до
    Region.rvr_email как дефолта.
    """
    region = models.ForeignKey(
        Region,
        on_delete=models.CASCADE,
        related_name='rvr_email_assignments',
        verbose_name='Регион',
    )
    incident_type = models.ForeignKey(
        IncidentType,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='rvr_email_assignments',
        verbose_name='Тип инцидента',
    )
    incident_subtype = models.ForeignKey(
        IncidentSubType,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='rvr_email_assignments',
        verbose_name='Подтип инцидента',
    )
    emails = models.ManyToManyField(
        ContractorEmail,
        related_name='region_assignments',
        verbose_name='Email подрядчика по РВР',
    )

    class Meta:
        verbose_name = 'назначение email РВР'
        verbose_name_plural = 'Назначения email РВР'
        constraints = [
            # Уровень 1: только регион (type и subtype NULL)
            models.UniqueConstraint(
                fields=['region'],
                condition=Q(
                    incident_type__isnull=True,
                    incident_subtype__isnull=True,
                ),
                name='uniq_rvr_assign_region_only',
            ),
            # Уровень 2: регион + тип (subtype NULL)
            models.UniqueConstraint(
                fields=['region', 'incident_type'],
                condition=Q(incident_subtype__isnull=True),
                name='uniq_rvr_assign_region_type',
            ),
            # Уровень 3: регион + тип + подтип (все заполнены)
            models.UniqueConstraint(
                fields=['region', 'incident_type', 'incident_subtype'],
                name='uniq_rvr_assign_full',
            ),
        ]

    def __str__(self):
        parts = [str(self.region)]
        if self.incident_type:
            parts.append(str(self.incident_type))
        if self.incident_subtype:
            parts.append(str(self.incident_subtype))
        return ' / '.join(parts)

    def clean(self):
        super().clean()
        # Подтип без типа не имеет смысла:
        if self.incident_subtype and not self.incident_type:
            raise ValidationError(
                'Нельзя указать подтип без указания типа инцидента.'
            )
        # Подтип должен принадлежать указанному типу:
        if (
            self.incident_subtype
            and self.incident_type
            and not TypeSubTypeRelation.objects.filter(
                incident_type=self.incident_type,
                incident_subtype=self.incident_subtype,
            ).exists()
        ):
            raise ValidationError(
                f'Подтип «{self.incident_subtype}» не относится к типу '
                f'«{self.incident_type}».'
            )


class IncidentStage(models.Model):
    """Справочник этапов обработки инцидента (АВР, РВР, ДГУ, ЭКС...)."""

    category = models.ForeignKey(
        IncidentCategory,
        on_delete=models.PROTECT,
        related_name='stages',
        verbose_name='Категория инцидента',
        db_index=True,
    )
    name = models.CharField(
        verbose_name='Название этапа',
        max_length=MAX_ST_DESCRIPTION,
    )
    order = models.PositiveIntegerField(
        verbose_name='Порядок',
        default=0,
        db_index=True,
        help_text='Используется для сортировки этапов.',
    )
    is_active = models.BooleanField(
        verbose_name='Активен',
        default=True,
        db_index=True,
        help_text=(
            'Неактивный этап скрыт из выбора, но исторические записи '
            'сохраняются.'
        ),
    )

    class Meta:
        verbose_name = 'этап обработки'
        verbose_name_plural = 'Этапы обработки'
        ordering = ('order', 'name', 'id')
        constraints = [
            models.UniqueConstraint(
                fields=('name', 'category'),
                name='uniq_incident_stage_name_category',
            ),
        ]

    def __str__(self):
        return self.name


class IncidentStageRegionSLA(models.Model):
    """Настройка SLA этапа в разрезе регионов."""

    stage = models.ForeignKey(
        IncidentStage,
        on_delete=models.CASCADE,
        related_name='region_sla',
        verbose_name='Этап',
    )
    region = models.ForeignKey(
        Region,
        on_delete=models.CASCADE,
        related_name='stage_sla',
        verbose_name='Регион',
    )
    sla_deadline_minutes = models.PositiveIntegerField(
        verbose_name='SLA этапа (минут)',
        null=True,
        blank=True,
        help_text=(
            'Опционально. Если пусто — SLA для этапа в этом регионе не задан.'
        ),
    )

    class Meta:
        verbose_name = 'SLA этапа по региону'
        verbose_name_plural = 'SLA этапов по регионам'
        constraints = [
            models.UniqueConstraint(
                fields=('stage', 'region'),
                name='uniq_incident_stage_region_sla',
            ),
        ]

    def __str__(self):
        return (
            f'{self.stage} ({self.region}): {self.sla_deadline_minutes} мин.'
        )


class IncidentStageTime(models.Model):
    """Фактические сроки прохождения конкретного этапа по инциденту."""

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='stage_times',
        verbose_name='Инцидент',
        db_index=True,
    )
    stage = models.ForeignKey(
        IncidentStage,
        on_delete=models.PROTECT,
        related_name='incident_times',
        verbose_name='Этап',
        db_index=True,
    )
    start_date = models.DateTimeField(
        verbose_name='Дата и время передачи на этап',
        null=True,
        blank=True,
        db_index=True,
    )
    end_date = models.DateTimeField(
        verbose_name='Дата и время закрытия этапа',
        null=True,
        blank=True,
        db_index=True,
    )
    insert_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата и время добавления',
    )
    update_date = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата и время редактирования',
    )
    author = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incident_stage_times',
        verbose_name='Автор',
        help_text='Кто зафиксировал этап. Пусто — если создано автоматически.',
    )

    class Meta:
        verbose_name = 'время этапа инцидента'
        verbose_name_plural = 'Времена этапов инцидентов'
        # Один инцидент — одна запись на этап:
        constraints = [
            models.UniqueConstraint(
                fields=('incident', 'stage', 'start_date'),
                name='uniq_incident_stage_start',
            ),
            models.UniqueConstraint(
                fields=('incident', 'stage'),
                condition=Q(start_date__isnull=True),
                name='uniq_incident_stage_open',
            ),
            CheckConstraint(
                check=(
                    Q(end_date__gte=F('start_date'))
                    | Q(end_date__isnull=True)
                    | Q(start_date__isnull=True)
                ),
                name='stage_end_after_start',
            ),
        ]
        ordering = ('stage__order', 'stage__name', 'id')

    def __str__(self):
        return f'{self.incident} — {self.stage}'

    def clean(self):
        if (
            self.start_date
            and self.end_date
            and self.end_date < self.start_date
        ):
            raise ValidationError(
                {
                    'end_date': (
                        f'Дата закрытия этапа "{self.stage}" '
                        'не может быть раньше даты начала.'
                    )
                }
            )
        # Нельзя закрыть этап, не открыв его:
        if self.end_date and not self.start_date:
            raise ValidationError(
                {
                    'end_date': (
                        'Нельзя указать дату закрытия без даты начала.'
                    )
                }
            )
        if self.start_date is None:
            open_phase = IncidentStageTime.objects.filter(
                incident_id=self.incident_id,
                stage_id=self.stage_id,
                start_date__isnull=True,
            ).exclude(pk=self.pk).first()
            if open_phase:
                raise ValidationError(
                    {
                        'stage': (
                            'Уже есть незавершённый этап '
                            f'«{open_phase.stage}».'
                        )
                    }
                )

        super().clean()

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def duration(self) -> Optional[timedelta]:
        """
        Длительность этапа (для незакрытого — от начала до текущего момента).
        """
        if not self.start_date:
            return None
        end_date = self.end_date or timezone.now()
        return end_date - self.start_date

    @property
    def duration_label(self) -> Optional[str]:
        duration = self.duration
        if duration is None:
            return None
        return timedelta_to_human_time(duration)

    @property
    def sla_minutes(self) -> Optional[int]:
        """Возвращает SLA в минутах с учетом региона опоры инцидента."""
        pole = getattr(self.incident, 'pole', None)
        region = getattr(pole, 'region', None)

        if not region:
            return None

        # Если предзагружено через prefetch_related('stage__region_sla'),
        # поиск пройдет в памяти без лишних SQL-запросов:
        for item in self.stage.region_sla.all():
            if item.region_id == region.id:
                return item.sla_deadline_minutes
        return None

    @property
    def sla_deadline(self) -> Optional[datetime]:
        minutes = self.sla_minutes
        if self.start_date and minutes:
            return self.start_date + timedelta(minutes=minutes)
        return None

    @property
    def is_sla_expired(self) -> Optional[bool]:
        deadline = self.sla_deadline
        if deadline is None:
            return None
        check_date = self.end_date or timezone.now()
        return deadline < check_date

    @property
    def ttl_state(self) -> str:
        """Состояние SLA этапа для отображения: ok / expired / none."""
        expired = self.is_sla_expired
        if expired is None:
            return 'none'
        return 'expired' if expired else 'ok'

    @property
    def ttl_title(self) -> str:
        minutes = self.sla_minutes
        if self.ttl_state == 'none' or not minutes:
            return 'SLA: Отсутствует'
        verdict = 'Просрочен' if self.ttl_state == 'expired' else 'В норме'
        sla = timedelta_to_human_time(timedelta(minutes=minutes))
        return f'SLA {sla}: {verdict}'
