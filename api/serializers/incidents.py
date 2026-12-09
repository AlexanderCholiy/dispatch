from datetime import date, datetime, timedelta

from rest_framework import serializers

from api.constants import API_DATE_FORMAT, PERCENT_ACCURACY
from api.utils import conversion_utc_datetime
from core.utils import timedelta_to_human_time
from incidents.constants import POWER_ISSUE_TYPES
from incidents.models import Incident
from ts.models import BaseStationOperator, Region, PilotProject
from users.models import Roles


class IncidentReportSerializer(serializers.ModelSerializer):
    base_station = serializers.CharField(
        source='base_station.bs_name', read_only=True
    )
    pole = serializers.CharField(source='pole.pole', read_only=True)
    incident_type = serializers.CharField(
        source='incident_type.name', read_only=True
    )
    incident_subtype = serializers.CharField(
        source='incident_subtype.name', read_only=True
    )
    rvr_priority = serializers.CharField(
        source='rvr_priority.name', read_only=True
    )
    region_ru = serializers.CharField(
        source='pole.region.region_ru', read_only=True
    )
    responsible_manager = serializers.CharField(
        source='pole.region.responsible_manager', read_only=True
    )
    infrastructure_company = serializers.CharField(
        source='pole.infrastructure_company', read_only=True
    )
    avr_names = serializers.CharField(
        source='pole.avr_contractor.contractor_name', read_only=True
    )
    is_vrt_dgu_expired = serializers.BooleanField(
        source='is_sla_dgu_expired',
        read_only=True
    )
    is_vrt_eks_expired = serializers.BooleanField(
        source='is_sla_eks_expired',
        read_only=True
    )
    address = serializers.CharField(
        source='pole.address',
        read_only=True
    )
    vols = serializers.CharField(source='vols.name', read_only=True)
    vols_contractor = serializers.CharField(
        source='vols_contractor.name', read_only=True
    )

    last_status = serializers.SerializerMethodField()
    avr_emails = serializers.SerializerMethodField()

    avr_start_datetime = serializers.SerializerMethodField()
    avr_end_datetime = serializers.SerializerMethodField()
    avr_deadline = serializers.SerializerMethodField()
    avr_duration = serializers.SerializerMethodField()

    rvr_start_datetime = serializers.SerializerMethodField()
    rvr_end_datetime = serializers.SerializerMethodField()
    rvr_deadline = serializers.SerializerMethodField()
    rvr_duration = serializers.SerializerMethodField()

    dgu_start_datetime = serializers.SerializerMethodField()
    dgu_end_datetime = serializers.SerializerMethodField()
    dgu_deadline = serializers.SerializerMethodField()
    dgu_duration = serializers.SerializerMethodField()

    eks_start_datetime = serializers.SerializerMethodField()
    eks_end_datetime = serializers.SerializerMethodField()
    eks_deadline = serializers.SerializerMethodField()
    eks_duration = serializers.SerializerMethodField()

    contract_sla_minutes = serializers.SerializerMethodField()
    contract_deadline = serializers.SerializerMethodField()

    incident_datetime = serializers.SerializerMethodField()
    incident_update_datetime = serializers.SerializerMethodField()
    incident_finish_datetime = serializers.SerializerMethodField()
    operator_group = serializers.SerializerMethodField()
    categories = serializers.SerializerMethodField()
    macroregion = serializers.SerializerMethodField()

    region_responsible_user_id = serializers.IntegerField()
    region_responsible_user_name = serializers.SerializerMethodField()

    responsible_user_id = serializers.IntegerField()
    responsible_user_name = serializers.SerializerMethodField()
    is_sla_dispatch_expired = serializers.SerializerMethodField()
    dispatch_sla_duration = serializers.SerializerMethodField()

    last_dispatch_comment_text = serializers.SerializerMethodField()
    last_dispatch_comment_datetime = serializers.SerializerMethodField()

    active_pilot_contractor = serializers.SerializerMethodField()

    class Meta:
        model = Incident
        fields = (
            'id',
            'code',
            'last_status',
            'incident_type',
            'incident_subtype',
            'rvr_priority',
            'categories',
            'incident_datetime',
            'incident_update_datetime',
            'incident_finish_datetime',

            'avr_start_datetime',
            'avr_end_datetime',
            'is_sla_avr_expired',
            'avr_deadline',
            'avr_duration',

            'avr_names',
            'avr_emails',

            'rvr_start_datetime',
            'rvr_end_datetime',
            'is_sla_rvr_expired',
            'rvr_deadline',
            'rvr_duration',

            'dgu_start_datetime',
            'dgu_end_datetime',
            'is_vrt_dgu_expired',
            'dgu_deadline',
            'dgu_duration',

            'eks_start_datetime',
            'eks_end_datetime',
            'is_vrt_eks_expired',
            'eks_deadline',
            'eks_duration',

            'pole',
            'infrastructure_company',
            'region_ru',
            'responsible_manager',
            'macroregion',
            'address',

            'base_station',
            'operator_group',
            'contract_sla_minutes',
            'contract_deadline',

            'vols',
            'vols_contractor',

            'region_responsible_user_id',
            'region_responsible_user_name',

            'responsible_user_id',
            'responsible_user_name',
            'is_sla_dispatch_expired',
            'dispatch_sla_duration',

            'last_dispatch_comment_text',
            'last_dispatch_comment_datetime',

            'active_pilot_contractor',
        )

    def get_last_status(self, obj: Incident):
        if (
            not hasattr(obj, 'prefetched_statuses')
            or not obj.prefetched_statuses
        ):
            return
        return obj.prefetched_statuses[-1].status.name

    def get_avr_start_datetime(self, obj: Incident):
        if not obj.avr_start_date:
            return
        return conversion_utc_datetime(obj.avr_start_date, False, True)

    def get_avr_end_datetime(self, obj: Incident):
        if not obj.avr_end_date:
            return
        return conversion_utc_datetime(obj.avr_end_date, False, True)

    def get_rvr_start_datetime(self, obj: Incident):
        if not obj.rvr_start_date:
            return
        return conversion_utc_datetime(obj.rvr_start_date, False, True)

    def get_rvr_end_datetime(self, obj: Incident):
        if not obj.rvr_end_date:
            return
        return conversion_utc_datetime(obj.rvr_end_date, False, True)

    def get_dgu_start_datetime(self, obj: Incident):
        if not obj.dgu_start_date:
            return
        return conversion_utc_datetime(obj.dgu_start_date, False, True)

    def get_eks_start_datetime(self, obj: Incident):
        if not obj.eks_start_date:
            return
        return conversion_utc_datetime(obj.eks_start_date, False, True)

    def get_avr_duration(self, obj: Incident):
        return obj.avr_duration_val_label

    def get_rvr_duration(self, obj: Incident):
        return obj.rvr_duration_val_label

    def get_dgu_duration(self, obj: Incident):
        return obj.dgu_duration_val_label

    def get_eks_duration(self, obj: Incident):
        return obj.eks_duration_val_label

    def get_dgu_end_datetime(self, obj: Incident):
        if not obj.dgu_end_date:
            return
        return conversion_utc_datetime(obj.dgu_end_date, False, True)

    def get_eks_end_datetime(self, obj: Incident):
        if not obj.eks_end_date:
            return
        return conversion_utc_datetime(obj.eks_end_date, False, True)

    def get_avr_emails(self, obj: Incident):
        if not obj.pole or not obj.pole.avr_contractor:
            return None

        emails = [
            pce.email.email
            for pce in obj.pole.pole_emails.all()
            if pce.contractor_id == obj.pole.avr_contractor_id
        ]
        return ', '.join(sorted(set(emails))) if emails else None

    def _operator_contracts(self, obj: Incident):
        """
        Упорядоченный список (label, sla) по БС инцидента.

        label — группа операторов, а если группа не задана — имя оператора.
        Порядок один и тот же для operator_group и contract_sla_minutes:
        сортировка по label.

        Возвращает список пар; кэшируется на объекте, чтобы методы
        сериализатора не пересобирали список повторно.
        """
        cached = getattr(obj, '_operator_contracts_cache', None)
        if cached is not None:
            return cached

        if not obj.base_station:
            obj._operator_contracts_cache = []
            return []

        operators: dict[int, BaseStationOperator] = {
            op.id: op for op in obj.base_station.operator.all()
        }

        pairs: list[tuple[str, int | None]] = []
        for contract in obj.base_station.operator_contracts.all():
            operator = operators.get(contract.operator_id)
            if operator is None:
                # оператор отвязан от БС — договор не учитываем
                continue

            label = operator.operator_group or operator.operator_name
            pairs.append((label, contract.sla_contract_deadline))

        pairs.sort(key=lambda item: item[0])

        obj._operator_contracts_cache = pairs
        return pairs

    def get_operator_group(self, obj: Incident):
        labels = [
            label for label, _ in self._operator_contracts(obj)
        ]
        return ', '.join(labels) or None

    def get_contract_sla_minutes(self, obj: Incident):
        pairs = self._operator_contracts(obj)
        if not pairs:
            return None

        return ', '.join(
            str(sla) if sla is not None else '-'
            for _, sla in pairs
        )

    def get_contract_deadline(self, obj: Incident):
        slas = [
            sla for _, sla in self._operator_contracts(obj)
            if sla is not None
        ]

        if not slas or not obj.incident_date:
            return None

        end_date = obj.incident_date + timedelta(minutes=min(slas))
        return conversion_utc_datetime(end_date, False, True)

    def get_avr_deadline(self, obj: Incident):
        deadline = obj.sla_avr_deadline
        return conversion_utc_datetime(
            deadline, False, True
        ) if deadline else None

    def get_rvr_deadline(self, obj: Incident):
        deadline = obj.sla_rvr_deadline
        return conversion_utc_datetime(
            deadline, False, True
        ) if deadline else None

    def get_dgu_deadline(self, obj: Incident):
        deadline = obj.sla_dgu_deadline
        return conversion_utc_datetime(
            deadline, False, True
        ) if deadline else None

    def get_eks_deadline(self, obj: Incident):
        deadline = obj.sla_eks_deadline
        return conversion_utc_datetime(
            deadline, False, True
        ) if deadline else None

    def get_incident_datetime(self, obj: Incident):
        return conversion_utc_datetime(obj.incident_date, False, True)

    def get_incident_update_datetime(self, obj: Incident):
        return conversion_utc_datetime(obj.update_date, False, True)

    def get_incident_finish_datetime(self, obj: Incident):
        if not obj.incident_finish_date:
            return
        return conversion_utc_datetime(obj.incident_finish_date, False, True)

    def get_categories(self, obj: Incident):
        categories = obj.categories.all()
        if categories:
            return ', '.join(set(
                [cat.name for cat in categories]
            ))
        return

    def get_macroregion(self, obj: Incident):
        if (
            not obj.pole
            or not obj.pole.region
            or not obj.pole.region.macroregion
        ):
            return None
        return obj.pole.region.macroregion.name

    def get_responsible_user_name(self, obj: Incident):
        return str(obj.responsible_user) if obj.responsible_user else None

    def get_region_responsible_user_name(self, obj: Incident):
        return (
            str(obj.region_responsible_user)
            if obj.region_responsible_user else None
        )

    def get_dispatch_sla_duration(self, obj: Incident):
        return (
            timedelta_to_human_time(obj.dispatch_duration)
            if obj.dispatch_duration else None
        )

    def get_is_sla_dispatch_expired(self, obj: Incident):
        return not obj.dispatch_sla_ok

    def get_last_dispatch_comment_datetime(self, obj: Incident):
        comments = obj.last_dispatch_comments

        if not comments:
            return None

        latest_comment = comments[0]
        return conversion_utc_datetime(latest_comment.created_at, False, True)

    def get_last_dispatch_comment_text(self, obj: Incident):
        comments = obj.last_dispatch_comments

        if not comments:
            return None

        text = comments[0].content

        if text:
            text = text.replace('\n', ' ').replace('\r', '')

        return text

    def _get_active_pilot(self, obj: Incident) -> PilotProject | None:
        if not obj.pole:
            return None
        active_pilots = getattr(obj.pole, 'active_pilots', None)

        return active_pilots[0] if active_pilots else None

    def get_active_pilot_contractor(self, obj: Incident):
        pilot = self._get_active_pilot(obj)
        return pilot.contractor.contractor_name if pilot else None


class StatisticReportSerializer(serializers.ModelSerializer):
    macroregion = serializers.CharField(source='name', read_only=True)

    total_closed_incidents = serializers.IntegerField(read_only=True)
    total_open_incidents = serializers.IntegerField(read_only=True)
    active_contractor_incidents = serializers.IntegerField(read_only=True)

    sla_avr_expired_count = serializers.IntegerField(read_only=True)
    sla_rvr_expired_count = serializers.IntegerField(read_only=True)
    sla_dgu_expired_count = serializers.IntegerField(read_only=True)
    sla_eks_expired_count = serializers.IntegerField(read_only=True)

    sla_avr_closed_on_time_count = serializers.IntegerField(read_only=True)
    sla_rvr_closed_on_time_count = serializers.IntegerField(read_only=True)
    sla_dgu_closed_on_time_count = serializers.IntegerField(read_only=True)
    sla_eks_closed_on_time_count = serializers.IntegerField(read_only=True)

    sla_avr_waiting_count = serializers.IntegerField(read_only=True)
    sla_rvr_waiting_count = serializers.IntegerField(read_only=True)
    sla_dgu_waiting_count = serializers.IntegerField(read_only=True)
    sla_eks_waiting_count = serializers.IntegerField(read_only=True)

    sla_avr_in_progress_count = serializers.IntegerField(read_only=True)
    sla_rvr_in_progress_count = serializers.IntegerField(read_only=True)
    sla_dgu_in_progress_count = serializers.IntegerField(read_only=True)
    sla_eks_in_progress_count = serializers.IntegerField(read_only=True)

    open_incidents_with_power_issue = serializers.IntegerField(read_only=True)
    closed_incidents_with_power_issue = serializers.IntegerField(
        read_only=True
    )

    is_power_issue_type = serializers.IntegerField(read_only=True)
    is_ams_issue_type = serializers.IntegerField(read_only=True)
    is_goverment_request_issue_type = serializers.IntegerField(read_only=True)
    is_vols_issue_type = serializers.IntegerField(read_only=True)
    is_object_destruction_issue_type = serializers.IntegerField(read_only=True)
    is_object_access_issue_type = serializers.IntegerField(read_only=True)

    has_avr_category = serializers.IntegerField(read_only=True)
    has_rvr_category = serializers.IntegerField(read_only=True)
    has_dgu_category = serializers.IntegerField(read_only=True)
    has_eks_category = serializers.IntegerField(read_only=True)

    total_incidents = serializers.SerializerMethodField()
    daily_incidents = serializers.SerializerMethodField()
    hourly_incidents = serializers.SerializerMethodField()

    incident_subtype_stats = serializers.SerializerMethodField()

    class Meta:
        model = Incident
        fields = (
            'macroregion',
            # Общее количество:
            'total_incidents',
            'total_closed_incidents',
            'total_open_incidents',
            'active_contractor_incidents',
            'open_incidents_with_power_issue',
            'closed_incidents_with_power_issue',
            # SLA АВР:
            'sla_avr_expired_count',
            'sla_avr_closed_on_time_count',
            'sla_avr_waiting_count',
            'sla_avr_in_progress_count',
            # SLA РВР:
            'sla_rvr_expired_count',
            'sla_rvr_closed_on_time_count',
            'sla_rvr_waiting_count',
            'sla_rvr_in_progress_count',
            # SLA ДГУ:
            'sla_dgu_expired_count',
            'sla_dgu_closed_on_time_count',
            'sla_dgu_waiting_count',
            'sla_dgu_in_progress_count',
            # SLA ДГУ:
            'sla_eks_expired_count',
            'sla_eks_closed_on_time_count',
            'sla_eks_waiting_count',
            'sla_eks_in_progress_count',
            # Типы инцидентов:
            'is_power_issue_type',
            'is_ams_issue_type',
            'is_goverment_request_issue_type',
            'is_vols_issue_type',
            'is_object_destruction_issue_type',
            'is_object_access_issue_type',
            # Категории инцидентов:
            'has_avr_category',
            'has_rvr_category',
            'has_dgu_category',
            'has_eks_category',
            # Подкатегории инцидентов:
            'incident_subtype_stats',
            # Динамика по дням и часам:
            'daily_incidents',
            'hourly_incidents',
        )

    def get_total_incidents(self, obj: Region):
        total_closed_incidents = getattr(obj, 'total_closed_incidents', 0)
        total_open_incidents = getattr(obj, 'total_open_incidents', 0)
        return total_closed_incidents + total_open_incidents

    def get_daily_incidents(self, obj: Region):
        """
        Возвращает daily_incidents в виде отсортированного словаря с датами.
        """
        daily = getattr(obj, 'daily_incidents', {})

        sorted_daily = {
            day.strftime(API_DATE_FORMAT)
            if isinstance(day, (date, datetime)) else str(day): count
            for day, count in sorted(daily.items())
        }

        return sorted_daily

    def get_hourly_incidents(self, obj: Region):
        """
        Возвращает hourly_incidents в виде отсортированного словаря с часами.
        """
        hours = getattr(obj, 'hourly_incidents', {})

        # сортируем по ключу (часу)
        sorted_hours = {
            str(hour): count
            for hour, count in sorted(hours.items())
        }

        return sorted_hours

    def get_incident_subtype_stats(self, obj: Region):
        """
        Возвращает подкатегории инцидентов, сгруппированные по основным типам.
        Для POWER_ISSUE_TYPES объединяет их в одну категорию
        "Аварии по питанию".
        """
        raw_stats: dict[str, dict[str | None, int]] = getattr(
            obj, 'incident_subtype_stats', {}
        )
        result: dict[str, dict[str | None, int]] = {}

        power_bucket: dict[str | None, int] = {}

        for type_name, subtypes in raw_stats.items():
            if type_name in POWER_ISSUE_TYPES:
                for sub_name, count in subtypes.items():
                    power_bucket[sub_name] = (
                        power_bucket.get(sub_name, 0) + count
                    )
            else:
                result[type_name] = subtypes

        if power_bucket:
            result['Аварии по питанию'] = power_bucket

        return result


class ContractorMacroregionStatSerializer(serializers.Serializer):
    macroregion = serializers.CharField()
    total_incidents = serializers.IntegerField()
    sla_expired_count = serializers.IntegerField()
    sla_closed_on_time_count = serializers.IntegerField()
    sla_waiting_count = serializers.IntegerField()
    sla_in_progress_count = serializers.IntegerField()


class ContractorStatSerializer(serializers.Serializer):
    contractor_name = serializers.CharField()
    total_open_avr_incidents = serializers.IntegerField()
    total_closed_avr_incidents = serializers.IntegerField()
    total_incidents_for_sla = serializers.IntegerField()
    sla_on_time_count = serializers.IntegerField()
    on_time_percentage = serializers.SerializerMethodField()
    macroregions = ContractorMacroregionStatSerializer(many=True)

    def get_on_time_percentage(self, obj):
        value = obj.get('on_time_percentage', 0)
        value = round(value, PERCENT_ACCURACY)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value


class DispatchStatSerializer(serializers.Serializer):
    responsible_user_id = serializers.IntegerField()
    responsible_user_name = serializers.SerializerMethodField()

    total = serializers.IntegerField()

    open_incidents = serializers.IntegerField()
    closed_incidents = serializers.IntegerField()

    sla_ok = serializers.IntegerField()
    sla_failed = serializers.IntegerField()

    open_sla_ok = serializers.IntegerField()
    open_sla_failed = serializers.IntegerField()

    closed_sla_ok = serializers.IntegerField()
    closed_sla_failed = serializers.IntegerField()

    sla_percent = serializers.SerializerMethodField()
    open_sla_percent = serializers.SerializerMethodField()
    closed_sla_percent = serializers.SerializerMethodField()

    def _format_percent(self, value):
        value = round(value, PERCENT_ACCURACY)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    def get_sla_percent(self, obj):
        return self._format_percent(obj.get('sla_percent', 0))

    def get_open_sla_percent(self, obj):
        return self._format_percent(obj.get('open_sla_percent', 0))

    def get_closed_sla_percent(self, obj):
        return self._format_percent(obj.get('closed_sla_percent', 0))

    def get_responsible_user_name(self, obj):
        user_id = obj.get('responsible_user_id')
        if not user_id:
            return None

        first = (obj.get('responsible_user__first_name') or '').strip()
        last = (obj.get('responsible_user__last_name') or '').strip()
        full_name = f'{first} {last}'.strip()

        if full_name:
            return full_name

        role_value = obj.get('responsible_user__role')
        try:
            role_label = (
                Roles(role_value).label if role_value else 'Пользователь'
            )
        except ValueError:
            role_label = 'Пользователь'

        return f'{role_label} (ID: {user_id})'
