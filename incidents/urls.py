from django.urls import path
from django.views.generic import RedirectView

from . import views
from .constants import STAGE_CATEGORY_BY_PREFIX

app_name = 'incidents'

urlpatterns = [
    path(
        'incidents/autocomplete/',
        views.IncidentAutocomplete.as_view(),
        name='incidents_autocomplete'
    ),
    path('incidents/', RedirectView.as_view(url='/', permanent=False)),
    path('', views.index, name='index'),
    path(
        'incidents/<int:incident_id>/',
        views.incident_detail,
        name='incident_detail'
    ),
    path(
        'incidents/move-emails/',
        views.confirm_move_emails,
        name='confirm_move_emails'
    ),
    path('incidents/create/', views.create_incident, name='create'),
    path(
        'incidents/<int:incident_id>/emails/new/',
        views.new_email,
        name='new_email'
    ),
    path(
        'incidents/<int:incident_id>/emails/reply/<int:reply_email_id>/',
        views.new_email,
        name='email_reply'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-operator/',
        views.notify_operator,
        name='notify_operator'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-avr-contractor/',
        views.notify_avr_contractor,
        name='notify_avr_contractor'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-rvr-contractor/',
        views.notify_rvr_contractor,
        name='notify_rvr_contractor'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-vols-contractor/',
        views.notify_vols_contractor,
        name='notify_vols_contractor'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-incident-closed/',
        views.notify_incident_closed,
        name='notify_incident_closed'
    ),
    path(
        'incidents/<int:incident_id>/emails/notify-plr-contractor/',
        views.notify_plr_contractor,
        name='notify_plr_contractor'
    ),
    path(
        'incidents/<int:incident_id>/emails/feedback-avr-contractor/',
        views.notify_feedback_avr_contractor,
        name='notify_feedback_avr_contractor'
    ),
    path(
        'incidents/<int:incident_id>/on-hold/',
        views.incident_on_hold,
        name='incident_on_hold'
    ),
]

urlpatterns += [
    path(
        'incidents/<int:incident_id>/stages/<slug:prefix>/',
        views.incident_stage_times,
        name=f'{prefix}_stage_times',
    )
    for prefix in STAGE_CATEGORY_BY_PREFIX
]
