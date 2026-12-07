import copy
import os
from datetime import datetime
from typing import Optional
from datetime import timedelta

from dal import autocomplete
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import F, Prefetch, Q, QuerySet
from django.forms import inlineformset_factory
from django.utils import timezone

from core.services.formatters import format_timedelta_readable
from emails.constants import (
    ALLOWED_EXTENSIONS,
    ALLOWED_MIME_PREFIXES,
    MAX_EMAIL_LEN,
    MAX_EMAIL_SUBJECT_LEN,
    MAX_SEND_ATTACHMENT_SIZE,
)
from emails.models import EmailMessage, EmailReference
from incidents.services.get_incident_auto_close_ttl import (
    get_incident_auto_close_ttl,
)
from incidents.services.get_incident_categories import get_incident_categories
from incidents.services.get_incident_type import get_incident_type_map
from incidents.services.get_rvr_priority import get_rvr_priority_map
from incidents.services.log_incident_changes import log_incident_changes
from incidents.services.normalize_datetime_to_minute import is_data_changed
from incidents.validators import validate_stage_dates_against_incident_dates
from ts.models import VolsContractor
from users.models import Roles, User

from .constants import (
    AVR_CATEGORY,
    DEFAULT_STATUS_NAME,
    DGU_CATEGORY,
    EKS_CATEGORY,
    FINISHED_STATUS_NAMES,
    MAX_CODE_LEN,
    MAX_FUTURE_END_DELTA,
    MAX_STAGE_TIMES_PER_FORM,
    NOTIFIED_CONTRACTOR_STATUS_NAME,
    NOTIFIED_OP_END_STATUS_NAME,
    RVR_CATEGORY,
    STAGE_CATEGORY_BY_PREFIX,
    STATUSES_FOR_AUTOCLOSE,
    ON_HOLD_STATUS_NAME,
)
from .models import (
    Incident,
    IncidentCategory,
    IncidentLink,
    IncidentLinkType,
    IncidentStage,
    IncidentStageTime,
    IncidentStatus,
    IncidentStatusHistory,
    IncidentSubType,
    IncidentType,
    RVRPriority,
    TypeSubTypeRelation,
)
from .services.notify_responsible_user_on_reassign import (
    notify_responsible_user_on_reassign
)
from .utils import EmailNode, IncidentManager


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            result = [single_file_clean(d, initial) for d in data]
        else:
            result = [single_file_clean(data, initial)]

        total_size = 0

        for f in result:
            if not f:
                continue

            if f.size > MAX_SEND_ATTACHMENT_SIZE:
                limit_mb = MAX_SEND_ATTACHMENT_SIZE / (1024 * 1024)
                current_mb = round(f.size / (1024 * 1024), 2)
                raise ValidationError(
                    f'Файл "{f.name}" слишком большой ({current_mb} МБ). '
                    f'Максимальный размер одного файла: {int(limit_mb)} МБ.'
                )

            total_size += f.size

            ext = os.path.splitext(f.name)[1].lower()

            if not ext:
                raise ValidationError(
                    f'Файл "{f.name}" не имеет расширения. '
                    'Загрузка файлов без расширения запрещена.'
                )

            if ext not in ALLOWED_EXTENSIONS:
                raise ValidationError(
                    f'Формат {ext} для файла "{f.name}" не поддерживается.'
                )

            file_mime = f.content_type
            is_mime_valid = any(
                file_mime == allowed
                or (allowed.endswith('/') and file_mime.startswith(allowed))
                for allowed in ALLOWED_MIME_PREFIXES
            )

            if not is_mime_valid:
                raise ValidationError(
                    f'Тип файла "{f.name}" ({file_mime}) не разрешен.'
                )

        if total_size > MAX_SEND_ATTACHMENT_SIZE:
            total_mb = round(total_size / (1024 * 1024), 1)
            limit_total_mb = MAX_SEND_ATTACHMENT_SIZE / (1024 * 1024)
            raise ValidationError(
                f'Общий объем вложений ({total_mb} МБ) превышает лимит '
                f'{int(limit_total_mb)} МБ.'
            )

        return result


class MoveEmailsForm(forms.Form):
    target_incident_code = forms.CharField(
        max_length=MAX_CODE_LEN,
        strip=True,
        label='Код инцидента',
    )
    email_ids = forms.JSONField()

    def __init__(
        self,
        email_tree: list[EmailNode],
        current_incident: Incident,
        *args, **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.email_tree = email_tree
        self.current_incident = current_incident

    def clean_email_ids(self):
        email_ids_groups: list[list[int]] = self.cleaned_data['email_ids']

        if not isinstance(email_ids_groups, list):
            raise ValidationError('email_ids должен быть списком.')

        for group in email_ids_groups:
            if not isinstance(group, list):
                raise ValidationError('Каждая группа должна быть списком.')
            if not all(isinstance(i, int) for i in group):
                raise ValidationError(
                    'Все ID писем должны быть целыми числами.'
                )

        branch_ids: list[set[int]] = [
            set(root['branch_ids']) for root in self.email_tree
        ]
        for group in email_ids_groups:
            if not any(set(group) <= b_set for b_set in branch_ids):
                raise ValidationError(
                    f'Цепочка {group} некорректна. '
                    f'Возможно, данные были изменены. Проверьте историю '
                    f'инцидента {self.current_incident}.'
                )

        return email_ids_groups

    def clean_target_incident_code(self):
        code = self.cleaned_data['target_incident_code']
        if not code:
            raise ValidationError('Укажите код целевого инцидента.')

        incident = Incident.objects.filter(code=code).first()
        if not incident:
            raise ValidationError(f'Инцидент с кодом "{code}" не найден.')

        if self.current_incident and incident.pk == self.current_incident.pk:
            raise ValidationError(
                'Нельзя указать текущий инцидент в качестве целевого.'
            )

        return incident


class ConfirmMoveEmailsForm(forms.Form):
    source_incident_id = forms.IntegerField(widget=forms.HiddenInput())
    target_incident_code = forms.CharField(
        max_length=MAX_CODE_LEN,
        strip=True,
        label='Целевой инцидент',
        widget=forms.HiddenInput(),
    )
    email_ids = forms.JSONField(widget=forms.HiddenInput())

    def clean_source_incident_id(self):
        source_id = self.cleaned_data['source_incident_id']
        incident = Incident.objects.filter(pk=source_id).first()
        if not incident:
            raise ValidationError('Исходный инцидент не найден.')
        return incident

    def clean_target_incident_code(self):
        code = self.cleaned_data['target_incident_code']
        incident = Incident.objects.filter(code=code).first()
        if not incident:
            raise ValidationError(f'Инцидент с кодом "{code}" не найден.')
        return incident

    def clean_email_ids(self):
        email_ids_groups = self.cleaned_data['email_ids']

        if not isinstance(email_ids_groups, list):
            raise ValidationError('email_ids должен быть списком.')

        for group in email_ids_groups:
            if not isinstance(group, list):
                raise ValidationError('Каждая группа должна быть списком.')
            if not all(isinstance(i, int) for i in group):
                raise ValidationError(
                    'Все ID писем должны быть целыми числами.'
                )

        source_incident = self.cleaned_data.get('source_incident_id')
        if not source_incident:
            raise ValidationError('Исходный инцидент не найден.')

        emails = (
            EmailMessage.objects.filter(email_incident=source_incident)
            .select_related('folder')
            .prefetch_related(
                Prefetch(
                    'email_references',
                    queryset=(
                        EmailReference.objects
                        .select_related('email_msg')
                        .order_by('id')
                    )
                ),
                'email_attachments',
                'email_intext_attachments',
                'email_msg_to',
                'email_msg_cc',
            )
            .order_by('-email_date', 'is_first_email')
        )

        source_email_tree = IncidentManager().build_email_tree(emails)
        branch_ids = [set(root['branch_ids']) for root in source_email_tree]

        for group in email_ids_groups:
            if not any(set(group) <= b_set for b_set in branch_ids):
                raise ValidationError(
                    f'Цепочка писем {group} больше не связана с исходным '
                    'инцидентом. '
                    f'Возможно, данные были изменены. Проверьте историю '
                    f'инцидента {source_incident}.'
                )

        return email_ids_groups


class IncidentForm(forms.ModelForm):
    auto_close = forms.BooleanField(
        required=False,
        label='Автоматически закрыть инцидент через 12 ч.',
        widget=forms.CheckboxInput(attrs={
            'class': 'form-check-input-v2',
            'id': 'id_auto_close'
        })
    )
    new_status = forms.ModelChoiceField(
        queryset=IncidentStatus.objects.none(),
        required=False,
        label='Статус'
    )
    responsible_user = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        label='Диспетчер',
        empty_label='Не назначен'
    )
    region_responsible_user = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        label='Ответственный',
        empty_label='Не назначен'
    )

    class Meta:
        model = Incident
        fields = (
            'was_read',
            'new_status',
            'pole',
            'base_station',
            'vols',
            'vols_contractor',
            'categories',
            'responsible_user',
            'region_responsible_user',
            'incident_type',
            'incident_subtype',
            'rvr_priority',
            'avr_start_date',
            'avr_end_date',
            'rvr_start_date',
            'rvr_end_date',
            'dgu_start_date',
            'dgu_end_date',
            'eks_start_date',
            'eks_end_date',
            'auto_close',
        )
        labels = {
            'pole': 'Опора',
            'base_station': 'Базовая станция',
            'vols': 'ВОЛС',
            'vols_contractor': 'Подрядчик по  ВОЛС',
            'responsible_user': 'Диспетчер',
            'region_responsible_user': 'Ответственный',
            'incident_type': 'Тип инцидента',
            'incident_subtype': 'Подтип инцидента',
            'rvr_priority': 'Приоритет РВР',
            'statuses': 'Статус',
            'categories': 'Категории инцидента',
            'avr_start_date': 'Передача на АВР',
            'avr_end_date': 'Закрытие АВР',
            'rvr_start_date': 'Передача на РВР',
            'rvr_end_date': 'Закрытие РВР',
            'dgu_start_date': 'Передача на ДГУ',
            'dgu_end_date': 'Закрытие ДГУ',
            'eks_start_date': 'Передача на ЭКС',
            'eks_end_date': 'Закрытие ЭКС',
            'auto_close': 'Автоматическое закрытие',
        }
        help_texts = {
            'avr_start_date': (
                'Дата и время уведомления подрядчика об '
                'аварийно-восстановительных работах'
            ),
            'avr_end_date': (
                'Дата и время завершения аварийно-восстановительных работ'
            ),
            'rvr_start_date': (
                'Дата и время уведомления подрядчика о '
                'ремонтно-восстановительных работах'
            ),
            'rvr_end_date': (
                'Дата и время завершения ремонтно-восстановительных работ'
            ),
            'dgu_start_date': (
                'Дата и время начала подачи электроэнергии от ДГУ'
            ),
            'dgu_end_date': (
                'Дата и время завершения подачи электроэнергии от ДГУ'
            ),
            'eks_start_date': (
                'Дата и время начала эксплутационных работ'
            ),
            'eks_end_date': (
                'Дата и время завершения эксплутационных работ'
            ),
        }
        widgets = {
            'was_read': forms.Select(
                choices=(
                    (False, 'Не прочитано'),
                    (True, 'Прочитано'),
                ),
                attrs={'class': 'select'}
            ),
            'pole': autocomplete.ModelSelect2(
                url='ts:pole_autocomplete',
                attrs={
                    'data-placeholder': 'Не выбрано',
                    'data-minimum-input-length': '1',
                    'data-ajax--cache': 'true',
                    'data-ajax--delay': '1000',
                }
            ),
            'base_station': autocomplete.ModelSelect2(
                url='ts:bs_autocomplete',
                forward=['pole'],
                attrs={
                    'data-placeholder': 'Не выбрано',
                    'data-minimum-input-length': '1',
                    'data-ajax--cache': 'true',
                    'data-ajax--delay': '1000',
                },
            ),
            'vols': autocomplete.ModelSelect2(
                url='ts:vols_autocomplete',
                forward=['base_station'],
                attrs={
                    'data-placeholder': 'Не выбрано',
                    'data-minimum-input-length': '1',
                    'data-ajax--cache': 'true',
                    'data-ajax--delay': '1000',
                },
            ),
            'avr_start_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'avr_end_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'rvr_start_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'rvr_end_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'dgu_start_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'dgu_end_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'eks_start_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'eks_end_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
        }

    def __init__(
        self,
        allowed_statuses: QuerySet[IncidentStatus],
        can_edit: bool = False,
        can_edit_region_responsible: bool = False,
        author: Optional[User] = None,
        *args,
        **kwargs
    ):
        self.can_edit = can_edit
        self.can_edit_region_responsible = can_edit_region_responsible
        self.author = author
        self.request = kwargs.pop('request', None)

        super().__init__(*args, **kwargs)

        if self.instance.pk:
            self._old_instance = copy.deepcopy(self.instance)
            self._old_categories_names = set(
                c.name for c in self._old_instance.categories.all()
            )
        else:
            self._old_instance = None
            self._old_categories_names = set()

        # if self.instance.is_incident_finish:
        #     self.fields['auto_close'].disabled = True

        if self.instance.auto_close_date:
            self.fields['auto_close'].initial = True

        # Значение по умолчанию для категории и статуса:
        if not self.instance.pk and not self.data:
            avr_category, _ = (
                IncidentCategory.objects.get_or_create(name=AVR_CATEGORY)
            )
            self.fields['categories'].initial = [avr_category]

        for field_name in [
            'avr_start_date', 'avr_end_date',
            'rvr_start_date', 'rvr_end_date',
            'dgu_start_date', 'dgu_end_date',
            'eks_start_date', 'eks_end_date',
        ]:
            field = self.fields[field_name]
            if field:
                value: Optional[datetime] = getattr(self.instance, field_name)
                if value:
                    local_value = timezone.localtime(value).replace(
                        tzinfo=None
                    )
                    field.initial = local_value.strftime('%Y-%m-%dT%H:%M')

        if (
            self.data.get('categories')
            and isinstance(self.data['categories'], str)
        ):
            self.data = self.data.copy()
            self.data.setlist('categories', self.data['categories'].split(','))

        if not can_edit:
            for field in self.fields.values():
                field.disabled = True

        if can_edit_region_responsible:
            self.fields['region_responsible_user'].disabled = False

        self.fields['pole'].widget.attrs['title'] = ''
        self.fields['base_station'].widget.attrs['title'] = ''
        self.fields['vols'].widget.attrs['title'] = ''

        now = timezone.localtime()
        weekday = now.weekday()
        current_time = now.time()

        days = [
            'monday',
            'tuesday',
            'wednesday',
            'thursday',
            'friday',
            'saturday',
            'sunday',
        ]
        current_day_field = days[weekday]
        day_filter = {f'work_schedule__{current_day_field}': True}

        users_qs = User.objects.filter(
            is_active=True,
            role__in=(Roles.DISPATCH, Roles.INTERN),
            work_schedule__isnull=False,
            **day_filter
        ).filter(
            Q(
                work_schedule__start_time__lte=current_time,
                work_schedule__end_time__gte=current_time,
            )
            | Q(work_schedule__start_time=F('work_schedule__end_time'))
        ).select_related('work_schedule')

        if self.instance.responsible_user:
            users_qs = users_qs | User.objects.filter(
                pk=self.instance.responsible_user.pk
            )

        self.fields['responsible_user'].queryset = (
            users_qs.distinct().order_by('first_name', 'last_name', 'id')
        )

        region_filter = Q(is_active=True, is_incident_responsible=True)

        pole = self.instance.pole
        if pole and pole.region:
            region_filter &= Q(incident_regions__id=pole.region_id)

        if self.instance.region_responsible_user:
            region_filter |= Q(pk=self.instance.region_responsible_user.pk)

        self.fields['region_responsible_user'].queryset = (
            User.objects
            .filter(region_filter)
            .distinct()
            .order_by('first_name', 'last_name', 'id')
        )

        min_date = min(
            self.instance.insert_date or now,
            self.instance.incident_date or now
        )
        max_date = now + MAX_FUTURE_END_DELTA

        for field_name in [
            'avr_start_date', 'avr_end_date',
            'rvr_start_date', 'rvr_end_date',
            'dgu_start_date', 'dgu_end_date',
            'eks_start_date', 'eks_end_date',
        ]:
            field = self.fields.get(field_name)

            if field:
                field.widget.attrs['min'] = min_date.strftime('%Y-%m-%dT%H:%M')
                field.widget.attrs['max'] = max_date.strftime('%Y-%m-%dT%H:%M')

        if self.instance.pk:
            last_status = (
                self.instance.prefetched_status_history[0]
                if self.instance.prefetched_status_history else None
            )
            last_status = last_status.status if last_status else None
        else:
            last_status = None

        self.fields['new_status'].queryset = allowed_statuses
        self.fields['new_status'].initial = last_status
        self.fields['new_status'].empty_label = None

        self.fields['new_status'].label_from_instance = lambda obj: obj.name

        # Для нового объекта ставим статус по умолчанию:
        if not self.instance.pk:
            default_status, _ = (
                IncidentStatus.objects.get_or_create(name=DEFAULT_STATUS_NAME)
            )
            self.fields['new_status'].initial = default_status
        else:
            self.fields['new_status'].initial = last_status

        self.status_classes = {
            s.pk: s.status_type.css_class for s in allowed_statuses
        }

        incident_type = self.instance.incident_type
        if incident_type and not self.instance.is_incident_finish:
            self.fields['incident_subtype'].queryset = (
                IncidentSubType.objects.filter(
                    type_subtype_links__incident_type=incident_type
                ).distinct().order_by('name')
            )
        else:
            self.fields['incident_subtype'].queryset = (
                IncidentSubType.objects.all().order_by('name')
            )

        self.fields['vols_contractor'].empty_label = 'Не назначен'
        self.fields['vols_contractor'].queryset = (
            VolsContractor.objects
            .filter(is_avr_contractor=True)
            .order_by('name')
        )

        self.fields['responsible_user'].empty_label = 'Не назначен'
        self.fields['incident_type'].empty_label = 'Не выбрано'
        self.fields['incident_subtype'].empty_label = 'Не выбрано'
        self.fields['rvr_priority'].empty_label = 'Не выбрано'

        # Под кеш в шаблоне:
        self.statuses_list = list(allowed_statuses)
        self.categories_map = get_incident_categories()
        self.responsible_users_list = list(
            self.fields['responsible_user'].queryset
        )
        self.region_responsible_user_list = list(
            self.fields['region_responsible_user'].queryset
        )
        self.incident_types_map = get_incident_type_map()
        self.incident_subtypes_list = list(
            self.fields['incident_subtype'].queryset
        )
        self.rvr_priorities_map = get_rvr_priority_map()

        self._auto_close_ttl = get_incident_auto_close_ttl(self.instance)
        self.auto_close_human_ttl = format_timedelta_readable(
            self._auto_close_ttl
        )

        # --- Подрядчик ВОЛС: автоподстановка из Vols.contractor ---
        self.vols_contractor_obj = None

        if self.instance.pk:
            # Инцидент сохранён: если vols есть, а подрядчика нет — подставляем
            if self.instance.vols_id and not self.instance.vols_contractor_id:
                self.vols_contractor_obj = self.instance.vols.contractor
            else:
                self.vols_contractor_obj = self.instance.vols_contractor

        # Если POST — берём выбранного подрядчика из данных формы,
        # чтобы шаблон показывал актуальное состояние после сабмита
        if self.data and 'vols_contractor' in self.data:
            selected_pk = self.data.get('vols_contractor')
            if selected_pk:
                self.vols_contractor_obj = (
                    VolsContractor.objects
                    .prefetch_related('email')
                    .filter(pk=selected_pk)
                    .first()
                )
            else:
                self.vols_contractor_obj = None

        # Кеш email-ов для шаблона, чтобы не дёргать M2M на каждый рендер
        if self.vols_contractor_obj:
            self.vols_contractor_obj.emails_list = list(
                self.vols_contractor_obj.email.values_list('email', flat=True)
            )

    def clean(self):
        cleaned_data = super().clean()

        pole = cleaned_data.get('pole')
        bs = cleaned_data.get('base_station')
        vols = cleaned_data.get('vols')

        if bs:
            if not pole and bs.pole:
                cleaned_data['pole'] = bs.pole
                pole = bs.pole

            if pole and bs.pole and pole != bs.pole:
                self.add_error(
                    'base_station',
                    'БС не соответствует выбранной опоре'
                )
                self.add_error(
                    'pole',
                    'Опора не соответствует выбранной БС'
                )

        if vols and bs:
            if not vols.base_stations.filter(pk=bs.pk).exists():
                self.add_error(
                    'vols',
                    'ВОЛС не соответствует выбранной БС'
                )
                self.add_error(
                    'base_station',
                    'БС не соответствует выбранной ВОЛС'
                )
        elif vols and pole:
            if not vols.base_stations.filter(pole=pole).exists():
                self.add_error(
                    'vols',
                    'ВОЛС не соответствует выбранной опоре'
                )
                self.add_error(
                    'pole',
                    'Опора не соответствует выбранной ВОЛС'
                )

        date_pairs = [
            ('avr_start_date', 'avr_end_date'),
            ('rvr_start_date', 'rvr_end_date'),
            ('dgu_start_date', 'dgu_end_date'),
            ('eks_start_date', 'eks_end_date'),
        ]

        for start_field, end_field in date_pairs:
            new_start = cleaned_data.get(start_field)
            new_end = cleaned_data.get(end_field)

            old_start = getattr(self.instance, start_field)
            old_end = getattr(self.instance, end_field)

            if new_end and not new_start:
                self.add_error(
                    start_field,
                    (
                        'Дата передачи в работу обязательна при заполненной '
                        'дате завершения'
                    )
                )

            # Фронтенд передает даты с точностью до минуты:
            if not is_data_changed(old_start, new_start):
                cleaned_data[start_field] = old_start

            if not is_data_changed(old_start, new_end):
                cleaned_data[end_field] = old_end

        new_status: Optional[IncidentStatus] = cleaned_data.get('new_status')
        if not new_status:
            last_status_history = self.instance.prefetched_status_history

            if last_status_history:
                new_status = last_status_history[0].status
            else:
                new_status, _ = IncidentStatus.objects.get_or_create(
                    name=DEFAULT_STATUS_NAME
                )

        auto_close: bool = cleaned_data.get('auto_close')

        if new_status.name in FINISHED_STATUS_NAMES and auto_close:
            raise forms.ValidationError(
                'Нельзя установить дату автоматического закрытия '
                'для инцидента, который уже закрыт или переходит '
                'в закрытый статус.'
            )

        if auto_close and new_status.name not in STATUSES_FOR_AUTOCLOSE:
            auto_close_statuses_str = ', '.join(
                f'"{status}"' for status in STATUSES_FOR_AUTOCLOSE
            )
            raise forms.ValidationError(
                f'Нельзя включить автозакрытие в текущем статусе. '
                f'Сначала выберите {auto_close_statuses_str}.'
            )

        if new_status.name in FINISHED_STATUS_NAMES or auto_close:
            field_labels = {
                'avr_start_date': 'avr_end_date',
                'rvr_start_date': 'rvr_end_date',
                'dgu_start_date': 'dgu_end_date',
                'eks_start_date': 'eks_end_date',
            }

            for start_field, end_field in field_labels.items():
                new_start_val = cleaned_data.get(start_field)
                new_end_val = cleaned_data.get(end_field)

                if new_start_val and not new_end_val:
                    self.add_error(
                        end_field,
                        'Инцидент не может быть закрыт, '
                        'если указана дата начала работ и нет даты закрытия.'
                    )

        new_incident_type: Optional[IncidentType] = cleaned_data.get(
            'incident_type'
        )

        if (
            (new_status.name in FINISHED_STATUS_NAMES or auto_close)
            and not new_incident_type
        ):
            self.add_error(
                'incident_type',
                'Невозможно закрыть инцидент без указания его типа.'
            )

        new_incident_subtype: Optional[IncidentSubType] = cleaned_data.get(
            'incident_subtype'
        )

        if (
            (new_status.name in FINISHED_STATUS_NAMES or auto_close)
            and new_incident_type and not new_incident_subtype
        ):
            has_available_subtypes = TypeSubTypeRelation.objects.filter(
                incident_type=new_incident_type
            ).exists()

            if has_available_subtypes:
                self.add_error(
                    'incident_subtype',
                    'Невозможно закрыть инцидент без указания его подтипа.'
                )

        new_rvr_priority: Optional[RVRPriority] = cleaned_data.get(
            'rvr_priority'
        )
        new_rvr_start_date: Optional[datetime] = cleaned_data.get(
            'rvr_start_date'
        )

        if (
            (new_status.name in FINISHED_STATUS_NAMES or auto_close)
            and new_rvr_start_date and not new_rvr_priority
        ):
            self.add_error(
                'rvr_priority',
                'Для закрытия инцидента с датой передачи на РВР необходимо '
                'указать приоритет РВР.'
            )

        if (
            (new_status.name in FINISHED_STATUS_NAMES or auto_close)
            and not new_rvr_start_date and new_rvr_priority
        ):
            self.add_error(
                'rvr_start_date',
                'Для закрытия инцидента с выбранным приоритетом РВР '
                'необходимо заполнить дату передачи на РВР.'
            )

        if new_status.name in FINISHED_STATUS_NAMES or auto_close:
            link_errors = []

            # Все ПОДЗАДАЧИ должны быть закрыты.
            open_subtasks_qs = IncidentLink.objects.filter(
                source_incident=self.instance,
                link_type=IncidentLinkType.PARENT,
                target_incident__is_incident_finish=False,
                target_incident__auto_close_date__isnull=True
            ).select_related('target_incident')

            open_subtasks = [
                str(link.target_incident) for link in open_subtasks_qs
            ]

            if open_subtasks:
                link_errors.append(
                    f'Нельзя закрыть родительский инцидент, '
                    'т.к. не выполнены подзадачи: '
                    f'{", ".join(open_subtasks)}.'
                )

            # Все Блокирующие задачи должны быть закрыты:
            open_dependencies_qs = IncidentLink.objects.filter(
                source_incident=self.instance,
                link_type=IncidentLinkType.DEPENDS_ON,
                target_incident__is_incident_finish=False,
                target_incident__auto_close_date__isnull=True
            ).select_related('target_incident')

            open_dependencies = [
                str(link.target_incident) for link in open_dependencies_qs
            ]

            if open_dependencies:
                link_errors.append(
                    'Нельзя закрыть инцидент, '
                    'т.к. он зависит от незавершенных: '
                    f'{", ".join(open_dependencies)}.'
                )

            if link_errors:
                raise ValidationError(link_errors)

            # Предупреждений для открытых ДУБЛИКАТОВ:
            open_duplicates_qs = IncidentLink.objects.filter(
                source_incident=self.instance,
                link_type=IncidentLinkType.DUPLICATE,
                target_incident__is_incident_finish=False,
                target_incident__auto_close_date__isnull=True
            ).select_related('target_incident')

            for link in open_duplicates_qs:
                if self.request:
                    msg = (
                        f'Дубликат {link.target_incident} остался открыт. '
                        'Не забудьте закрыть его.'
                    )
                    messages.warning(self.request, msg)

        validate_stage_dates_against_incident_dates(
            self.instance, cleaned_data
        )

        return cleaned_data

    def clean_categories(self):
        cats = self.cleaned_data.get('categories')
        if not cats:
            raise forms.ValidationError(
                'Выберите хотя бы одну категорию инцидента'
            )

        return cats

    def clean_new_status(self):
        status: Optional[IncidentStatus] = self.cleaned_data.get('new_status')
        if not status and not self.instance.pk:
            status, _ = IncidentStatus.objects.get_or_create(
                name=DEFAULT_STATUS_NAME
            )
            return status

        if not status:
            raise forms.ValidationError('Выберите статус')

        allowed_qs = self.fields['new_status'].queryset
        if status not in allowed_qs:
            raise forms.ValidationError(
                'Переход в выбранный статус недоступен'
            )
        return status

    def clean_responsible_user(self):
        """Валидация пользователя только если он сменился"""
        user = self.cleaned_data.get('responsible_user')
        if not user:
            return None

        if self.instance.pk and user == self.instance.responsible_user:
            return user

        if (
            not user.is_active
            or user.role not in (Roles.DISPATCH, Roles.INTERN)
        ):
            raise ValidationError('Выбранный пользователь недоступен')

        if not user.work_schedule:
            return user

        now = timezone.localtime()
        weekday = now.weekday()
        current_time = now.time()

        weekday_attr = [
            'monday', 'tuesday', 'wednesday', 'thursday',
            'friday', 'saturday', 'sunday'
        ][weekday]

        # Проверяем, что в этот день у пользователя включена смена
        if not getattr(user.work_schedule, weekday_attr, False):
            raise ValidationError(
                f'Пользователь "{user}" не работает сегодня'
            )

        start_time = user.work_schedule.start_time
        end_time = user.work_schedule.end_time

        # Если start_time == end_time — значит круглосуточно
        if start_time != end_time:
            if not (start_time <= current_time <= end_time):
                raise ValidationError(
                    f'Пользователь "{user}" не работает в текущее время'
                )

        return user

    def save(self, commit=True):
        instance: Incident = super().save(commit=False)

        auto_closed = self.cleaned_data['auto_close']

        was_auto_close_set = instance.auto_close_date is not None

        if auto_closed and not was_auto_close_set:
            auto_close_ttl = get_incident_auto_close_ttl(instance)
            instance.auto_close_date = timezone.now() + auto_close_ttl
        elif not auto_closed:
            instance.auto_close_date = None

        old_user = None
        if self._old_instance:
            old_user = self._old_instance.responsible_user

        new_status: Optional[IncidentStatus] = self.cleaned_data.get(
            'new_status'
        )

        new_user: Optional[User] = self.cleaned_data.get('responsible_user')

        # Получаем категории из формы
        cat_objs = self.cleaned_data.get('categories', [])

        category_names = {c.name for c in cat_objs} if cat_objs else set()

        # Определяем текущий статус
        last_status: Optional[IncidentStatusHistory] = (
            instance.prefetched_status_history[0]
            if getattr(instance, 'prefetched_status_history', None)
            else None
        )
        current_status = last_status.status if last_status else None

        if commit:
            instance.save()

        # Если статус меняется
        if (
            (
                new_status
                and (not current_status or new_status.pk != current_status.pk)
            )
            or not new_status and not current_status
        ):
            if not new_status:
                new_status, _ = (
                    IncidentStatus.objects
                    .get_or_create(name=DEFAULT_STATUS_NAME)
                )
            # Создаём историю с актуальными категориями из формы:
            IncidentStatusHistory.objects.create(
                incident=instance,
                status=new_status,
                comments=None,
                author=self.author,
                is_avr_category=AVR_CATEGORY in category_names,
                is_rvr_category=RVR_CATEGORY in category_names,
                is_dgu_category=DGU_CATEGORY in category_names,
                is_eks_category=EKS_CATEGORY in category_names,
            )
            instance.statuses.add(new_status)

            now = timezone.now()
            if (
                AVR_CATEGORY in category_names
                and (
                    new_status.name in FINISHED_STATUS_NAMES
                    or new_status.name == NOTIFIED_OP_END_STATUS_NAME
                )
            ):
                instance.avr_end_date = (
                    now
                    if (
                        instance.avr_start_date
                        and not instance.avr_end_date
                    )
                    else instance.avr_end_date
                )
            if (
                RVR_CATEGORY in category_names
                and (
                    new_status.name in FINISHED_STATUS_NAMES
                    or new_status.name == NOTIFIED_OP_END_STATUS_NAME
                )
            ):
                instance.rvr_end_date = (
                    now
                    if (
                        instance.rvr_start_date
                        and not instance.rvr_end_date
                    )
                    else instance.rvr_end_date
                )
            if (
                DGU_CATEGORY in category_names
                and (
                    new_status.name in FINISHED_STATUS_NAMES
                    or new_status.name == NOTIFIED_OP_END_STATUS_NAME
                )
            ):
                instance.dgu_end_date = (
                    now
                    if (
                        instance.dgu_start_date
                        and not instance.dgu_end_date
                    )
                    else instance.dgu_end_date
                )
            if (
                EKS_CATEGORY in category_names
                and (
                    new_status.name in FINISHED_STATUS_NAMES
                    or new_status.name == NOTIFIED_OP_END_STATUS_NAME
                )
            ):
                instance.eks_end_date = (
                    now
                    if (
                        instance.eks_start_date
                        and not instance.eks_end_date
                    )
                    else instance.eks_end_date
                )
            if (
                AVR_CATEGORY in category_names
                and new_status.name == NOTIFIED_CONTRACTOR_STATUS_NAME
            ):
                instance.avr_start_date = (
                    instance.avr_start_date
                    or instance.incident_date
                )
            if (
                RVR_CATEGORY in category_names
                and new_status.name == NOTIFIED_CONTRACTOR_STATUS_NAME
            ):
                instance.rvr_start_date = instance.rvr_start_date or now
            if (
                DGU_CATEGORY in category_names
                and new_status.name == NOTIFIED_CONTRACTOR_STATUS_NAME
            ):
                instance.dgu_start_date = instance.dgu_start_date or now
            if (
                EKS_CATEGORY in category_names
                and new_status.name == NOTIFIED_CONTRACTOR_STATUS_NAME
            ):
                instance.eks_start_date = instance.eks_start_date or now

        # Обновляем флаг завершённости
        instance.is_incident_finish = (
            new_status.name in FINISHED_STATUS_NAMES if new_status else False
        )

        if new_status and new_status.name != ON_HOLD_STATUS_NAME:
            instance.on_hold_until = None

        if commit:
            instance.save()
            if cat_objs:
                instance.categories.set(cat_objs)

            if self._old_instance:
                log_incident_changes(
                    self._old_instance,
                    instance,
                    changed_by=self.author,
                    old_categories_names=self._old_categories_names
                )

        notify_responsible_user_on_reassign(
            incident=instance,
            old_user=old_user,
            new_user=new_user,
            author=self.author,
        )

        return instance


class NewEmailForm(forms.Form):
    to = forms.CharField(
        label='Кому',
        widget=forms.TextInput(
            attrs={'placeholder': 'ivanov@mail.ru, petrov@mail.ru...'}
        ),
    )
    cc = forms.CharField(
        label='Копия (CC)',
        required=False,
        widget=forms.TextInput(
            attrs={'placeholder': 'ivanov@mail.ru, petrov@mail.ru...'}
        ),
    )
    subject = forms.CharField(
        label='Тема письма',
        max_length=MAX_EMAIL_SUBJECT_LEN,
        widget=forms.TextInput(attrs={'placeholder': 'Введите тему письма'})
    )
    body = forms.CharField(
        label='Текст письма',
        required=False,
        widget=forms.Textarea(
            attrs={'placeholder': 'Введите текст письма'}
        )
    )
    attachments = MultipleFileField(
        label='Прикрепить файлы',
        required=False,
    )

    def _clean_email_list(self, data: str):
        if not data:
            return []

        raw_emails = [e.strip() for e in data.split(',') if e.strip()]

        if not raw_emails:
            return []

        emails_to_validate = []

        for email in raw_emails:
            try:
                validate_email(email)
            except ValidationError:
                raise ValidationError(f'Некорректный email адрес: "{email}"')

            if len(email) > MAX_EMAIL_LEN:
                raise ValidationError(
                    f'Email "{email[:30]}..." слишком длинный. '
                    f'Максимальная длина одного адреса — {MAX_EMAIL_LEN} '
                    'символов.'
                )

            emails_to_validate.append(email)

        unique_emails = list(dict.fromkeys(emails_to_validate))

        return unique_emails

    def clean_to(self):
        emails = self._clean_email_list(self.cleaned_data.get('to', ''))
        if not emails:
            raise ValidationError('Поле "Кому" не может быть пустым.')
        return emails

    def clean_cc(self):
        return self._clean_email_list(self.cleaned_data.get('cc', ''))


class IncidentLinkInlineForm(forms.ModelForm):

    class Meta:
        model = IncidentLink
        fields = ('id', 'target_incident', 'link_type')
        widgets = {
            'target_incident': autocomplete.ModelSelect2(
                url='incidents:incidents_autocomplete',
                attrs={
                    'data-placeholder': 'Не выбрано',
                    'data-minimum-input-length': '1',
                    'data-ajax--cache': 'true',
                    'data-ajax--delay': '1000',
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop('request', None)
        super().__init__(*args, **kwargs)

        self.fields['link_type'].required = True

        allowed_types = [
            IncidentLinkType.RELATED,
            IncidentLinkType.DUPLICATE,
            IncidentLinkType.BLOCKS,
            IncidentLinkType.DEPENDS_ON,
        ]

        self.fields['link_type'].choices = [
            (choice_val, choice_label)
            for choice_val, choice_label in IncidentLinkType.choices
            if choice_val in allowed_types
        ]

        if not self.instance or not self.instance.pk:
            self.fields['link_type'].initial = IncidentLinkType.RELATED

    def clean(self):
        cleaned_data = super().clean()
        link_type = cleaned_data.get('link_type')
        target_incident = cleaned_data.get('target_incident')

        source_incident = None
        try:
            source_incident = self.instance.source_incident
        except IncidentLink.source_incident.RelatedObjectDoesNotExist:
            source_incident = Incident.objects.filter(
                pk=self.instance.source_incident_id
            ).first()

        if not target_incident or not link_type or not source_incident:
            return cleaned_data

        # Предупреждений для открытых ДУБЛИКАТОВ:
        if link_type == IncidentLinkType.DUPLICATE:
            src_finished = (
                source_incident.is_incident_finish
                or bool(source_incident.auto_close_date)
            )
            tgt_finished = (
                target_incident.is_incident_finish
                or bool(target_incident.auto_close_date)
            )

            if src_finished != tgt_finished:
                if self.request:
                    if src_finished and not tgt_finished:
                        msg = (
                            f'Дубликат {target_incident} остался открыт. '
                            'Не забудьте закрыть его.'
                        )
                    else:
                        msg = (
                            f'Дубликат {target_incident} уже закрыт. '
                            'Убедитесь, нужно ли закрыть ТЕКУЩИЙ инцидент'
                        )

                    messages.warning(self.request, msg)

        return cleaned_data


class StageTimeInlineForm(forms.ModelForm):
    """Одна фаза этапа. Категория и границы дат берутся из инцидента."""

    CATEGORY_NAME = ''
    PREFIX = ''

    class Meta:
        model = IncidentStageTime
        fields = ('stage', 'start_date', 'end_date')
        widgets = {
            'start_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M',
            ),
            'end_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M',
            ),
        }

    def __init__(self, *args, incident=None, can_manage=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.incident = incident
        self.can_manage = can_manage

        if not self.can_manage:
            for field in self.fields.values():
                field.disabled = True

        qs = IncidentStage.objects.filter(is_active=True)
        if self.category_name:
            qs = qs.filter(category__name=self.category_name)
        if incident is not None:
            own = getattr(self.instance, 'stage_id', None)
            if own:
                qs |= IncidentStage.objects.filter(pk=own)
        self.fields['stage'].queryset = qs.distinct()

        if incident is None:
            return

        lower = max(
            incident.incident_date,
            getattr(incident, f'{self.PREFIX}_start_date', None)
            or incident.incident_date,
        )
        upper = getattr(incident, f'{self.PREFIX}_end_date', None)
        # datetime-local принимает только 'YYYY-MM-DDTHH:MM' локального времени
        fmt = '%Y-%m-%dT%H:%M'
        lower_str = timezone.localtime(lower).strftime(fmt)
        self.fields['start_date'].widget.attrs['min'] = lower_str
        self.fields['end_date'].widget.attrs['min'] = lower_str
        if upper:
            upper_str = timezone.localtime(upper).strftime(fmt)
            self.fields['start_date'].widget.attrs['max'] = upper_str
            self.fields['end_date'].widget.attrs['max'] = upper_str

    @property
    def category_name(self) -> str:
        return type(self).CATEGORY_NAME

    def clean(self):
        cleaned = super().clean()
        if self.incident is None:
            return cleaned

        if not self.can_manage and self.has_changed():
            raise ValidationError(
                'У вас недостаточно прав для изменения этапов инцидента.'
            )

        start = cleaned.get('start_date')
        end = cleaned.get('end_date')
        errors = {}

        min_start = self.incident.incident_date
        bound_start = getattr(
            self.incident, f'{self.PREFIX}_start_date', None
        )
        if bound_start and bound_start > min_start:
            min_start = bound_start

        if start and start < min_start:
            errors['start_date'] = (
                'Дата начала не может быть раньше даты начала '
                f'{self.category_name} инцидента: {min_start:%d.%m.%Y %H:%M}.'
            )

        if end:
            bound_end = getattr(
                self.incident, f'{self.PREFIX}_end_date', None
            )
            if bound_end and end > bound_end:
                errors['end_date'] = (
                    f'Дата закрытия не может быть позже даты завершения '
                    f'{self.category_name} инцидента: '
                    f'{bound_end:%d.%m.%Y %H:%M}.'
                )

        if errors:
            raise ValidationError(errors)
        return cleaned


def _make_stage_form(prefix: str, category_name: str):
    """Подкласс формы с зашитыми префиксом полей и категорией этапа."""
    return type(
        f'{prefix.upper()}StageTimeForm',
        (StageTimeInlineForm,),
        {'PREFIX': prefix, 'CATEGORY_NAME': category_name},
    )


class StageTimeFormSet(forms.BaseInlineFormSet):
    """
    Инлайн-формсет этапов: лимит строк, автор, права, передача инцидента.
    """

    max_num = MAX_STAGE_TIMES_PER_FORM

    def __init__(self, *args, author=None, can_manage=True, **kwargs):
        self.author = author
        self.can_manage = can_manage
        super().__init__(*args, **kwargs)

        if author is not None:
            for form in self.forms:
                if (
                    form.instance.pk is None
                    and form.instance.author_id is None
                ):
                    form.instance.author = author

    def _construct_form(self, i, **kwargs):
        kwargs['incident'] = self.instance
        kwargs['can_manage'] = self.can_manage
        return super()._construct_form(i, **kwargs)

    @property
    def empty_form(self):
        form = self.form(
            auto_id=self.auto_id,
            prefix=self.prefix,
            initial=self.get_initial_for_object(None, None),
            incident=self.instance,
            can_manage=self.can_manage,
        )
        form.label_suffix = ''
        if self.author is not None:
            form.instance.author = self.author
        return form

    def clean(self):
        super().clean()
        if any(form.errors for form in self.forms):
            return
        if not self.can_manage and any(
            form.has_changed() for form in self.forms
        ):
            raise ValidationError(
                'У вас недостаточно прав для изменения этапов инцидента.'
            )

    def save_new(self, form, commit=True):
        obj = super().save_new(form, commit=False)
        obj.author = self.author
        if commit:
            obj.save()
        return obj


def make_stage_time_formset(prefix: str):
    return inlineformset_factory(
        parent_model=Incident,
        model=IncidentStageTime,
        form=_make_stage_form(prefix, STAGE_CATEGORY_BY_PREFIX[prefix]),
        formset=StageTimeFormSet,
        fk_name='incident',
        fields=('stage', 'start_date', 'end_date'),
        extra=0,
        min_num=0,
        can_delete=True,
    )


AVRStageTimeFormSet = make_stage_time_formset('avr')
RVRStageTimeFormSet = make_stage_time_formset('rvr')
DGUStageTimeFormSet = make_stage_time_formset('dgu')
EKSStageTimeFormSet = make_stage_time_formset('eks')

STAGE_TIME_FORMSETS = {
    'avr': AVRStageTimeFormSet,
    'rvr': RVRStageTimeFormSet,
    'dgu': DGUStageTimeFormSet,
    'eks': EKSStageTimeFormSet,
}


class IncidentOnHoldForm(forms.Form):
    on_hold_until = forms.DateTimeField(
        label='Отложить до',
        required=True,
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={
                'type': 'datetime-local',
                'class': 'form-control',
            },
        ),
        input_formats=['%Y-%m-%dT%H:%M'],
    )

    def __init__(self, *args, incident: Incident, **kwargs):
        super().__init__(*args, **kwargs)
        self.incident = incident

        min_dt = timezone.localtime(timezone.now() + timedelta(minutes=5))
        self.fields['on_hold_until'].widget.attrs['min'] = min_dt.strftime(
            '%Y-%m-%dT%H:%M'
        )

        if incident.on_hold_until and not self.is_bound:
            local_dt = timezone.localtime(incident.on_hold_until)
            self.fields['on_hold_until'].initial = local_dt.strftime(
                '%Y-%m-%dT%H:%M'
            )

    def clean(self):
        cleaned_data = super().clean()

        if self.incident.is_incident_finish:
            raise forms.ValidationError(
                'Нельзя отложить завершенный инцидент.'
            )

        return cleaned_data

    def clean_on_hold_until(self):
        on_hold_until = self.cleaned_data['on_hold_until']

        if on_hold_until <= timezone.now():
            raise forms.ValidationError(
                'Дата и время должны быть в будущем.'
            )

        return on_hold_until
