from django.urls import path

from .views import (
    ClinicInfoView,
    MeView,
    NearbyClinicsView,
    PatientAppointmentDetailView,
    PatientAppointmentListCreateView,
    PatientAppointmentQueueView,
    PatientAppointmentsMarkSeenView,
    PatientAppointmentsUnreadCountView,
    PatientClinicDetailView,
    PatientClinicListView,
    PatientContactPhoneView,
    PatientDoctorAvailabilityView,
    PatientDoctorClinicsView,
    PatientDoctorFilterOptionsView,
    PatientDoctorListView,
    PatientHistoryView,
    PatientSpecialityListView,
    PatientTokenLookupView,
    RequestOtpView,
    SymptomCheckAiView,
    SymptomCheckView,
    VerifyOtpView,
)

urlpatterns = [
    path("clinic/", ClinicInfoView.as_view(), name="patient-clinic"),
    path(
        "contact-phone/",
        PatientContactPhoneView.as_view(),
        name="patient-contact-phone",
    ),
    path("auth/request-otp/", RequestOtpView.as_view(), name="patient-request-otp"),
    path("auth/verify-otp/", VerifyOtpView.as_view(), name="patient-verify-otp"),
    path("me/", MeView.as_view(), name="patient-me"),
    path("specialities/", PatientSpecialityListView.as_view(), name="patient-specialities"),
    path("doctors/", PatientDoctorListView.as_view(), name="patient-doctors"),
    path(
        "doctors/filters/",
        PatientDoctorFilterOptionsView.as_view(),
        name="patient-doctor-filters",
    ),
    path(
        "doctors/<uuid:uuid>/availability/",
        PatientDoctorAvailabilityView.as_view(),
        name="patient-doctor-availability",
    ),
    path(
        "doctors/<uuid:uuid>/clinics/",
        PatientDoctorClinicsView.as_view(),
        name="patient-doctor-clinics",
    ),
    path(
        "appointments/",
        PatientAppointmentListCreateView.as_view(),
        name="patient-appointments",
    ),
    path(
        "appointments/unread-count/",
        PatientAppointmentsUnreadCountView.as_view(),
        name="patient-appointments-unread-count",
    ),
    path(
        "appointments/mark-seen/",
        PatientAppointmentsMarkSeenView.as_view(),
        name="patient-appointments-mark-seen",
    ),
    path(
        "appointments/<int:pk>/",
        PatientAppointmentDetailView.as_view(),
        name="patient-appointment-detail",
    ),
    path(
        "appointments/<int:pk>/queue/",
        PatientAppointmentQueueView.as_view(),
        name="patient-appointment-queue",
    ),
    path(
        "history/",
        PatientHistoryView.as_view(),
        name="patient-history",
    ),
    path(
        "queue/lookup/",
        PatientTokenLookupView.as_view(),
        name="patient-queue-lookup",
    ),
    path(
        "symptoms/check/",
        SymptomCheckView.as_view(),
        name="patient-symptoms-check",
    ),
    path(
        "symptoms/ai-check/",
        SymptomCheckAiView.as_view(),
        name="patient-symptoms-ai-check",
    ),
    path(
        "clinics/",
        PatientClinicListView.as_view(),
        name="patient-clinics",
    ),
    path(
        "clinics/nearby/",
        NearbyClinicsView.as_view(),
        name="patient-clinics-nearby",
    ),
    path(
        "clinics/<int:pk>/",
        PatientClinicDetailView.as_view(),
        name="patient-clinic-detail",
    ),
]
