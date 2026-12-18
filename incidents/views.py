import re
from functools import partial
from typing import Optional

from dal import autocomplete
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Case,
    CharField,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.forms import modelformset_factory
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.constants import (
    CURRENT_TZ,
    DATETIME_LOCAL_FORMAT,
    RABBITMQ_SAFE_ETA_THRESHOLD
)
from core.exceptions import (
    ApiBadRequest,
    ApiNotFound,
    ApiServerError,
    ApiTooManyRequests
)
from core.loggers import celery_logger, yt_logger
from core.services.formatters import format_timedelta_readable
from core.services.get_max_today_datetime import get_max_today_datetime
from core.services.get_raw_cookie import get_raw_cookie
from core.threads import tasks_in_threads
from core.utils import humanize_datetime
from core.validators import get_aware_datetime
from emails.constants import DISPATCHER_SIGNATURE
from emails.email_parser import email_parser
from emails.models import (
    EmailAttachment,
    EmailFolder,
    EmailMessage,
    EmailReference,
    EmailStatus,
    EmailTo,
    EmailToCC
)
from emails.services.clean_email_subject import clean_email_subject
from emails.services.generate_email_msg_id import generate_message_id
from emails.services.get_previous_email_body import get_previous_email_body
from emails.tasks import send_incident_email_task
from incidents.constants import VOLS_DEFAULT_PARTICIPANTS
from incidents.permissions import can_manage_incident
from incidents.services import (
    get_emails_with_attachments,
    get_incident_stage_summary,
)
from incidents.services.get_incident_auto_close_ttl import (
    get_incident_auto_close_ttl,
)
from incidents.services.get_incident_categories import get_incident_categories
from incidents.services.get_rvr_email import resolve_rvr_emails
from incidents.services.notify_contractor_incident_closed import (
    notify_contractor_incident_closed
)
from incidents.services.status_transition import get_allowed_statuses
from incidents.services.valid_contractor_match import is_valid_contractor_match
from incidents.tasks import wake_up_incident_from_hold
from monitoring_2.services.monitoring_equipment import (
    get_monitiring_2_cache_equipment,
)
from planned_work.models import PlannedWork
from ts.constants import UNDEFINED_CASE
from users.models import Roles, User
from users.utils import role_required
from yandex_tracker.utils import yt_manager

from .annotations import (
    annotate_sla_avr,
    annotate_sla_dgu,
    annotate_sla_eks,
    annotate_sla_rvr
)
from .constants import (
    AVR_CATEGORY,
    DGU_CATEGORY,
    EKS_CATEGORY,
    FAV_EMPTY,
    FINISHED_STATUS_NAMES,
    INCIDENTS_PER_PAGE,
    MAX_INCIDENT_LINKS,
    MAX_INCIDENTS_INFO_CACHE_SEC,
    MAX_STAGE_TIMES_PER_FORM,
    NOTIFIED_CONTRACTOR_STATUS_NAME,
    NOTIFIED_OP_END_STATUS_NAME,
    NOTIFIED_OP_IN_WORK_STATUS_NAME,
    NOTIFY_CONTRACTOR_STATUS_NAME,
    NOTIFY_OP_END_STATUS_NAME,
    NOTIFY_OP_IN_WORK_STATUS_NAME,
    ON_HOLD_STATUS_DESC,
    ON_HOLD_STATUS_NAME,
    PAGE_SIZE_INCIDENTS_CHOICES,
    RVR_CATEGORY,
    STAGE_CATEGORY_BY_PREFIX,
    SUBJECT_WARNING_TEXT,
)
from .forms import (
    STAGE_TIME_FORMSETS,
    ConfirmMoveEmailsForm,
    IncidentForm,
    IncidentLinkInlineForm,
    IncidentOnHoldForm,
    MoveEmailsForm,
    NewEmailForm,
)
from .models import (
    Comment,
    FavoritePriority,
    Incident,
    IncidentChangeLog,
    IncidentFavorite,
    IncidentHistory,
    IncidentLink,
    IncidentLinkType,
    IncidentStage,
    IncidentStageTime,
    IncidentStatus,
    IncidentStatusHistory,
    SLAStatus,
    TimeStatus,
)
from .selectors.incidents import IncidentSelector
from .services.get_avr_contractor_map import get_avr_contractor_map
from .services.get_incident_responsible_users import (
    get_region_responsible_users,
    get_responsible_users,
)
from .services.get_incident_subtype import get_incident_subtype_map
from .services.get_incident_type import get_incident_type_map
from .services.get_macroregions import get_macro_region_map
from .services.get_operator_group_map import get_operator_group_map
from .services.get_region_responsible_manager import (
    get_region_responsible_managers,
)
from .services.get_regions import get_region_map
from .services.get_rvr_priority import get_rvr_priority_map
from .services.incident_signature import get_incident_signature
from .services.incident_similarity import incident_similarity_service
from .services.normalize_incident_subject import normalize_incident_subject
from .utils import IncidentManager
from .validators import (
    validate_actual_email_incident,
    validate_notify_avr,
    validate_notify_feedback_avr,
    validate_notify_incident_closed,
    validate_notify_operator,
    validate_notify_plr,
    validate_notify_rvr,
    validate_notify_vols,
)


@login_required
@role_required()
@ratelimit(key='user_or_ip', rate='200/m', block=True)
def index(request: HttpRequest) -> HttpResponse:
    query = request.GET.get('q', '').strip()
    user: User = request.user

    responsible_users = get_responsible_users()
    responsible_users_ids = [v['id'] for v in responsible_users]
    responsible_users_ids.append(0)  # отсутсвует

    region_responsible_users = get_region_responsible_users()
    region_responsible_users_ids = [v['id'] for v in region_responsible_users]
    region_responsible_users_ids.append(0)  # отсутсвует

    region_responsible_managers = get_region_responsible_managers()
    region_responsible_managers = {
        'Отсутствует': [], **region_responsible_managers  # отсутсвует в начале
    }
    region_responsible_managers_keys = list(
        region_responsible_managers.keys()
    )

    incident_types = get_incident_type_map()
    incident_subtypes = get_incident_subtype_map()
    rvr_priority = get_rvr_priority_map()

    macroregions = get_macro_region_map()
    macroregions = {0: 'Отсутствует', **macroregions}  # отсутсвует в начале
    macroregion_ids = list(macroregions.keys())

    regions = get_region_map()
    regions = {0: 'Отсутствует', **regions}  # отсутсвует в начале
    region_ids = list(regions.keys())

    avr_contractors = get_avr_contractor_map()
    avr_contractors = {0: 'Отсутствует', **avr_contractors}
    avr_contractors_ids = list(avr_contractors.keys())

    operator_groups = get_operator_group_map()
    operator_groups[UNDEFINED_CASE] = []  # отсутсвует

    statuses = cache.get_or_set(
        'incident_filter_statuses',
        lambda: list(
            IncidentStatus.objects.only('id', 'name').order_by('name', 'id')
        ),
        MAX_INCIDENTS_INFO_CACHE_SEC,
    )

    categories = get_incident_categories()

    categories_ids = [v['id'] for v in categories]

    incident_types_ids = list(incident_types.keys())
    incident_types_ids.append(0)  # отсутсвует

    incident_subtypes_ids = list(incident_subtypes.keys())
    incident_subtypes_ids.append(0)  # отсутсвует

    rvr_priority_ids = list(rvr_priority.keys())
    rvr_priority_ids.append(0)  # отсутсвует

    statuses_ids = []
    finished_status_ids = []
    not_finished_status_ids = []

    for st in statuses:
        statuses_ids.append(st.id)
        if st.name in FINISHED_STATUS_NAMES:
            finished_status_ids.append(st.id)
        else:
            not_finished_status_ids.append(st.id)

    code_pattern = r"^(NT|AVRSERVICE)-\d+$"
    search_only_by_code = (
        True if re.match(code_pattern, query, re.IGNORECASE) else False
    )

    pole = (
        request.GET.get('pole', '').strip()
        or (get_raw_cookie(request, 'pole') or '').strip()
    ) if not search_only_by_code else None

    base_station = (
        request.GET.get('base_station', '').strip()
        or (get_raw_cookie(request, 'base_station') or '').strip()
    ) if not search_only_by_code else None

    status_filter = (
        request.GET.get('status', '').strip()
        or (get_raw_cookie(request, 'status') or '').strip()
    ).split(',') if not search_only_by_code else []

    status_filter: list[int] = (
        [
            int(v) for v in status_filter
            if v.isnumeric() and int(v) in statuses_ids
        ]
        or statuses_ids[:]
    )

    region_responsible_manager = (
        request.GET.get('region_responsible_manager', '').strip()
        or (
            get_raw_cookie(request, 'region_responsible_manager') or ''
        ).strip()
    ).split(',') if not search_only_by_code else []

    region_responsible_manager = [
        v for v in region_responsible_manager
        if v in region_responsible_managers_keys
    ] or region_responsible_managers_keys

    operator_group = (
        request.GET.get('operator_group', '').strip()
        or (get_raw_cookie(request, 'operator_group') or '').strip()
    ).split(',') if not search_only_by_code else []

    operator_group: list[str] = [
        v for v in operator_group if v in operator_groups
    ] or list(operator_groups.keys())

    incident_type_filter = (
        request.GET.get('incident_type', '').strip()
        or (get_raw_cookie(request, 'incident_type') or '').strip()
    ).split(',') if not search_only_by_code else []

    incident_type_filter: list[int] = (
        [
            int(v) for v in incident_type_filter
            if v.isnumeric() and int(v) in incident_types_ids
        ]
        or incident_types_ids[:]
    )

    incident_subtype_filter = (
        request.GET.get('incident_subtype', '').strip()
        or (get_raw_cookie(request, 'incident_subtype') or '').strip()
    ).split(',') if not search_only_by_code else []

    incident_subtype_filter: list[int] = (
        [
            int(v) for v in incident_subtype_filter
            if v.isnumeric() and int(v) in incident_subtypes_ids
        ]
        or incident_subtypes_ids[:]
    )

    rvr_priority_filter = (
        request.GET.get('rvr_priority', '').strip()
        or (get_raw_cookie(request, 'rvr_priority') or '').strip()
    ).split(',') if not search_only_by_code else []

    rvr_priority_filter: list[int] = (
        [
            int(v) for v in rvr_priority_filter
            if v.isnumeric() and int(v) in rvr_priority_ids
        ]
        or rvr_priority_ids[:]
    )

    macroregion = (
        request.GET.get('macroregion', '').strip()
        or (get_raw_cookie(request, 'macroregion') or '').strip()
    ).split(',') if not search_only_by_code else []

    macroregion: list[int] = (
        [
            int(v) for v in macroregion
            if v.isnumeric() and int(v) in macroregion_ids
        ]
        or macroregion_ids[:]
    )

    region = (
        request.GET.get('region', '').strip()
        or (get_raw_cookie(request, 'region') or '').strip()
    ).split(',') if not search_only_by_code else []

    region: list[int] = (
        [
            int(v) for v in region
            if v.isnumeric() and int(v) in region_ids
        ]
        or region_ids[:]
    )

    avr_contractor = (
        request.GET.get('avr_contractor', '').strip()
        or (get_raw_cookie(request, 'avr_contractor') or '').strip()
    ).split(',') if not search_only_by_code else []

    avr_contractor: list[int] = (
        [
            int(v) for v in avr_contractor
            if v.isnumeric() and int(v) in avr_contractors_ids
        ]
        or avr_contractors_ids[:]
    )

    category_id_filter = (
        request.GET.get('category', '')
        or (get_raw_cookie(request, 'category') or '').strip()
    ).split(',') if not search_only_by_code else []

    category_id_filter: list[int] = (
        [
            int(v) for v in category_id_filter
            if v.isnumeric() and int(v) in categories_ids
        ]
        or categories_ids[:]
    )

    responsible_user_id = (
        request.GET.get('responsible_user', '')
        or (get_raw_cookie(request, 'responsible_user') or '').strip()
    ).split(',') if not search_only_by_code else []

    responsible_user_id = [
        int(u) for u in responsible_user_id
        if u.isnumeric() and int(u) in responsible_users_ids
    ] or responsible_users_ids

    region_responsible_user_id = (
        request.GET.get('region_responsible_user', '')
        or (get_raw_cookie(request, 'region_responsible_user') or '').strip()
    ).split(',') if not search_only_by_code else []

    region_responsible_user_id = [
        int(u) for u in region_responsible_user_id
        if u.isnumeric() and int(u) in region_responsible_users_ids
    ] or region_responsible_users_ids

    is_incident_finish: list[str] = (
        request.GET.get('finish', '').strip()
        or (get_raw_cookie(request, 'finish') or '').strip()
    ).split(',') if not search_only_by_code else []

    is_incident_finish = (
        [v for v in is_incident_finish if v in ['true', 'false']]
        or ['true', 'false']
    )

    was_read = (
        request.GET.get('was_read', '').strip()
        or (get_raw_cookie(request, 'was_read') or '').strip()
    ).split(',') if not search_only_by_code else []

    was_read = (
        [v for v in was_read if v in ['true', 'false']]
        or ['true', 'false']
    )

    sla_statuses = [st for st in SLAStatus]
    time_statuses = [st for st in TimeStatus]

    sla_avr_status = (
        request.GET.get('sla_avr', '').strip()
        or (get_raw_cookie(request, 'sla_avr') or '').strip()
    ).split(',') if not search_only_by_code else []

    sla_avr_status = (
        [v for v in sla_avr_status if v in sla_statuses] or sla_statuses[:]
    )

    sla_rvr_status = (
        request.GET.get('sla_rvr', '').strip()
        or (get_raw_cookie(request, 'sla_rvr') or '').strip()
    ).split(',') if not search_only_by_code else []

    sla_rvr_status = (
        [v for v in sla_rvr_status if v in sla_statuses] or sla_statuses[:]
    )

    sla_dgu_status = (
        request.GET.get('sla_dgu', '').strip()
        or (get_raw_cookie(request, 'sla_dgu') or '').strip()
    ).split(',') if not search_only_by_code else []

    sla_dgu_status = (
        [v for v in sla_dgu_status if v in time_statuses] or time_statuses[:]
    )

    sla_eks_status = (
        request.GET.get('sla_eks', '').strip()
        or (get_raw_cookie(request, 'sla_eks') or '').strip()
    ).split(',') if not search_only_by_code else []

    sla_eks_status = (
        [v for v in sla_eks_status if v in time_statuses] or time_statuses[:]
    )

    fav_statuses = [FAV_EMPTY] + [st for st in FavoritePriority]

    fav_status = (
        request.GET.get('fav_status', '').strip()
        or (get_raw_cookie(request, 'fav_status') or '').strip()
    ).split(',') if not search_only_by_code else []

    fav_status = (
        [v for v in fav_status if v in fav_statuses] or fav_statuses[:]
    )

    date_from = (
        request.GET.get('incident_date_from', '').strip()
        or (get_raw_cookie(request, 'incident_date_from') or '').strip()
        or None
    ) if not search_only_by_code else None
    date_from = get_aware_datetime(date_from, True)

    date_to = (
        request.GET.get('incident_date_to', '').strip()
        or (get_raw_cookie(request, 'incident_date_to') or '').strip()
        or None
    ) if not search_only_by_code else None
    date_to = get_aware_datetime(date_to, False)

    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    sort = (
        request.GET.get('sort_incidents')
        or (get_raw_cookie(request, 'sort_incidents') or '').strip()
        or 'desc'
    )

    per_page = int(
        request.GET.get('per_page')
        or (get_raw_cookie(request, 'per_page_root') or '').strip()
        or INCIDENTS_PER_PAGE
    )

    if per_page not in PAGE_SIZE_INCIDENTS_CHOICES:
        params = request.GET.copy()
        params['per_page'] = INCIDENTS_PER_PAGE
        return redirect(f'{request.path}?{params.urlencode()}')

    latest_status_subquery = IncidentStatusHistory.objects.filter(
        incident=OuterRef('pk')
    ).order_by('-insert_date', '-id')

    base_qs = (
        Incident.objects
        .select_related(
            'incident_type',
            'incident_subtype',
            'rvr_priority',
            'responsible_user',
            'region_responsible_user',
            'pole',
            'pole__region',
            'base_station',
        )
        .prefetch_related(
            'categories',
            'related_incidents',
            'comments',
            Prefetch(
                'favorited_by',
                queryset=IncidentFavorite.objects.filter(user=user),
                to_attr='my_favorites',
            ),
        )
        .annotate(
            latest_status_id=Subquery(
                latest_status_subquery.values('status__id')[:1]
            ),
        )
    )

    if user.role == Roles.AVR_CONTRACTOR:
        base_qs = base_qs.filter(
            pole__avr_contractor=user.avr_contractor
        )

    base_qs = annotate_sla_avr(base_qs)
    base_qs = annotate_sla_rvr(base_qs)
    base_qs = annotate_sla_dgu(base_qs)
    base_qs = annotate_sla_eks(base_qs)

    if sla_avr_status and len(sla_avr_status) != len(sla_statuses):
        q_filter = Q()

        for status_val in sla_avr_status:
            if status_val == SLAStatus.EXPIRED_OPEN.value:
                q_filter |= Q(sla_avr_expired_open=True)
            elif status_val == SLAStatus.EXPIRED_CLOSED.value:
                q_filter |= Q(sla_avr_expired_closed=True)
            elif status_val == SLAStatus.WAITING.value:
                q_filter |= Q(sla_avr_waiting=True)
            elif status_val == SLAStatus.IN_PROGRESS.value:
                q_filter |= Q(sla_avr_in_progress=True)
            elif status_val == SLAStatus.CLOSED_ON_TIME.value:
                q_filter |= Q(sla_avr_closed_on_time=True)
            else:
                q_filter |= Q(
                    sla_avr_expired=False,
                    sla_avr_waiting=False,
                    sla_avr_in_progress=False,
                    sla_avr_closed_on_time=False,
                    sla_avr_expired_open=False,
                    sla_avr_expired_closed=False,
                )

        base_qs = base_qs.filter(q_filter)

    if sla_rvr_status and len(sla_rvr_status) != len(sla_statuses):
        q_filter = Q()

        for status_val in sla_rvr_status:
            if status_val == SLAStatus.EXPIRED_OPEN.value:
                q_filter |= Q(sla_rvr_expired_open=True)
            elif status_val == SLAStatus.EXPIRED_CLOSED.value:
                q_filter |= Q(sla_rvr_expired_closed=True)
            elif status_val == SLAStatus.WAITING.value:
                q_filter |= Q(sla_rvr_waiting=True)
            elif status_val == SLAStatus.IN_PROGRESS.value:
                q_filter |= Q(sla_rvr_in_progress=True)
            elif status_val == SLAStatus.CLOSED_ON_TIME.value:
                q_filter |= Q(sla_rvr_closed_on_time=True)
            else:
                q_filter |= Q(
                    sla_rvr_expired=False,
                    sla_rvr_waiting=False,
                    sla_rvr_in_progress=False,
                    sla_rvr_closed_on_time=False,
                    sla_rvr_expired_open=False,
                    sla_rvr_expired_closed=False,
                )

        base_qs = base_qs.filter(q_filter)

    if sla_dgu_status and len(sla_dgu_status) != len(time_statuses):
        q_filter = Q()

        for status_val in sla_dgu_status:
            if status_val == TimeStatus.EXPIRED_OPEN.value:
                q_filter |= Q(sla_dgu_expired_open=True)
            elif status_val == TimeStatus.EXPIRED_CLOSED.value:
                q_filter |= Q(sla_dgu_expired_closed=True)
            elif status_val == TimeStatus.WAITING.value:
                q_filter |= Q(sla_dgu_waiting=True)
            elif status_val == TimeStatus.IN_PROGRESS.value:
                q_filter |= Q(sla_dgu_in_progress=True)
            elif status_val == TimeStatus.CLOSED_ON_TIME.value:
                q_filter |= Q(sla_dgu_closed_on_time=True)
            else:
                q_filter |= Q(
                    sla_dgu_expired=False,
                    sla_dgu_waiting=False,
                    sla_dgu_in_progress=False,
                    sla_dgu_closed_on_time=False,
                    sla_dgu_expired_open=False,
                    sla_dgu_expired_closed=False,
                )

        base_qs = base_qs.filter(q_filter)

    if sla_eks_status and len(sla_eks_status) != len(time_statuses):
        q_filter = Q()

        for status_val in sla_eks_status:
            if status_val == TimeStatus.EXPIRED_OPEN.value:
                q_filter |= Q(sla_eks_expired_open=True)
            elif status_val == TimeStatus.EXPIRED_CLOSED.value:
                q_filter |= Q(sla_eks_expired_closed=True)
            elif status_val == TimeStatus.WAITING.value:
                q_filter |= Q(sla_eks_waiting=True)
            elif status_val == TimeStatus.IN_PROGRESS.value:
                q_filter |= Q(sla_eks_in_progress=True)
            elif status_val == TimeStatus.CLOSED_ON_TIME.value:
                q_filter |= Q(sla_eks_closed_on_time=True)
            else:
                q_filter |= Q(
                    sla_eks_expired=False,
                    sla_eks_waiting=False,
                    sla_eks_in_progress=False,
                    sla_eks_closed_on_time=False,
                    sla_eks_expired_open=False,
                    sla_eks_expired_closed=False,
                )

        base_qs = base_qs.filter(q_filter)

    if fav_status and len(fav_status) != len(fav_statuses):
        q_fav = Q()
        for status_val in fav_status:
            if status_val == FAV_EMPTY:
                q_fav |= ~Q(favorited_by__user=user)
            else:
                q_fav |= Q(
                    favorited_by__user=user,
                    favorited_by__priority=status_val,
                )

        base_qs = base_qs.filter(q_fav)

    if len(is_incident_finish) == 1:
        is_incident_finish_filter = is_incident_finish[0] == 'true'
        base_qs = base_qs.filter(is_incident_finish=is_incident_finish_filter)

    if len(was_read) == 1:
        is_was_read = was_read[0] == 'true'
        base_qs = base_qs.filter(was_read=is_was_read)

    if query:
        if search_only_by_code:
            try:
                target_id = Incident.objects.values_list('id', flat=True).get(
                    code=query
                )
            except Incident.DoesNotExist:
                base_qs = base_qs.none()
            else:
                related_ids_qs = Incident.objects.filter(
                    related_incidents__id=target_id
                ).values_list('id', flat=True)

                all_ids = set(related_ids_qs)
                all_ids.add(target_id)

                base_qs = base_qs.filter(id__in=all_ids)
        else:
            base_qs = base_qs.filter(
                Q(email_messages__email_subject__icontains=query)
                | Q(pole__pole__startswith=query)
                | Q(comments__content__icontains=query)
            ).distinct()

    if pole:
        base_qs = base_qs.filter(pole__pole__startswith=pole)

    if base_station:
        base_qs = base_qs.filter(
            base_station__bs_name__startswith=base_station
        )

    if date_from:
        base_qs = base_qs.filter(incident_date__gte=date_from)

    if date_to:
        base_qs = base_qs.filter(incident_date__lte=date_to)

    if status_filter and len(status_filter) != len(statuses_ids):
        if set(status_filter).issubset(finished_status_ids):
            base_qs = base_qs.filter(
                latest_status_id__in=status_filter,
                is_incident_finish=True
            )
        elif set(status_filter).issubset(not_finished_status_ids):
            base_qs = base_qs.filter(
                latest_status_id__in=status_filter,
                is_incident_finish=False
            )
        else:
            base_qs = base_qs.filter(
                latest_status_id__in=status_filter,
            )

    if category_id_filter and len(category_id_filter) != len(categories_ids):
        base_qs = base_qs.filter(categories__id__in=category_id_filter)

    if (
        responsible_user_id
        and len(responsible_user_id) != len(responsible_users_ids)
    ):
        not_responsioble_user = 0 in responsible_user_id

        if not_responsioble_user:
            base_qs = base_qs.filter(
                Q(responsible_user__isnull=True)
                | Q(responsible_user__id__in=responsible_user_id)
            )
        else:
            base_qs = base_qs.filter(
                responsible_user__id__in=responsible_user_id
            )

    if (
        region_responsible_user_id
        and len(region_responsible_user_id) != len(
            region_responsible_users_ids
        )
    ):
        not_region_responsioble_user = 0 in region_responsible_user_id

        if not_region_responsioble_user:
            base_qs = base_qs.filter(
                Q(region_responsible_user__isnull=True)
                | Q(region_responsible_user__id__in=region_responsible_user_id)
            )
        else:
            base_qs = base_qs.filter(
                region_responsible_user__id__in=region_responsible_user_id
            )

    if (
        region_responsible_manager
        and len(region_responsible_manager) != len(
            region_responsible_managers_keys
        )
    ):
        if 'Отсутствует' in region_responsible_manager:
            regions_ids = []
            for mg in region_responsible_manager:
                if region_responsible_managers[mg]:
                    regions_ids.extend(region_responsible_managers[mg])
            base_qs = base_qs.filter(
                Q(pole__region_id__isnull=True)
                | Q(pole__region_id__in=regions_ids)
            )
        else:
            regions_ids = []
            for mg in region_responsible_manager:
                if region_responsible_managers[mg]:
                    regions_ids.extend(region_responsible_managers[mg])
            base_qs = base_qs.filter(pole__region_id__in=regions_ids)

    if operator_group and len(operator_group) != len(operator_groups):
        if UNDEFINED_CASE in operator_group:
            base_qs = base_qs.filter(
                Q(base_station__isnull=True)
                | Q(base_station__operator__isnull=True)
                | Q(base_station__operator__operator_group__isnull=True)
                | Q(base_station__operator__operator_group__in=operator_group)
            )
        else:
            base_qs = base_qs.filter(
                base_station__operator__operator_group__in=operator_group
            )

    if macroregion and len(macroregion) != len(macroregion_ids):
        if 0 in macroregion:
            base_qs = base_qs.filter(
                Q(pole__isnull=True)
                | Q(pole__region__isnull=True)
                | Q(pole__region__macroregion_id__isnull=True)
                | Q(pole__region__macroregion_id__in=macroregion)
            )
        else:
            base_qs = base_qs.filter(
                pole__region__macroregion_id__in=macroregion
            )

    if region and len(region) != len(region_ids):
        if 0 in region:
            base_qs = base_qs.filter(
                Q(pole__isnull=True)
                | Q(pole__region_id__isnull=True)
                | Q(pole__region_id__in=region)
            )
        else:
            base_qs = base_qs.filter(
                pole__region__id__in=region
            )

    if (
        incident_type_filter
        and len(incident_type_filter) != len(incident_types_ids)
    ):
        has_not_incident_type = 0 in incident_type_filter
        if has_not_incident_type:
            base_qs = base_qs.filter(
                Q(incident_type_id__isnull=True)
                | Q(incident_type_id__in=incident_type_filter)
            )
        else:
            base_qs = base_qs.filter(
                incident_type_id__in=incident_type_filter
            )

    if (
        incident_subtype_filter
        and len(incident_subtype_filter) != len(incident_subtypes_ids)
    ):
        has_not_incident_subtype = 0 in incident_subtype_filter
        if has_not_incident_subtype:
            base_qs = base_qs.filter(
                Q(incident_subtype_id__isnull=True)
                | Q(incident_subtype_id__in=incident_subtype_filter)
            )
        else:
            base_qs = base_qs.filter(
                incident_subtype_id__in=incident_subtype_filter
            )

    if (
        rvr_priority_filter
        and len(rvr_priority_filter) != len(rvr_priority_ids)
    ):
        has_not_rvr_priority = 0 in rvr_priority_filter
        if has_not_rvr_priority:
            base_qs = base_qs.filter(
                Q(rvr_priority_id__isnull=True)
                | Q(rvr_priority_id__in=rvr_priority_filter)
            )
        else:
            base_qs = base_qs.filter(
                rvr_priority_id__in=rvr_priority_filter
            )

    if avr_contractor and len(avr_contractor) != len(avr_contractors_ids):
        if 0 in avr_contractor:
            base_qs = base_qs.filter(
                Q(pole__isnull=True)
                | Q(pole__avr_contractor_id__isnull=True)
                | Q(pole__avr_contractor__contractor_name=UNDEFINED_CASE)
                | Q(pole__avr_contractor__in=avr_contractor)
            )
        else:
            base_qs = base_qs.filter(
                pole__avr_contractor_id__in=avr_contractor
            )

    if sort == 'asc':
        base_qs = base_qs.order_by('incident_date', 'update_date', 'id')
    else:
        base_qs = base_qs.order_by('-incident_date', '-update_date', 'id')

    paginator = Paginator(base_qs.values_list('id', flat=True), per_page)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    page_ids = list(page_obj.object_list)

    first_email_subquery = (
        EmailMessage.objects
        .filter(email_incident=OuterRef('pk'))
        .order_by(
            '-is_first_email',
            'email_date',
        )
    )

    last_comment_qs = Comment.objects.filter(
        incident=OuterRef('pk')
    ).order_by('-created_at', '-id')

    incidents_qs = Incident.objects.filter(id__in=page_ids).select_related(
        'incident_type',
        'incident_subtype',
        'rvr_priority',
        'responsible_user',
        'pole',
        'pole__region',
        'pole__region__macroregion',
        'base_station',
        'source_type',
    ).prefetch_related(
        'categories',
        Prefetch(
            'favorited_by',
            queryset=IncidentFavorite.objects.filter(user=user),
            to_attr='my_favorites',
        ),
    ).annotate(
        latest_status_name=Subquery(
            latest_status_subquery.values('status__name')[:1]
        ),
        latest_status_date=Subquery(
            latest_status_subquery.values('insert_date')[:1]
        ),
        latest_status_class=Subquery(
            latest_status_subquery.values('status__status_type__css_class')[:1]
        ),
        first_email_subject=Subquery(
            first_email_subquery.values('email_subject')[:1]
        ),
        first_email_from=Subquery(
            first_email_subquery.values('email_from')[:1]
        ),
        sla_avr_status_val=Value('', output_field=CharField()),
        sla_rvr_status_val=Value('', output_field=CharField()),
        sla_dgu_status_val=Value('', output_field=CharField()),
        sla_eks_status_val=Value('', output_field=CharField()),
        last_comment_text=Subquery(
            last_comment_qs.values('content')[:1]
        ),
        last_comment_author_first_name=Subquery(
            last_comment_qs.values('author__first_name')[:1]
        ),
        last_comment_author_last_name=Subquery(
            last_comment_qs.values('author__last_name')[:1]
        ),
        last_comment_author_email=Subquery(
            last_comment_qs.values('author__email')[:1]
        ),
    )

    id_index = {id_: i for i, id_ in enumerate(page_ids)}
    incidents = sorted(incidents_qs, key=lambda n: id_index[n.id])

    for incident in incidents:
        incident.sla_avr_status_val = incident.sla_avr_status
        incident.sla_rvr_status_val = incident.sla_rvr_status
        incident.sla_dgu_status_val = incident.sla_dgu_status
        incident.sla_eks_status_val = incident.sla_eks_status

        incident.updated_human = humanize_datetime(incident.update_date)

        incident.is_favorite = bool(incident.my_favorites)
        incident.favorite_priority = (
            incident.my_favorites[0].priority
            if incident.my_favorites
            else ''
        )

    query_params = request.GET.copy()
    query_params.pop('page', None)
    page_url_base = f'?{query_params.urlencode()}&' if query_params else '?'

    allowed_roles = [Roles.DISPATCH]
    can_manage = (
        user.role in allowed_roles
        or user.is_superuser
        or user.is_staff
    )

    context = {
        'page_obj': page_obj,
        'incidents': incidents,
        'search_query': query,
        'page_url_base': page_url_base,
        'statuses': statuses,
        'categories': categories,
        'responsible_users': responsible_users,
        'region_responsible_users': region_responsible_users,
        'avr_contractors': avr_contractors,
        'operator_groups': operator_groups,
        'sla_statuses': SLAStatus,
        'time_statuses': TimeStatus,
        'fav_statuses': FavoritePriority,
        'region_responsible_managers': region_responsible_managers,
        'incident_types': incident_types,
        'incident_subtypes': incident_subtypes,
        'rvr_priority': rvr_priority,
        'macroregions': macroregions,
        'regions': regions,
        'selected': {
            'is_incident_finish': is_incident_finish,
            'was_read': was_read,
            'status_filter': status_filter,
            'category': category_id_filter,
            'responsible_user': responsible_user_id,
            'region_responsible_user': region_responsible_user_id,
            'region_responsible_manager': region_responsible_manager,
            'macroregion': macroregion,
            'region': region,
            'avr_contractor': avr_contractor,
            'incident_type': incident_type_filter,
            'incident_subtype': incident_subtype_filter,
            'rvr_priority': rvr_priority_filter,
            'operator_group': operator_group,
            'pole': pole,
            'base_station': base_station,
            'per_page': per_page,
            'sort': sort,
            'sla_avr_status': sla_avr_status,
            'sla_rvr_status': sla_rvr_status,
            'sla_dgu_status': sla_dgu_status,
            'sla_eks_status': sla_eks_status,
            'fav_status': fav_status,
            'date_from': (
                date_from.strftime(DATETIME_LOCAL_FORMAT) if date_from else ''
            ),
            'date_to': (
                date_to.strftime(DATETIME_LOCAL_FORMAT) if date_to else ''
            ),
        },
        'page_size_choices': PAGE_SIZE_INCIDENTS_CHOICES,
        'can_manage': can_manage,
        'max_datetime': get_max_today_datetime(),
    }

    return render(request, 'incidents/index.html', context)


@login_required
@role_required()
@ratelimit(key='user_or_ip', rate='200/m', block=True)
def incident_detail(request: HttpRequest, incident_id: int) -> HttpResponse:
    template_name = 'incidents/incident_detail.html'

    user: User = request.user

    incident = IncidentManager().prepare_incident_info(incident_id, user)

    if not incident:
        raise Http404(f'Инцидент с ID: {incident_id} не найден')

    if (
        user.role == Roles.AVR_CONTRACTOR
        and not is_valid_contractor_match(user, incident)
    ):
        messages.error(
            request,
            (
                f'Инцидент {incident} не доступен вашей подрядной организации'
            )
        )
        return redirect(reverse(settings.LOGIN_URL))

    last_status = (
        incident.prefetched_status_history[0]
        if incident.prefetched_status_history else None
    )
    last_status = last_status.status if last_status else None

    allowed_statuses = get_allowed_statuses(last_status)

    monitiring_equipment = (
        get_monitiring_2_cache_equipment(incident.pole.pole)
        if incident.pole else None
    ) or []

    user: User = request.user
    allowed_roles = [Roles.DISPATCH]
    can_manage = can_manage_incident(user, incident)

    incident_form = IncidentForm(
        instance=incident,
        can_edit=can_manage,
        can_edit_region_responsible=user.is_incident_responsible,
        author=user,
        request=request,
        allowed_statuses=allowed_statuses,
    )

    if request.method == 'POST':
        if not can_manage and not user.is_incident_responsible:
            roles = [f'"{role.label}"' for role in allowed_roles]
            messages.error(
                request, f'Данная операция доступна только: {', '.join(roles)}'
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
        elif incident.is_yt_tracker_controlled:
            messages.error(
                request,
                (
                    'Управление этим инцидентом происходит из интерфейса '
                    'YandexTracker'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )

    if request.method == 'POST' and 'incident_submit' in request.POST:
        had_auto_close_before = incident.auto_close_date is not None

        incident_form = IncidentForm(
            data=request.POST,
            instance=incident,
            can_edit=can_manage,
            can_edit_region_responsible=user.is_incident_responsible,
            author=user,
            request=request,
            allowed_statuses=allowed_statuses,
        )
        if incident_form.is_valid():
            incident_form.save()
            messages.success(request, 'Данные обновлены')

            has_auto_close_now = incident.auto_close_date is not None

            if has_auto_close_now and not had_auto_close_before:
                close_time = timezone.localtime(incident.auto_close_date)
                formatted_time = close_time.strftime('%d.%m.%Y в %H:%M')
                messages.info(
                    request,
                    'Установлено автоматическое закрытие инцидента: '
                    f'{formatted_time}.'
                )

            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
        else:
            messages.warning(
                request, 'Пожалуйста, исправьте ошибки в формах'
            )

    sort_order = (
        request.GET.get('email_sort')
        or request.COOKIES.get('email_sort')
        or 'asc'
    )
    emails_view_type = (
        request.GET.get('emails_view_type')
        or request.COOKIES.get('emails_view_type')
        or 'basic'
    )

    if (
        sort_order not in ('asc', 'desc')
        or emails_view_type not in ('basic', 'simple')
    ):
        params = request.GET.copy()
        params['email_sort'] = 'asc'
        params['emails_view_type'] = 'basic'
        return redirect(f'{request.path}?{params.urlencode()}')

    sort_reverse = sort_order == 'asc'
    is_basic_emails_view_type = emails_view_type == 'basic'

    # Письма отсортированы в запросе к Incident
    emails: QuerySet[EmailMessage] = incident.all_incident_emails

    if emails:
        first_email = emails[-1]
        incident.first_email_subject = first_email.email_subject
        incident.first_email_from = first_email.email_from
    else:
        incident.first_email_subject = None
        incident.first_email_from = None

    if is_basic_emails_view_type:
        email_three = IncidentManager().build_email_tree(emails, sort_reverse)

        move_email_form = MoveEmailsForm(
            email_tree=email_three, current_incident=incident
        )
    else:
        email_three = IncidentManager().build_simple_email_three(
            emails, sort_reverse
        )
        move_email_form = None

    confirm_stage = False

    if request.method == 'POST' and 'move_emails_submit' in request.POST:
        if email_three is None:
            email_three = (
                IncidentManager().build_email_tree(emails, sort_reverse)
            )

        move_email_form = MoveEmailsForm(
            data=request.POST,
            email_tree=email_three,
            current_incident=incident
        )

        if move_email_form.is_valid():
            target_incident: Incident = (
                move_email_form.cleaned_data['target_incident_code']
            )

            target_incident = IncidentManager().prepare_incident_info(
                target_incident.id, user
            )

            email_ids_groups = move_email_form.cleaned_data['email_ids']

            # Получаем объекты писем для нового дерева:
            email_ids_flat = [i for group in email_ids_groups for i in group]
            new_emails = EmailMessage.objects.filter(
                Q(email_incident=target_incident) | Q(id__in=email_ids_flat)
            ).select_related('folder').prefetch_related(
                Prefetch(
                    'email_references',
                    queryset=(
                        EmailReference.objects
                        .select_related('email_msg')
                        .order_by('id')
                    ),
                    to_attr='prefetched_references'
                ),
                'email_attachments',
                'email_intext_attachments',
                'email_msg_to',
                'email_msg_cc',
            ).order_by('-email_date', 'is_first_email')

            new_email_tree = IncidentManager().build_email_tree(
                new_emails, sort_reverse
            )

            # Письма отсортированы в запросе к Incident
            target_emails: QuerySet[EmailMessage] = (
                target_incident.all_incident_emails
            )

            if target_emails:
                first_email = target_emails[-1]
                incident.first_email_subject = first_email.email_subject
                incident.first_email_from = first_email.email_from
            else:
                incident.first_email_subject = None
                incident.first_email_from = None

            confirm_form = ConfirmMoveEmailsForm(
                data={
                    'source_incident_id': incident.pk,
                    'target_incident_code': target_incident.code,
                    'email_ids': email_ids_groups,
                }
            )

            planned_works = (
                PlannedWork.objects
                .filter(
                    pole=target_incident.pole, start_date__lte=timezone.now()
                )
            )
            planned_works_total = len(planned_works)

            incident_similarity = incident_similarity_service.find_similar(
                target_incident
            )

            latest_phase_by_prefix = {}
            for prefix, category_name in STAGE_CATEGORY_BY_PREFIX.items():
                latest_phase_by_prefix[prefix] = (
                    IncidentStageTime.objects
                    .filter(
                        incident=target_incident,
                        stage__category__name=category_name,
                        start_date__isnull=False,
                    )
                    .select_related('stage', 'stage__category', 'author')
                    .order_by('-start_date', '-id')
                    .first()
                )

            latest_phase_by_prefix, stage_panel_links = (
                get_incident_stage_summary(target_incident)
            )

            emails_with_attachments, total_attachments_count = (
                get_emails_with_attachments(new_email_tree)
            )

            context = {
                'incident': target_incident,
                'source_incident': incident,
                'email_three': new_email_tree,
                'move_email_form': confirm_form,
                'selected_email_ids': email_ids_groups,
                'confirm_stage': True,
                'can_manage': can_manage,
                'incident_form': incident_form,
                'monitoring': monitiring_equipment,
                'active_tab': 'email',
                'planned_works': planned_works,
                'planned_works_total': planned_works_total,
                'incident_similarity': incident_similarity,
                'stage_panel_links': stage_panel_links,
                'emails_with_attachments': emails_with_attachments,
                'total_attachments_count': total_attachments_count,
            }
            return render(request, template_name, context)

        else:
            for _, errors in move_email_form.errors.items():
                for error in errors:
                    messages.error(request, error)

            selected_email_ids = move_email_form.data.get('email_ids', [])
    else:
        selected_email_ids = (
            move_email_form.initial.get('email_ids', [])
            if is_basic_emails_view_type else []
        )

    IncidentLinkFormSet = modelformset_factory(
        IncidentLink,
        form=IncidentLinkInlineForm,
        extra=1 if can_manage else 0,
        can_delete=True if can_manage else False,
        max_num=MAX_INCIDENT_LINKS,
        validate_max=True
    )

    link_type_order = [
        (IncidentLinkType.PARENT, 1),
        (IncidentLinkType.SUBTASK, 2),
        (IncidentLinkType.BLOCKS, 3),
        (IncidentLinkType.DEPENDS_ON, 4),
        (IncidentLinkType.DUPLICATE, 5),
        (IncidentLinkType.RELATED, 6),
    ]

    type_sort_expression = Case(
        *[
            When(link_type=typ, then=Value(order))
            for typ, order in link_type_order
        ],
        default=Value(999),
        output_field=IntegerField()
    )

    latest_status_subquery = IncidentStatusHistory.objects.filter(
        incident=OuterRef('target_incident_id')
    ).order_by('-insert_date', '-id')

    incident_links_queryset = (
        IncidentLink.objects
        .filter(
            source_incident=incident
        )
        .select_related(
            'target_incident',
            'target_incident__incident_type',
        )
        .prefetch_related(
            'target_incident__categories'
        )
        .annotate(
            latest_status_name=Subquery(
                latest_status_subquery.values('status__name')[:1]
            ),
            latest_status_date=Subquery(
                latest_status_subquery.values('insert_date')[:1]
            ),
            latest_status_class=Subquery(
                latest_status_subquery.values(
                    'status__status_type__css_class'
                )[:1]
            ),
        )
        .order_by(
            type_sort_expression,
            'target_incident_id'
        )
    )

    if request.method == 'POST' and 'incident_links_submit' in request.POST:
        incident_links_formset = IncidentLinkFormSet(
            request.POST,
            prefix='incident_links',
            queryset=incident_links_queryset,
            form_kwargs={'request': request}
        )

        if incident_links_formset.is_valid():
            instances = incident_links_formset.save(commit=False)
            logs_to_create = []

            with transaction.atomic():
                for obj in incident_links_formset.deleted_objects:
                    inverse_type = obj.get_inverse_type(obj.link_type)

                    logs_to_create.append(IncidentChangeLog(
                        incident=incident,
                        changed_by=user,
                        field_name=f'Связь с {obj.target_incident}',
                        old_value=(
                            f'{obj.get_link_type_display()}'
                        ),
                        new_value=None
                    ))

                    logs_to_create.append(IncidentChangeLog(
                        incident=obj.target_incident,
                        changed_by=user,
                        field_name=f'Связь от {obj.source_incident}',
                        old_value=(
                            f'{IncidentLinkType(inverse_type).label}'
                        ),
                        new_value=None
                    ))

                    obj.delete()

                try:
                    for obj in instances:
                        if not obj.pk:
                            obj.source_incident = incident
                        obj.save(changed_by=user)

                    if logs_to_create:
                        IncidentChangeLog.objects.bulk_create(logs_to_create)

                    messages.success(request, 'Связи успешно обновлены.')
                    return redirect(
                        'incidents:incident_detail', incident_id=incident.id
                    )
                except ValidationError as e:
                    if hasattr(e, 'message_dict'):
                        for field, errors in e.message_dict.items():
                            for error in errors:
                                messages.error(request, f'{error}')
                    else:
                        for error in e.messages:
                            messages.error(
                                request, f'Ошибка сохранения: {error}'
                            )

        for form in incident_links_formset:
            if form.errors:
                for field, errors in form.errors.items():
                    for error in errors:
                        if field == '__all__':
                            messages.error(request, f'{error}')
                        else:
                            field_label = form.fields[field].label or field
                            messages.error(
                                request,
                                f'Ошибка в поле "{field_label}": {error}'
                            )

    else:
        incident_links_formset = IncidentLinkFormSet(
            prefix='incident_links',
            queryset=incident_links_queryset
        )

    planned_works = (
        PlannedWork.objects
        .filter(
            Q(end_date__isnull=True) | Q(end_date__gt=timezone.now()),
            pole=incident.pole,
        )
        .order_by('insert_date', 'id')
    )
    planned_works_total = len(planned_works)

    incident_links_total = len(incident_links_formset)
    incident_links_total = (
        incident_links_total - 1 if can_manage else incident_links_total
    )

    incident_similarity = incident_similarity_service.find_similar(incident)

    latest_phase_by_prefix, stage_panel_links = (
        get_incident_stage_summary(incident)
    )

    emails_with_attachments, total_attachments_count = (
        get_emails_with_attachments(email_three)
    )

    context = {
        'incident': incident,
        'email_three': email_three,
        'move_email_form': move_email_form,
        'selected_email_ids': selected_email_ids,
        'confirm_stage': confirm_stage,
        'can_manage': can_manage,
        'incident_form': incident_form,
        'monitoring': monitiring_equipment,
        'active_tab': 'incident',
        'emails_view_type': emails_view_type,
        'incident_links_formset': incident_links_formset,
        'incident_links_total': incident_links_total,
        'planned_works': planned_works,
        'planned_works_total': planned_works_total,
        'incident_similarity': incident_similarity,
        'stage_panel_links': stage_panel_links,
        'emails_with_attachments': emails_with_attachments,
        'total_attachments_count': total_attachments_count,
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
@require_POST
def confirm_move_emails(request: HttpRequest) -> HttpResponse:
    """Обработка подтверждения переноса писем."""
    form = ConfirmMoveEmailsForm(data=request.POST)

    if not form.is_valid():
        for _, errors in form.errors.items():
            for error in errors:
                messages.error(request, error)
        return redirect(request.META.get('HTTP_REFERER', 'incidents:index'))

    source_incident: Incident = form.cleaned_data['source_incident_id']
    target_incident: Incident = form.cleaned_data['target_incident_code']
    email_ids_groups: list[list[int]] = form.cleaned_data['email_ids']

    if source_incident.code is None or target_incident.code is None:
        messages.error(
            request,
            f'Инцидент {source_incident} и/или {target_incident} не найден'
        )
        return redirect(request.META.get('HTTP_REFERER', 'incidents:index'))

    email_ids = [email_id for group in email_ids_groups for email_id in group]

    # Дополнительные параметры запроса нужны для YandexTracker:
    emails_to_move = EmailMessage.objects.filter(
        pk__in=email_ids,
        email_incident=source_incident,
    ).order_by('id')

    old_emails = list(emails_to_move)

    with transaction.atomic():
        emails_to_move.update(
            email_incident=target_incident,
            need_2_add_in_yandex_tracker=True,
            was_added_2_yandex_tracker=False,  # Надо для трекера
        )

        last_email = EmailMessage.objects.filter(
            email_incident=source_incident,
            is_email_from_yandex_tracker=False,
            was_added_2_yandex_tracker=True,
        ).exclude(pk__in=email_ids).order_by('-email_date').first()

        if last_email:
            last_email.need_2_add_in_yandex_tracker = True
            last_email.was_added_2_yandex_tracker = False
            last_email.save()

        source_name = source_incident.code if (
            source_incident.code
        ) else f'ID-{source_incident.pk}'
        target_name = target_incident.code if (
            target_incident.code
        ) else f'ID-{target_incident.pk}'

        IncidentHistory.objects.create(
            incident=source_incident,
            action=(
                f'Письма с ID {", ".join(map(str, email_ids))} '
                f'перенесены в инцидент {target_name}.'
            ),
            performed_by=request.user,
        )
        IncidentHistory.objects.create(
            incident=target_incident,
            action=(
                f'Письма с ID {", ".join(map(str, email_ids))} '
                f'добавлены из инцидента {source_name}.'
            ),
            performed_by=request.user,
        )

        try:
            if source_incident.is_yt_tracker_controlled and yt_manager:
                yt_comments = yt_manager.select_issue_comments(
                    source_incident.code
                )
            else:
                yt_comments = []

            tasks = []

            for comment in yt_comments:
                comment_id: int = comment['id']

                for email in old_emails:
                    if yt_manager.is_comment_related(comment, email):
                        tasks.append(
                            partial(
                                yt_manager.delete_comment,
                                source_incident.code,
                                comment_id,
                            )
                        )
                        break

            if tasks:
                tasks_in_threads(
                    tasks, yt_logger, cpu_bound=False, raise_exs=True
                )

        except (ApiNotFound, ApiBadRequest):
            transaction.set_rollback(True)
            messages.error(
                request,
                'В YandexTracker не найден инцидент с кодом: '
                f'{source_incident.code}'
            )
        except (ApiTooManyRequests, ApiServerError):
            transaction.set_rollback(True)
            messages.warning(
                request,
                'YandexTracker временно не доступен. Попробуйте позже.'
            )
        else:
            if target_incident.is_yt_tracker_controlled:
                messages.success(
                    request,
                    'Письма успешно перенесены. '
                    'В ближайшее время они появятся в YandexTracker как '
                    f'комментарии к задаче {target_incident.code}.'
                )
            else:
                messages.success(request, 'Письма успешно перенесены.')

    return redirect(
        'incidents:incident_detail', incident_id=source_incident.id
    )


@login_required
@role_required(allowed_roles=[Roles.DISPATCH])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def create_incident(request: HttpRequest) -> HttpResponse:
    template_name = 'incidents/create_incident.html'

    user: User = request.user

    allowed_statuses = get_allowed_statuses(None)

    if request.method == 'POST':
        form = IncidentForm(
            data=request.POST,
            can_edit=True,
            author=user,
            allowed_statuses=allowed_statuses,
        )

        if form.is_valid():
            incident: Incident = form.save()
            incident.is_yt_tracker_controlled = False
            incident.is_auto_incident = False
            incident.save()
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )

    else:
        form = IncidentForm(
            initial={
                'responsible_user': request.user,
            },
            can_edit=True,
            author=user,
            allowed_statuses=allowed_statuses,
        )

    context = {
        'form': form,
        'active_tab': 'incident',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def new_email(
    request: HttpRequest,
    incident_id: int,
    reply_email_id: Optional[int] = None
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    error_message = validate_actual_email_incident(incident, last_status)

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    emails = incident.all_incident_emails

    first_email: Optional[EmailMessage] = emails[0] if emails else None

    reply_to_email: Optional[EmailMessage] = None
    if reply_email_id is not None:
        reply_to_email = next(
            (e for e in emails if e.id == reply_email_id),
            None
        )
        if not reply_to_email:
            raise Http404

    previous_plain = None
    previous_html = None

    if reply_to_email is not None:
        previous_plain, previous_html = get_previous_email_body(reply_to_email)

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=(
                        reply_to_email.email_msg_id
                        if reply_to_email else None
                    ),
                )

                if reply_to_email:
                    # Копируем все references исходного письма:
                    for ref in reply_to_email.prefetched_references:
                        EmailReference.objects.create(
                            email_msg=email_msg,
                            email_msg_references=ref.email_msg_references
                        )

                    # Добавляем само письмо, на которое отвечаем:
                    EmailReference.objects.create(
                        email_msg=email_msg,
                        email_msg_references=reply_to_email.email_msg_id
                    )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(email_msg.id)
                )

                incident.save()  # Обновление update_date

                log_msg = (
                    f'Отправлен ответ (ID: {email_msg.id}) на '
                    f'письмо (ID: {reply_email_id}).'
                ) if reply_to_email else (
                    f'Отправлено новое письмо (ID: {email_msg.id}).'
                )

                IncidentHistory.objects.create(
                    incident=incident,
                    action=log_msg,
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            reply_to_email is None
            and first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )

            initial_data['subject'] = clean_subj

        elif reply_to_email is not None:
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = f'Re: {clean_subj}'

            email_to = [
                obj.email_to for obj in reply_to_email.prefetched_to
                if obj.email_to != email_parser.email_login
            ]
            if reply_to_email.email_from != email_parser.email_login:
                email_to.append(reply_to_email.email_from)

            initial_data['to'] = ', '.join(email_to)
            initial_data['cc'] = ', '.join([
                obj.email_to for obj in reply_to_email.prefetched_cc
                if obj.email_to != email_parser.email_login
            ])
        else:
            clean_subj = clean_email_subject('', incident)
            initial_data['subject'] = clean_subj

        initial_data['body'] = get_incident_signature(incident)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'reply_to_email': reply_to_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_operator(request: HttpRequest, incident_id: int) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    error_message = validate_notify_operator(
        incident,
        last_status,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    emails = incident.all_incident_emails

    first_email: Optional[EmailMessage] = emails[0] if emails else None

    reply_to_email = first_email

    previous_plain, previous_html = None, None

    if reply_to_email:
        previous_plain, previous_html = get_previous_email_body(reply_to_email)

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=(
                        reply_to_email.email_msg_id
                        if reply_to_email else None
                    ),
                )

                if reply_to_email:
                    # Копируем все references исходного письма:
                    for ref in reply_to_email.prefetched_references:
                        EmailReference.objects.create(
                            email_msg=email_msg,
                            email_msg_references=ref.email_msg_references
                        )

                    # Добавляем само письмо, на которое отвечаем:
                    EmailReference.objects.create(
                        email_msg=email_msg,
                        email_msg_references=reply_to_email.email_msg_id
                    )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=NOTIFY_OP_IN_WORK_STATUS_NAME)
                )

                category_names = {
                    c.name for c in incident.categories.all()
                }
                comments = (
                    'Статус установлен автоматически: '
                    'отправлен автоответ заявителю о принятии работ.'
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=new_status,
                    comments=comments,
                    author=user,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )
                incident.statuses.add(new_status)

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(
                        email_msg.id,
                        new_status_name=NOTIFIED_OP_IN_WORK_STATUS_NAME,
                    )
                )

                incident.save()

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) оператору '
                        'о принятии инцидента в работу.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено заявителю.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            reply_to_email is None
            and first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = clean_subj

        elif reply_to_email is not None:
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = f'Re: {clean_subj}'

            email_to = [
                obj.email_to for obj in reply_to_email.prefetched_to
                if obj.email_to != email_parser.email_login
            ]
            if reply_to_email.email_from != email_parser.email_login:
                email_to.append(reply_to_email.email_from)

            initial_data['to'] = ', '.join(email_to)
            initial_data['cc'] = ', '.join(
                [
                    obj.email_to for obj in reply_to_email.prefetched_cc
                    if obj.email_to != email_parser.email_login
                ]
            )

        incident_label = f'{incident.code} ' if incident.code else ''

        initial_data['body'] = (
            'Добрый день!\n\n'
            'Уведомляем вас о принятии инцидента '
            f'{incident_label} в работу.\n\n'
            'ДЕТАЛИ ИНЦИДЕНТА:\n'
            '  • Текущий статус: Первичная диагностика события.\n'
            '  • Ожидаемое действие: Назначение ответственного исполнителя '
            'и сбор первичных данных.\n\n'
            'Информирование о результатах диагностики '
            'будет направлено отдельным сообщением.\n\n'
            f'{SUBJECT_WARNING_TEXT}'
            f'{DISPATCHER_SIGNATURE}'
        )

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': 'Уведомление оператору о принятии инцидента в работу',
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_avr_contractor(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    category_names = {
        c.name for c in incident.categories.all()
    }

    error_message = validate_notify_avr(
        incident,
        last_status,
        category_names,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )

    previous_plain = None
    previous_html = None

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=None,
                )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=NOTIFY_CONTRACTOR_STATUS_NAME)
                )

                comments = (
                    'Статус установлен автоматически: отправлен автоответ '
                    'о передаче инцидента подрядчику (АВР).'
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=new_status,
                    comments=comments,
                    author=user,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )
                incident.statuses.add(new_status)

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(
                        email_msg.id,
                        new_status_name=NOTIFIED_CONTRACTOR_STATUS_NAME,
                    )
                )

                incident.avr_start_date = (
                    incident.avr_start_date
                    or incident.incident_date
                )
                incident.save()

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) подрядчику '
                        'по АВР о передачи инцидента в работу.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено подрядчику по АВР.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = clean_subj

        avr_emails = [
            obj.email.email
            for obj in incident.pole.prefetched_pole_avr_emails
        ]

        initial_data['to'] = ', '.join(avr_emails)

        text_parts = []

        incident_label = f'{incident.code} ' if incident.code else ''

        text_parts.append(
            f'На вас назначен инцидент {incident_label} (АВР).'
        )

        pole = incident.pole

        text_parts.append('\nИНФОРМАЦИЯ ОБ ОПОРЕ:')
        text_parts.append(f'  • Шифр опоры: {pole.pole}')

        region = pole.region.region_ru or pole.region.region_en
        if not pole.address:
            text_parts.append(f'  • Регион: {region}')

        if pole.address:
            text_parts.append(f'  • Адрес: {pole.address}')

        if pole.pole_latitude and pole.pole_longtitude:
            text_parts.append(
                f'  • Координаты: {pole.pole_latitude}, {pole.pole_longtitude}'
            )

        if incident.base_station:
            bs = incident.base_station

            text_parts.append('\nИНФОРМАЦИЯ О БАЗОВОЙ СТАНЦИИ:')
            text_parts.append(f'  • Номер БС: {bs.bs_name}')

            if hasattr(bs, 'prefetched_operators'):
                operators = [
                    op.operator_name
                    for op in bs.prefetched_operators
                ]
            else:
                operators = list(
                    bs.operator.values_list('operator_name', flat=True)
                )

            if operators:
                text_parts.append(f'  • Операторы: {", ".join(operators)}')

        text_parts.append('\nДЕТАЛИ ИНЦИДЕНТА:')

        incident_date = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y %H:%M (МСК)')
        )

        text_parts.append(f'  • Дата регистрации: {incident_date}')

        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'

            if incident.incident_subtype:
                incident_type += (
                    f' ({incident.incident_subtype.name})'
                )

            text_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                text_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                text_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        incident.avr_start_date = (
            incident.avr_start_date
            or incident.incident_date
        )

        if incident.sla_avr_deadline:
            sla_deadline = (
                incident.sla_avr_deadline
                .astimezone(CURRENT_TZ)
                .strftime('%d.%m.%Y %H:%M (МСК)')
            )
            text_parts.append(f'  • SLA дедлайн: {sla_deadline}')

        text_parts.append(
            '\nПожалуйста, подтвердите принятие данной заявки в работу '
            'ответным письмом в течение 30 минут '
            'с момента получения настоящего уведомления.\n'
        )
        text_parts.append(
            'Кроме того, в ответном письме '
            'обязательно укажите ориентировочное '
            'время выезда аварийной бригады на объект — для первичной '
            'диагностики неисправности и аварийно-восстановительных работ '
            'в своей зоне ответственности.\n'
        )

        text_parts.append(SUBJECT_WARNING_TEXT)

        text_parts.append(f'{DISPATCHER_SIGNATURE}')

        if first_email:
            first_email_plain, _ = get_previous_email_body(first_email)
            if first_email_plain:
                text_parts.append(first_email_plain)

        initial_data['body'] = '\n'.join(text_parts)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': (
            'Уведомление подрядчику по АВР о передаче инцидента'
        ),
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_rvr_contractor(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    category_names = {
        c.name for c in incident.categories.all()
    }

    error_message = validate_notify_rvr(
        incident,
        last_status,
        category_names,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )

    previous_plain = None
    previous_html = None

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=None,
                )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=NOTIFY_CONTRACTOR_STATUS_NAME)
                )

                comments = (
                    'Статус установлен автоматически: отправлен автоответ'
                    'о передаче инцидента подрядчику (РВР).'
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=new_status,
                    comments=comments,
                    author=user,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )
                incident.statuses.add(new_status)

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(
                        email_msg.id,
                        new_status_name=NOTIFIED_CONTRACTOR_STATUS_NAME,
                    )
                )

                now = timezone.now()
                incident.rvr_start_date = incident.rvr_start_date or now
                incident.save()

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) подрядчику '
                        'по РВР о передачи инцидента в работу.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено подрядчику по РВР.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = clean_subj

        rvr_emails = resolve_rvr_emails(incident)
        initial_data['to'] = ', '.join(rvr_emails)

        text_parts = []

        incident_label = f'{incident.code} ' if incident.code else ''

        text_parts.append(
            f'На вас назначен инцидент {incident_label} (РВР).'
        )

        pole = incident.pole

        text_parts.append('\nИНФОРМАЦИЯ ОБ ОПОРЕ:')
        text_parts.append(f'  • Шифр опоры: {pole.pole}')

        region = pole.region.region_ru or pole.region.region_en
        if not pole.address:
            text_parts.append(f'  • Регион: {region}')

        if pole.address:
            text_parts.append(f'  • Адрес: {pole.address}')

        if pole.pole_latitude and pole.pole_longtitude:
            text_parts.append(
                f'  • Координаты: {pole.pole_latitude}, {pole.pole_longtitude}'
            )

        if pole and pole.avr_contractor.contractor_name != UNDEFINED_CASE:
            text_parts.append(
                f'  • Подрядчик по АВР: {pole.avr_contractor.contractor_name}'
            )

        if incident.base_station:
            bs = incident.base_station

            text_parts.append('\nИНФОРМАЦИЯ О БАЗОВОЙ СТАНЦИИ:')
            text_parts.append(f'  • Номер БС: {bs.bs_name}')

            if hasattr(bs, 'prefetched_operators'):
                operators = [
                    op.operator_name
                    for op in bs.prefetched_operators
                ]
            else:
                operators = list(
                    bs.operator.values_list('operator_name', flat=True)
                )

            if operators:
                text_parts.append(f'  • Операторы: {", ".join(operators)}')

        text_parts.append('\nДЕТАЛИ ИНЦИДЕНТА:')

        incident_date = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y %H:%M (МСК)')
        )

        text_parts.append(f'  • Дата регистрации: {incident_date}')

        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'

            if incident.incident_subtype:
                incident_type += (
                    f' ({incident.incident_subtype.name})'
                )

            text_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                text_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                text_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        now = timezone.now()
        incident.rvr_start_date = incident.rvr_start_date or now

        if incident.sla_rvr_deadline:
            sla_deadline = (
                incident.sla_rvr_deadline
                .astimezone(CURRENT_TZ)
                .strftime('%d.%m.%Y %H:%M (МСК)')
            )
            text_parts.append(f'  • SLA дедлайн: {sla_deadline}')

        text_parts.append(
            '\nПожалуйста, подтвердите принятие заявки в работу '
            'ответным письмом.\n'
        )
        text_parts.append(
            'В ответном письме обязательно укажите ориентировочное время '
            'выполнения работ на объекте.\n'
        )

        text_parts.append(SUBJECT_WARNING_TEXT)

        text_parts.append(DISPATCHER_SIGNATURE)

        if first_email:
            first_email_plain, _ = get_previous_email_body(first_email)
            if first_email_plain:
                text_parts.append(first_email_plain)

        initial_data['body'] = '\n'.join(text_parts)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': (
            'Уведомление подрядчику по РВР о передаче инцидента'
        ),
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_incident_closed(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    error_message = validate_notify_incident_closed(
        incident,
        last_status,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )
    reply_to_email = first_email

    previous_plain, previous_html = None, None
    if reply_to_email:
        previous_plain, previous_html = get_previous_email_body(reply_to_email)

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=(
                        reply_to_email.email_msg_id
                        if reply_to_email else None
                    ),
                )

                if reply_to_email:
                    # Копируем все references исходного письма:
                    for ref in reply_to_email.prefetched_references:
                        EmailReference.objects.create(
                            email_msg=email_msg,
                            email_msg_references=ref.email_msg_references
                        )

                    # Добавляем само письмо, на которое отвечаем:
                    EmailReference.objects.create(
                        email_msg=email_msg,
                        email_msg_references=reply_to_email.email_msg_id
                    )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=NOTIFY_OP_END_STATUS_NAME)
                )

                category_names = {
                    c.name for c in incident.categories.all()
                }
                comments = (
                    'Статус установлен автоматически: '
                    'отправлен автоответ заявителю о закрытии инцидента.'
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=new_status,
                    comments=comments,
                    author=user,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )
                incident.statuses.add(new_status)

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(
                        email_msg.id,
                        new_status_name=NOTIFIED_OP_END_STATUS_NAME,
                    )
                )

                now = timezone.now()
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

                incident.save()

                contractor_was_notified = notify_contractor_incident_closed(
                    incident, subject
                )

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) о закрытии '
                        'инцидента.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено заявителю.'
                )
            )

            was_avr = contractor_was_notified['notify_avr']
            was_rvr = contractor_was_notified['notify_rvr']
            contractor_msg_id = contractor_was_notified['msg_id']

            if was_avr or was_rvr:
                contractors = []

                if was_avr:
                    contractors.append(AVR_CATEGORY)
                if was_rvr:
                    contractors.append(RVR_CATEGORY)

                messages.success(
                    request,
                    (
                        f'Письмо (ID: {contractor_msg_id}) готовится к '
                        'отправке и скоро будет доставлено подрядчику по '
                        f'{" и ".join(contractors)}.'
                    )
                )

            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            reply_to_email is None
            and first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = clean_subj

        elif reply_to_email is not None:
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = f'Re: {clean_subj}'

            email_to = [
                obj.email_to for obj in reply_to_email.prefetched_to
                if obj.email_to != email_parser.email_login
            ]
            if reply_to_email.email_from != email_parser.email_login:
                email_to.append(reply_to_email.email_from)

            initial_data['to'] = ', '.join(email_to)

            initial_data_cc = [
                obj.email_to for obj in reply_to_email.prefetched_cc
                if obj.email_to != email_parser.email_login
            ]

            initial_data['cc'] = ', '.join(initial_data_cc)

        incident_label = incident.code or ''

        auto_close_ttl = get_incident_auto_close_ttl(incident)
        auto_close_human_ttl = format_timedelta_readable(auto_close_ttl)

        details_parts = []
        pole = incident.pole

        # 1. Дата регистрации
        registration_date = (
            incident.incident_date.astimezone(CURRENT_TZ)
            .strftime('%Y-%m-%d %H:%M')
        )
        details_parts.append(
            f'  • Дата регистрации: {registration_date} (МСК)'
        )

        # 2. Тип и подтип инцидента
        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'
            if incident.incident_subtype:
                incident_type += f' ({incident.incident_subtype.name})'
            details_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                details_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                details_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        if pole:
            details_parts.append(f'  • Шифр опоры: {pole.pole}')
            region = pole.region.region_ru or pole.region.region_en
            if not pole.address:
                details_parts.append(f'  • Регион: {region}')
            if pole.address:
                details_parts.append(f'  • Адрес: {pole.address.strip()}')

        details_text = '\n'.join(details_parts)

        initial_data['body'] = (
            f'Инцидент {incident_label} устранён.\n\n'

            'ДЕТАЛИ ИНЦИДЕНТА:\n'
            f'{details_text}\n\n'

            'Пожалуйста, проверьте, что проблема больше неактуальна, '
            'и подтвердите решение ответным письмом.\n\n'

            f'Если в течение {auto_close_human_ttl} с момента получения '
            'настоящего уведомления обратная связь не будет получена, '
            'заявка будет закрыта автоматически.\n\n'

            'Если проблема сохраняется или возникли вопросы — '
            'сообщите об этом, и мы вернём её в работу.\n\n'

            # Добавляем предупреждение о смене темы (наша новая константа)
            f'{SUBJECT_WARNING_TEXT}'

            # Подпись диспетчера
            f'{DISPATCHER_SIGNATURE}'
        )

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': 'Уведомление заявителю о закрытии инцидента',
        'active_tab': 'email',
    }

    return render(request, template_name, context)


class IncidentAutocomplete(autocomplete.Select2QuerySetView):
    def get_queryset(self):
        user: User = self.request.user
        if (
            not user.is_authenticated
            or (user.role in [Roles.GUEST] and not user.is_superuser)
            or not user.is_active
        ):
            return Incident.objects.none()

        q = self.q
        qs = Incident.objects.all()

        if q:
            qs = qs.filter(code__icontains=q).order_by('code')

        return qs[:INCIDENTS_PER_PAGE]


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_vols_contractor(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    category_names = {
        c.name for c in incident.categories.all()
    }

    error_message = validate_notify_vols(
        incident,
        last_status,
        category_names,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )

    previous_plain = None
    previous_html = None

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=None,
                )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=NOTIFY_CONTRACTOR_STATUS_NAME)
                )

                comments = (
                    'Статус установлен автоматически: отправлен автоответ'
                    'о передаче инцидента подрядчику (ВОЛС).'
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=new_status,
                    comments=comments,
                    author=user,
                    is_avr_category=AVR_CATEGORY in category_names,
                    is_rvr_category=RVR_CATEGORY in category_names,
                    is_dgu_category=DGU_CATEGORY in category_names,
                    is_eks_category=EKS_CATEGORY in category_names,
                )
                incident.statuses.add(new_status)

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(
                        email_msg.id,
                        new_status_name=NOTIFIED_CONTRACTOR_STATUS_NAME,
                    )
                )

                now = timezone.now()
                incident.save()

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) подрядчику '
                        'по ВОЛС о передачи инцидента в работу.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено подрядчику по ВОЛС.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        initial_data['subject'] = (
            'Принятие в работу заявки на устранение аварии на участке ВОЛС'
        )

        vols_emails = (
            incident.vols_contractor.email.all()
            if incident.vols_contractor else []
        )
        vols_emails = [em.email for em in vols_emails]
        initial_data['to'] = ', '.join(vols_emails)

        if VOLS_DEFAULT_PARTICIPANTS:
            initial_data['cc'] = ', '.join(VOLS_DEFAULT_PARTICIPANTS)

        text_parts = []

        incident_label = f'{incident.code} ' if incident.code else ''

        text_parts.append(
            f'На вас назначен инцидент {incident_label.strip()} (ВОЛС).'
        )

        text_parts.append('\nИНФОРМАЦИЯ О ВОЛС:')

        now = timezone.now()
        now_local = timezone.localtime(now)

        date_str = now_local.strftime('%d.%m.%Y')
        datetime_str = now_local.strftime('%d.%m.%Y %H:%M')

        default_vols_msg_1 = (
            '  • Трасса ВОЛС: [наименование]\n'
            f'  • Номер ВОЛС: {incident.vols.name}\n'
            '  • Точка А: [шифр опоры]\n'
            '  • Точка Б: [шифр опоры]\n'
            '  • Характер аварии: '
            '[повреждение кабеля / обрыв ВО / затухание / отказ оборудования '
            'и т. п.]\n'
            f'  • Дата обнаружения аварии: {datetime_str}\n'
            f'  • Требуемая дата начала работ: {date_str}'
        )

        text_parts.append(default_vols_msg_1)

        pole = incident.pole

        text_parts.append('\nИНФОРМАЦИЯ ОБ ОПОРЕ:')
        text_parts.append(f'  • Шифр опоры: {pole.pole}')

        region = pole.region.region_ru or pole.region.region_en
        if not pole.address:
            text_parts.append(f'  • Регион: {region}')

        if pole.address:
            text_parts.append(f'  • Адрес: {pole.address}')

        if pole.pole_latitude and pole.pole_longtitude:
            text_parts.append(
                f'  • Координаты: {pole.pole_latitude}, {pole.pole_longtitude}'
            )

        if incident.vols_contractor:
            text_parts.append(
                f'  • Подрядчик по ВОЛС: {incident.vols_contractor.name}'
            )

        if incident.base_station:
            bs = incident.base_station

            text_parts.append('\nИНФОРМАЦИЯ О БАЗОВОЙ СТАНЦИИ:')
            text_parts.append(f'  • Номер БС: {bs.bs_name}')

            if hasattr(bs, 'prefetched_operators'):
                operators = [
                    op.operator_name
                    for op in bs.prefetched_operators
                ]
            else:
                operators = list(
                    bs.operator.values_list('operator_name', flat=True)
                )

            if operators:
                text_parts.append(f'  • Операторы: {", ".join(operators)}')

        text_parts.append('\nДЕТАЛИ ИНЦИДЕНТА:')

        incident_date = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y %H:%M (МСК)')
        )

        text_parts.append(f'  • Дата регистрации: {incident_date}')

        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'

            if incident.incident_subtype:
                incident_type += (
                    f' ({incident.incident_subtype.name})'
                )

            text_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                text_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                text_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        default_vols_msg_2 = (
            '\nПросим подтвердить принятие заявки в работу ответным письмом '
            'в течение 20 минут с момента получения данного уведомления.\n'
            '\nВ ответном письме просим указать:\n'
            '  • Предварительное время выезда аварийной бригады на объект '
            'для проведения первичной диагностики места повреждения.\n'
            '  • ФИО и контактный телефон ответственного лица '
            '(старшего аварийной бригады или диспетчера) '
            'для оперативной связи.\n\n'
            'Участок ВОЛС является значимым для оказания услуг связи, '
            'в связи с чем просим обеспечить выполнение работ '
            'в максимально сжатые сроки.'
        )

        text_parts.append(default_vols_msg_2)

        signature = get_incident_signature(incident, True)

        text_parts.append(signature)

        if first_email:
            first_email_plain, _ = get_previous_email_body(first_email)
            if first_email_plain:
                text_parts.append(first_email_plain)

        initial_data['body'] = '\n'.join(text_parts)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': (
            'Уведомление подрядчику по ВОЛС о передаче инцидента'
        ),
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_plr_contractor(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )

    error_message = validate_notify_plr(
        incident,
        last_status,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=False,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=None,
                )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(email_msg.id)
                )

                now = timezone.now()
                incident.save()

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) '
                        'с уведомлением о проведении аварийных/плановых работ.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        clean_subj = clean_email_subject(
            first_email.email_subject or '', incident
        )
        initial_data['subject'] = clean_subj

        text_parts = []

        # 1. Заголовок
        text_parts.append(
            f'Уведомляем вас, что на объекте {incident.pole.pole} '
            'проводятся плановые/аварийные работы.'
        )

        # 2. Информация об опоре (оставляем, так как это важно для привязки)
        pole = incident.pole
        text_parts.append('\nИНФОРМАЦИЯ ОБ ОПОРЕ:')
        text_parts.append(f'  • Шифр опоры: {pole.pole}')

        region = pole.region.region_ru or pole.region.region_en
        if not pole.address:
            text_parts.append(f'  • Регион: {region}')
        if pole.address:
            text_parts.append(f'  • Адрес: {pole.address.strip()}')
        if pole.pole_latitude and pole.pole_longtitude:
            text_parts.append(
                f'  • Координаты: {pole.pole_latitude}, {pole.pole_longtitude}'
            )

        # 3. Детали инцидента
        text_parts.append('\nДЕТАЛИ ИНЦИДЕНТА:')
        incident_date = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y %H:%M (МСК)')
        )
        text_parts.append(f'  • Дата регистрации: {incident_date}')

        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'
            if incident.incident_subtype:
                incident_type += f' ({incident.incident_subtype.name})'
            text_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                text_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                text_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        now = timezone.now()

        estimated_restore_time = '[ДД.ММ.ГГГГ ЧЧ:ММ]'

        text_parts.append(
            '\nПричина отсутствия штатного электропитания: '
            'аварийные/плановые работы, '
            'проводимые сетевой организацией в зоне своей ответственности.\n'
        )

        text_parts.append(
            f'Ориентировочное восстановление штатного питания — '
            f'{estimated_restore_time}\n'
        )

        # 5. Предупреждение про тему письма
        text_parts.append(SUBJECT_WARNING_TEXT)

        text_parts.append(DISPATCHER_SIGNATURE)

        initial_data['body'] = '\n'.join(text_parts)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'email_header': (
            'Уведомление о проведении плановых/аварийных работ.'
        ),
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def notify_feedback_avr_contractor(
    request: HttpRequest, incident_id: int
) -> HttpResponse:
    template_name = 'emails/new_email.html'
    incident = IncidentSelector.incidents_with_email_history(incident_id)

    user: User = request.user
    if user.role == Roles.INTERN and incident.responsible_user != user:
        messages.error(
            request,
            'У вас нет прав для отправки сообщения по этому инциденту. '
            'Доступно только ответственному лицу или диспетчеру.'
        )
        return redirect('incidents:incident_detail', incident_id=incident.id)

    last_status: Optional[IncidentStatus] = (
        incident.prefetched_status_history[0].status
        if incident.prefetched_status_history
        else None
    )

    category_names = {
        c.name for c in incident.categories.all()
    }

    error_message = validate_notify_feedback_avr(
        incident,
        last_status,
        category_names,
    )

    if error_message:
        messages.error(request, error_message)
        return redirect('incidents:incident_detail', incident_id=incident.id)

    first_email: Optional[EmailMessage] = (
        incident.all_incident_emails[0]
        if incident.all_incident_emails else None
    )

    previous_plain = None
    previous_html = None

    if request.method == 'POST':
        form = NewEmailForm(request.POST, request.FILES)

        if form.is_valid():
            now = timezone.now()
            message_id = generate_message_id()

            raw_subject = form.cleaned_data.get('subject') or ''

            subject = normalize_incident_subject(
                raw_subject,
                incident.code
            )

            with transaction.atomic():
                folder = EmailFolder.objects.get(name='SENT')

                email_msg = EmailMessage.objects.create(
                    email_msg_id=message_id,
                    email_subject=subject,
                    email_from=email_parser.email_login,
                    email_date=now,
                    email_body=form.cleaned_data.get('body'),
                    is_first_email=not first_email,
                    is_email_from_yandex_tracker=False,
                    was_added_2_yandex_tracker=False,
                    need_2_add_in_yandex_tracker=True,
                    email_incident=incident,
                    folder=folder,
                    status=EmailStatus.PENDING,
                    email_msg_reply_id=None,
                )

                for email in form.cleaned_data.get('to', []):
                    EmailTo.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                for email in form.cleaned_data.get('cc', []):
                    EmailToCC.objects.create(
                        email_msg=email_msg,
                        email_to=email
                    )

                files = form.cleaned_data.get('attachments')

                if files:
                    for f in files:
                        EmailAttachment.objects.create(
                            email_msg=email_msg,
                            file_url=f
                        )

                transaction.on_commit(
                    lambda: send_incident_email_task.delay(email_msg.id)
                )

                IncidentHistory.objects.create(
                    incident=incident,
                    action=(
                        f'Отправлено письмо (ID: {email_msg.id}) '
                        'запроса обратной связи подрядчику '
                        'по АВР.'
                    ),
                    performed_by=request.user,
                )

            messages.success(
                request,
                (
                    f'Письмо (ID: {email_msg.id}) готовится к отправке и '
                    'скоро будет доставлено подрядчику по АВР.'
                )
            )
            return redirect(
                'incidents:incident_detail', incident_id=incident.id
            )
    else:
        initial_data = {}

        if (
            first_email
            and first_email.email_subject
        ):
            clean_subj = clean_email_subject(
                first_email.email_subject or '', incident
            )
            initial_data['subject'] = clean_subj

        avr_emails = [
            obj.email.email
            for obj in incident.pole.prefetched_pole_avr_emails
        ]

        initial_data['to'] = ', '.join(avr_emails)

        text_parts = []

        incident_label = f'{incident.code} ' if incident.code else ''

        # Дата регистрации для текста (формат ДД.ММ.ГГГГ)
        incident_date_str = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y')
        )

        # 1. Заголовок и суть
        text_parts.append(
            f'Фиксируем, что по заявке {incident_label.strip()} '
            f'от {incident_date_str} в течение 24 часов от вас не получена '
            'обратная связь.\n'
        )

        # 2. Просьба предоставить информацию
        text_parts.append(
            'Просим предоставить информацию по инциденту: '
            'результат первичной диагностики, плановый срок устранения.\n'
        )

        # 3. Информация об опоре
        pole = incident.pole
        text_parts.append('ИНФОРМАЦИЯ ОБ ОПОРЕ:')
        text_parts.append(f'  • Шифр опоры: {pole.pole}')

        region = pole.region.region_ru or pole.region.region_en
        if not pole.address:
            text_parts.append(f'  • Регион: {region}')

        if pole.address:
            text_parts.append(f'  • Адрес: {pole.address.strip()}')

        if pole.pole_latitude and pole.pole_longtitude:
            text_parts.append(
                f'  • Координаты: {pole.pole_latitude}, {pole.pole_longtitude}'
            )

        # 4. Информация о БС
        if incident.base_station:
            bs = incident.base_station
            text_parts.append('\nИНФОРМАЦИЯ О БАЗОВОЙ СТАНЦИИ:')
            text_parts.append(f'  • Номер БС: {bs.bs_name}')

            if hasattr(bs, 'prefetched_operators'):
                operators = [
                    op.operator_name for op in bs.prefetched_operators
                ]
            else:
                operators = list(
                    bs.operator.values_list('operator_name', flat=True)
                )

            if operators:
                text_parts.append(f'  • Операторы: {", ".join(operators)}')

        # 5. Детали инцидента
        text_parts.append('\nДЕТАЛИ ИНЦИДЕНТА:')
        incident_date_full = (
            incident.incident_date
            .astimezone(CURRENT_TZ)
            .strftime('%d.%m.%Y %H:%M (МСК)')
        )
        text_parts.append(f'  • Дата регистрации: {incident_date_full}')

        if incident.incident_type:
            incident_type = f'  • Тип инцидента: {incident.incident_type.name}'
            if incident.incident_subtype:
                incident_type += f' ({incident.incident_subtype.name})'
            text_parts.append(incident_type)

            if (
                incident.incident_subtype
                and incident.incident_subtype.description
            ):
                text_parts.append(
                    f'  • Описание: {incident.incident_subtype.description}'
                )
            elif incident.incident_type.description:
                text_parts.append(
                    f'  • Описание: {incident.incident_type.description}'
                )

        if incident.sla_avr_deadline:
            sla_deadline = (
                incident.sla_avr_deadline
                .astimezone(CURRENT_TZ)
                .strftime('%d.%m.%Y %H:%M (МСК)')
            )
            text_parts.append(f'  • SLA дедлайн: {sla_deadline}')

        # 6. Предупреждение о последствиях
        text_parts.append(
            '\nОбращаем внимание: дальнейшее отсутствие ответа мы будем '
            'вынуждены расценить как невозможность обеспечения своевременного '
            'выполнения обязательств и зафиксировать нарушение сроков (SLA).\n'
        )

        text_parts.append(
            'Рассчитываем на оперативное решение вопроса.\n'
        )

        # 7. Предупреждение о смене темы (константа)
        text_parts.append(SUBJECT_WARNING_TEXT)

        # 8. Подпись
        text_parts.append(f'{DISPATCHER_SIGNATURE}')

        # 9. История переписки:
        # if first_email:
        #     first_email_plain, _ = get_previous_email_body(first_email)
        #     if first_email_plain:
        #         text_parts.append(first_email_plain)

        initial_data['body'] = '\n'.join(text_parts)

        form = NewEmailForm(initial=initial_data)

    context = {
        'incident': incident,
        'form': form,
        'first_email': first_email,
        'previous_plain': previous_plain,
        'previous_html': previous_html,
        'email_header': (
            'Уведомление подрядчику по АВР о передаче инцидента'
        ),
        'active_tab': 'email',
    }

    return render(request, template_name, context)


@login_required
@ratelimit(key='user_or_ip', rate='60/m', block=True)
def incident_stage_times(request: HttpRequest, incident_id: int, prefix: str):
    """CRUD фаз этапов инцидента одной категории (АВР / РВР / ДГУ / ЭКС)."""
    if prefix not in STAGE_TIME_FORMSETS:
        raise Http404('Неизвестная категория этапов.')

    incident = get_object_or_404(
        Incident.objects.select_related('pole', 'pole__region'),
        pk=incident_id,
    )
    FormSet = STAGE_TIME_FORMSETS[prefix]
    can_manage = can_manage_incident(request.user, incident)

    queryset = (
        IncidentStageTime.objects
        .filter(
            incident=incident,
            stage__category__name=STAGE_CATEGORY_BY_PREFIX[prefix],
        )
        .select_related(
            'incident__pole__region',
            'stage',
            'stage__category',
            'author',
        )
        .prefetch_related('stage__region_sla')
    )

    back_url = reverse(
        'incidents:incident_detail', kwargs={'incident_id': incident.pk}
    )
    current_stage_url = reverse(
        f'incidents:{prefix}_stage_times',
        kwargs={'incident_id': incident.pk, 'prefix': prefix},
    )

    if request.method == 'POST':
        if not can_manage:
            messages.error(
                request, 'Недостаточно прав для изменения этапов.'
            )
            return redirect(current_stage_url)

        formset = FormSet(
            request.POST,
            instance=incident,
            queryset=queryset,
            author=request.user,
            can_manage=can_manage,
        )
        if formset.is_valid():
            try:
                saved = formset.save()
            except ValidationError as exc:
                formset = FormSet(
                    request.POST,
                    instance=incident,
                    queryset=queryset,
                    author=request.user,
                    can_manage=can_manage,
                )
                formset._non_form_errors = [  # noqa: SLF001
                    *formset.non_form_errors(),
                    *exc.messages,
                ]
            else:
                messages.success(
                    request,
                    f'Этапы {STAGE_CATEGORY_BY_PREFIX[prefix]} сохранены '
                    f'({len(saved)} шт.).',
                )
                return redirect(current_stage_url)
        else:
            messages.error(
                request,
                f'Проверьте этапы '
                f'{STAGE_CATEGORY_BY_PREFIX[prefix]}',
            )
    else:
        formset = FormSet(
            instance=incident,
            queryset=queryset,
            author=request.user,
            can_manage=can_manage,
        )

    available_stages = (
        IncidentStage.objects
        .filter(
            is_active=True,
            category__name=STAGE_CATEGORY_BY_PREFIX[prefix],
        )
        .prefetch_related('region_sla')
        .order_by('order', 'name')
    )

    return render(
        request,
        'incidents/stages/incident_stage_times.html',
        {
            'incident': incident,
            'formset': formset,
            'prefix': prefix,
            'category_name': STAGE_CATEGORY_BY_PREFIX[prefix],
            'max_stages': MAX_STAGE_TIMES_PER_FORM,
            'can_manage': can_manage,
            'current_stage_url': current_stage_url,
            'back_url': back_url,
            'available_stages': available_stages,
        },
    )


@login_required
@role_required(allowed_roles=[Roles.DISPATCH, Roles.INTERN])
def incident_on_hold(request: HttpRequest, incident_id: int):
    incident = get_object_or_404(Incident, pk=incident_id)
    if incident.is_incident_finish:
        messages.error(request, 'Нельзя отложить завершенный инцидент.')
        return redirect('incidents:incident_detail', incident_id=incident.id)

    form = IncidentOnHoldForm(request.POST or None, incident=incident)

    if request.method == 'POST' and form.is_valid():
        on_hold_until = form.cleaned_data['on_hold_until']

        with transaction.atomic():
            # Блокируем запись на время проверки и обновления
            incident = Incident.objects.select_for_update().get(pk=incident.pk)

            last_history = (
                IncidentStatusHistory.objects.filter(incident=incident)
                .select_related('status')
                .order_by('-insert_date', '-id')
                .first()
            )

            is_already_on_hold = (
                last_history is not None
                and last_history.status.name == ON_HOLD_STATUS_NAME
            )

            incident.on_hold_until = on_hold_until
            incident.save(update_fields=['on_hold_until', 'update_date'])

            if is_already_on_hold:
                messages.success(
                    request,
                    (
                        'Время отсрочки обновлено до '
                        f'{on_hold_until:%d.%m.%Y %H:%M}.'
                    ),
                )
            else:
                on_hold_status, _ = IncidentStatus.objects.get_or_create(
                    name=ON_HOLD_STATUS_NAME,
                    defaults={'description': ON_HOLD_STATUS_DESC}
                )

                cat_names = set(
                    incident.categories.values_list('name', flat=True)
                )

                IncidentStatusHistory.objects.create(
                    incident=incident,
                    status=on_hold_status,
                    author=request.user,
                    is_avr_category=AVR_CATEGORY in cat_names,
                    is_rvr_category=RVR_CATEGORY in cat_names,
                    is_dgu_category=DGU_CATEGORY in cat_names,
                    is_eks_category=EKS_CATEGORY in cat_names,
                )
                messages.success(
                    request,
                    f'Инцидент отложен до {on_hold_until:%d.%m.%Y %H:%M}.',
                )

            now = timezone.now()

            # Планируем задачу через eta только в пределах безопасного
            # горизонта RabbitMQ;
            # более дальние отсрочки подхватит периодическая
            # check_stale_on_hold.
            if on_hold_until <= now:
                transaction.on_commit(
                    lambda: wake_up_incident_from_hold.delay(incident.id)
                )
            elif on_hold_until - now <= RABBITMQ_SAFE_ETA_THRESHOLD:
                transaction.on_commit(
                    lambda: wake_up_incident_from_hold.apply_async(
                        args=[incident.id],
                        eta=on_hold_until,
                    )
                )
            else:
                celery_logger.debug(
                    f'Инцидент {incident.id}: '
                    f'дата отсрочки ({on_hold_until}) превышает '
                    f'порог {RABBITMQ_SAFE_ETA_THRESHOLD}. '
                    'Обработает периодическая задача check_stale_on_hold.'
                )

        return redirect('incidents:incident_detail', incident_id=incident.id)

    return render(
        request,
        'incidents/on_hold/incident_on_hold.html',
        {
            'form': form,
            'incident': incident,
        },
    )
