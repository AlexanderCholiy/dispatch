from django.contrib import admin
from django.db.models import Prefetch
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from core.constants import EMPTY_VALUE
from emails.models import EmailMessage
from ts.models import ContractorEmail

from .constants import (
    INCIDENT_CATEGORIES_PER_PAGE,
    INCIDENT_CHANGE_LOG_PER_PAGE,
    INCIDENT_COMMENT_MAX_PREVIEW_LEN,
    INCIDENT_STATUSES_PER_PAGE,
    INCIDENT_SUBTYPES_PER_PAGE,
    INCIDENT_TYPES_PER_PAGE,
    INCIDENTS_PER_PAGE,
)
from .models import (
    Comment,
    Incident,
    IncidentCategory,
    IncidentCategoryRelation,
    IncidentChangeLog,
    IncidentHistory,
    IncidentLink,
    IncidentSourceType,
    IncidentStage,
    IncidentStageRegionSLA,
    IncidentStageTime,
    IncidentStatus,
    IncidentStatusHistory,
    IncidentSubType,
    IncidentType,
    RegionRvrEmailAssignment,
    RVRPriority,
    StatusType,
    TypeSubTypeRelation,
)

admin.site.empty_value_display = EMPTY_VALUE


class EmailMessageInline(admin.StackedInline):
    model = EmailMessage
    extra = 0
    fields = (
        'view_link',
        'email_from',
        'email_date',
        'email_subject',
        'email_body',
    )
    readonly_fields = ('view_link',)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.order_by('email_date', '-is_first_email', 'id')

    def view_link(self, obj):
        url = reverse('admin:emails_emailmessage_change', args=[obj.id])
        return format_html('<a href="{}">Перейти к письму</a>', url)

    view_link.short_description = 'Ссылка на письмо'


class IncidentStatusHistoryInline(admin.TabularInline):
    model = IncidentStatusHistory
    extra = 1
    autocomplete_fields = ['status']
    verbose_name = 'Статус инцидента'
    verbose_name_plural = 'Статусы инцидента'


class IncidentCategoryRelationInline(admin.TabularInline):
    model = IncidentCategoryRelation
    extra = 0
    autocomplete_fields = ('category',)
    verbose_name = 'Категория инцидента'
    verbose_name_plural = 'Категории инцидента'
    max_num = 3


class IncidentCategoryFilter(admin.SimpleListFilter):
    title = 'Категория инцидента'
    parameter_name = 'category'

    def lookups(self, request: HttpRequest, model_admin):
        return [
            (c.id, c.name)
            for c in IncidentCategory.objects.all().order_by('name')
        ]

    def queryset(self, request: HttpRequest, queryset):
        if self.value():
            return queryset.filter(categories__id=self.value())
        return queryset


class IncidentHistoryInline(admin.TabularInline):
    model = IncidentHistory
    extra = 0
    readonly_fields = ('action', 'performed_by', 'insert_date')
    ordering = ('-insert_date',)


class IncidentLinkInline(admin.TabularInline):
    model = IncidentLink
    extra = 0

    fk_name = 'source_incident'

    autocomplete_fields = ('target_incident',)

    fields = ('link_type', 'target_incident', 'created_at')
    readonly_fields = ('created_at',)


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_per_page = INCIDENTS_PER_PAGE
    list_display = (
        'id',
        'code',
        'pole',
        'responsible_user',
        'incident_type',
        'get_last_status',
        'incident_date',
    )
    search_fields = ('pole__pole', 'id', 'code')
    list_filter = (
        'incident_type',
        'responsible_user',
        'is_incident_finish',
        IncidentCategoryFilter,
    )
    autocomplete_fields = ('pole', 'base_station', 'vols', 'vols_contractor')

    inlines = [
        IncidentCategoryRelationInline,
        IncidentStatusHistoryInline,
        EmailMessageInline,
        IncidentHistoryInline,
        IncidentLinkInline,
    ]

    def get_last_status(self, obj):
        history = obj.status_history_prefetched
        if not history:
            return EMPTY_VALUE
        return history[0].status.name or EMPTY_VALUE

    get_last_status.short_description = 'Статус'

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related(
            'pole',
            'base_station',
            'vols',
            'responsible_user',
            'incident_type',
            'source_type',
            'vols',
            'vols_contractor',
        ).prefetch_related(
            Prefetch(
                'status_history',
                queryset=(
                    IncidentStatusHistory.objects
                    .select_related('status').order_by('-insert_date', '-id')
                ),
                to_attr='status_history_prefetched',
            ),
            'categories',
            'history',
        )

    readonly_fields = (
        'avr_contractor',
        'sla_avr_deadline',
        'is_sla_avr_expired',
        'sla_rvr_deadline',
        'is_sla_rvr_expired',
        'dgu_duration',
        'eks_duration',
    )

    fieldsets = (
        (None, {
            'fields': (
                'incident_date',
                'pole',
                'base_station',
                'vols',
                'vols_contractor',
                'incident_type',
                'incident_subtype',
                'rvr_priority',
                'responsible_user',
                'avr_contractor',
                'sla_avr_deadline',
                'is_sla_avr_expired',
                'sla_rvr_deadline',
                'is_sla_rvr_expired',
                'dgu_duration',
                'eks_duration',
            ),
        }),
        ('Мета', {
            'classes': ('collapse',),
            'fields': (
                'is_incident_finish',
                'incident_finish_date',
                'on_hold_until',
                'auto_close_date',
                'is_auto_incident',
                'source_type',
                'is_yt_tracker_controlled',
                'was_read',
                'disable_thread_auto_link',
                'code',
                'avr_start_date',
                'avr_end_date',
                'rvr_start_date',
                'rvr_end_date',
                'dgu_start_date',
                'dgu_end_date',
                'eks_start_date',
                'eks_end_date',
            ),
        }),
    )


class TypeSubTypeRelationInline(admin.TabularInline):
    model = TypeSubTypeRelation
    extra = 0
    autocomplete_fields = ('incident_subtype',)
    verbose_name = 'Подтип инцидента'
    verbose_name_plural = 'Подтипы инцидента'


@admin.register(IncidentType)
class IncidentTypeAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_TYPES_PER_PAGE
    list_display = ('name', 'sla_deadline')
    list_editable = ('sla_deadline',)
    search_fields = ('name',)
    inlines = (TypeSubTypeRelationInline,)


@admin.register(IncidentSubType)
class IncidentSubCategoryAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_SUBTYPES_PER_PAGE
    list_display = ('name', 'description',)
    list_editable = ('description',)
    search_fields = ('name', 'description',)
    ordering = ('name',)


@admin.register(StatusType)
class StatusTypeAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_STATUSES_PER_PAGE
    list_display = ('name', 'description', 'css_class')
    list_editable = ('description', 'css_class')
    search_fields = ('name', 'description',)
    ordering = ('name',)


@admin.register(IncidentStatus)
class IncidentStatusAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_STATUSES_PER_PAGE
    list_display = ('name', 'description', 'status_type',)
    list_editable = ('description', 'status_type')
    list_filter = ('status_type',)
    search_fields = ('name', 'description',)
    ordering = ('name',)

    readonly_fields = ('name',)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(IncidentCategory)
class IncidentCategoryAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_CATEGORIES_PER_PAGE
    list_display = ('name', 'description',)
    list_editable = ('description',)
    search_fields = ('name', 'description',)
    ordering = ('name',)

    readonly_fields = ('name',)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_per_page = INCIDENTS_PER_PAGE
    list_display = (
        'author', 'content_excerpt', 'link_to_incident', 'created_at'
    )
    list_filter = ('created_at', 'author')
    search_fields = (
        'content', 'author__username', 'incident__id', 'incident__code'
    )
    list_select_related = ('incident', 'author')
    readonly_fields = ('created_at', 'updated_at')
    autocomplete_fields = ('incident', 'author')

    readonly_fields = ('created_at', 'updated_at', 'link_to_incident')
    ordering = ('-created_at', '-id')

    @admin.display(description='Сообщение')
    def content_excerpt(self, obj: Comment):
        return (
            obj.content[:INCIDENT_COMMENT_MAX_PREVIEW_LEN] + '...'
            if len(obj.content) > INCIDENT_COMMENT_MAX_PREVIEW_LEN
            else obj.content
        )

    @admin.display(description='Инцидент')
    def link_to_incident(self, obj: Comment):
        url = reverse(
            (
                f'admin:{obj.incident._meta.app_label}_'
                f'{obj.incident._meta.model_name}_change'
            ),
            args=[obj.incident.id]
        )
        return format_html('<a href="{}">Инцидент {}</a>', url, obj.incident)


@admin.register(IncidentChangeLog)
class IncidentChangeLogAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_CHANGE_LOG_PER_PAGE
    list_display = (
        'created_at',
        'incident_link',
        'changed_by',
        'field_name',
    )
    list_filter = (
        'created_at',
        'changed_by',
    )
    search_fields = ('incident__code',)
    readonly_fields = ('created_at',)
    autocomplete_fields = ('incident', 'changed_by')

    def incident_link(self, obj):
        if not obj.incident:
            return '-'

        url = f'/admin/incidents/incident/{obj.incident.pk}/change/'
        display_text = str(obj.incident)
        return format_html(
            '<a href="{}" target="_blank">{}</a>', url, display_text
        )

    incident_link.short_description = ('Инцидент')


@admin.register(RVRPriority)
class RVRPriorityAdmin(admin.ModelAdmin):
    list_per_page = INCIDENT_TYPES_PER_PAGE
    list_display = ('name', 'sla_deadline')
    list_editable = ('sla_deadline',)
    search_fields = ('name',)


@admin.register(IncidentSourceType)
class IncidentSourceTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'description']
    search_fields = ['name']


@admin.register(RegionRvrEmailAssignment)
class RegionRvrEmailAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'region',
        'incident_type',
        'incident_subtype',
        'emails_summary',
    )
    list_filter = (
        'region',
        'incident_type',
        'incident_subtype',
    )
    search_fields = (
        'region__region_ru',
        'region__region_en',
        'incident_type__name',
        'incident_subtype__name',
    )
    autocomplete_fields = (
        'region', 'incident_type', 'incident_subtype',
    )
    filter_horizontal = ('emails',)
    ordering = ('region', 'incident_type', 'incident_subtype')

    @admin.display(description='Email подрядчика')
    def emails_summary(self, obj):
        emails = list(obj.emails.all()[:3])
        if not emails:
            return '—'
        names = ', '.join(str(e) for e in emails)
        if obj.emails.count() > 3:
            names += f' (+{obj.emails.count() - 3})'
        return names

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                'region',
                'incident_type',
                'incident_subtype',
            )
            .prefetch_related(
                Prefetch(
                    'emails',
                    queryset=ContractorEmail.objects.only('id', 'email'),
                    to_attr='emails_limited',
                ),
            )
        )


class IncidentStageRegionSLAInline(admin.TabularInline):
    model = IncidentStageRegionSLA
    extra = 1
    autocomplete_fields = ('region',)


@admin.register(IncidentStage)
class IncidentStageAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'category', 'order',
        'regions_sla_summary', 'is_active',
    )
    list_editable = ('order', 'is_active')
    list_filter = ('is_active', 'category')
    search_fields = ('name',)
    ordering = ('order', 'name', 'id')
    inlines = (IncidentStageRegionSLAInline,)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related('category')
            .prefetch_related('region_sla__region')
        )

    @admin.display(description='SLA по регионам')
    def regions_sla_summary(self, obj):
        slas = [
            f'{item.region}: {item.sla_deadline_minutes} мин.'
            for item in obj.region_sla.all()
            if item.sla_deadline_minutes is not None
        ]
        return ', '.join(slas) if slas else '—'


@admin.register(IncidentStageTime)
class IncidentStageTimeAdmin(admin.ModelAdmin):
    list_display = (
        'incident', 'stage', 'start_date',
        'end_date', 'duration_label', 'ttl_title',
    )
    list_filter = ('stage__category', 'stage', 'incident__pole__region')
    search_fields = ('incident__code',)
    autocomplete_fields = ('incident', 'stage', 'author')
    date_hierarchy = 'start_date'
    ordering = ('incident', 'stage__order', 'stage__name', 'id')

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                'incident',
                'incident__pole',
                'incident__pole__region',
                'stage',
                'stage__category',
                'author',
            )
            .prefetch_related('stage__region_slas')
        )

    @admin.display(description='Длительность')
    def duration_label(self, obj):
        return obj.duration_label

    @admin.display(description='Статус SLA')
    def ttl_title(self, obj):
        return obj.ttl_title
