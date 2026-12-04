from typing import Any, Dict, List, Optional, Tuple

from django.urls import reverse

from incidents.constants import STAGE_CATEGORY_BY_PREFIX
from incidents.models import Incident, IncidentStageTime


def get_incident_stage_summary(
    incident: Incident,
) -> Tuple[Dict[str, Optional[IncidentStageTime]], List[Dict[str, Any]]]:
    """
    Возвращает кортеж:
    1) Словарь {prefix: последний этап категории (включая незапущенные)}
    2) Список словарей для рендера панели ссылок на этапы с учётом
        регионального SLA.
    """
    all_stage_times = list(
        IncidentStageTime.objects
        .filter(incident=incident)
        .select_related(
            'incident',
            'incident__pole',
            'incident__pole__region',
            'stage',
            'stage__category',
            'author',
        )
        .prefetch_related('stage__region_sla')
        .order_by('-start_date', '-id')
    )

    phases_by_category: Dict[str, List[IncidentStageTime]] = {}
    for phase in all_stage_times:
        (
            phases_by_category
            .setdefault(phase.stage.category.name, []).append(phase)
        )

    latest_phase_by_prefix: Dict[str, Optional[IncidentStageTime]] = {}
    stage_panel_links: List[Dict[str, Any]] = []

    for prefix, category_name in STAGE_CATEGORY_BY_PREFIX.items():
        cat_phases = phases_by_category.get(category_name, [])

        latest_phase_by_prefix[prefix] = cat_phases[0] if cat_phases else None

        latest_started_phase = next(
            (p for p in cat_phases if p.start_date is not None),
            None,
        )

        stage_panel_links.append({
            'prefix': prefix,
            'category': category_name,
            'url': reverse(
                f'incidents:{prefix}_stage_times',
                kwargs={'incident_id': incident.pk, 'prefix': prefix},
            ),
            'latest_phase': latest_started_phase,
            'latest_phase_title': (
                latest_started_phase.stage.name
                if latest_started_phase
                else 'нет этапов'
            ),
        })

    return latest_phase_by_prefix, stage_panel_links
