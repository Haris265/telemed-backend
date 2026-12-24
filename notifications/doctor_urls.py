from django.urls import path

from .views import (
    DoctorDeviceTokenRegisterView,
    DoctorNotificationListView,
    DoctorNotificationReadAllView,
    DoctorNotificationReadView,
    DoctorNotificationUnreadCountView,
)

urlpatterns = [
    path(
        "devices/",
        DoctorDeviceTokenRegisterView.as_view(),
        name="doctor-devices",
    ),
    path(
        "notifications/",
        DoctorNotificationListView.as_view(),
        name="doctor-notifications",
    ),
    path(
        "notifications/unread-count/",
        DoctorNotificationUnreadCountView.as_view(),
        name="doctor-notifications-unread-count",
    ),
    path(
        "notifications/read-all/",
        DoctorNotificationReadAllView.as_view(),
        name="doctor-notifications-read-all",
    ),
    path(
        "notifications/<int:pk>/read/",
        DoctorNotificationReadView.as_view(),
        name="doctor-notification-read",
    ),
]
