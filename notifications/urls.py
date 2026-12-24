from django.urls import path

from .views import (
    DeviceTokenRegisterView,
    PatientNotificationListView,
    PatientNotificationReadAllView,
    PatientNotificationReadView,
    PatientNotificationUnreadCountView,
)

urlpatterns = [
    path("devices/", DeviceTokenRegisterView.as_view(), name="patient-devices"),
    path(
        "notifications/",
        PatientNotificationListView.as_view(),
        name="patient-notifications",
    ),
    path(
        "notifications/unread-count/",
        PatientNotificationUnreadCountView.as_view(),
        name="patient-notifications-unread-count",
    ),
    path(
        "notifications/read-all/",
        PatientNotificationReadAllView.as_view(),
        name="patient-notifications-read-all",
    ),
    path(
        "notifications/<int:pk>/read/",
        PatientNotificationReadView.as_view(),
        name="patient-notification-read",
    ),
]
