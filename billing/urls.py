from django.urls import path

from leads.urls import superadmin_lead_urlpatterns

from . import views

superadmin_urlpatterns = [
    path("dashboard/", views.SuperadminDashboardView.as_view(), name="superadmin-dashboard"),
    path(
        "analytics/clinics/",
        views.SuperadminClinicAnalyticsListView.as_view(),
        name="superadmin-analytics-clinics",
    ),
    path(
        "analytics/clinics/<int:pk>/",
        views.SuperadminClinicAnalyticsDetailView.as_view(),
        name="superadmin-analytics-clinic-detail",
    ),
    path("packages/", views.PackageListCreateView.as_view(), name="superadmin-packages"),
    path(
        "packages/<uuid:uuid>/",
        views.PackageDetailView.as_view(),
        name="superadmin-package-detail",
    ),
    path("clinics/", views.SuperadminClinicListView.as_view(), name="superadmin-clinics"),
    path(
        "clinics/<int:pk>/",
        views.SuperadminClinicDetailView.as_view(),
        name="superadmin-clinic-detail",
    ),
    path(
        "clinic-admins/",
        views.ClinicAdminCreateView.as_view(),
        name="superadmin-clinic-admin-create",
    ),
    path(
        "purchase-requests/",
        views.PurchaseRequestListView.as_view(),
        name="superadmin-purchase-requests",
    ),
    path(
        "purchase-requests/<uuid:uuid>/approve/",
        views.PurchaseRequestApproveView.as_view(),
        name="superadmin-purchase-approve",
    ),
    path(
        "purchase-requests/<uuid:uuid>/reject/",
        views.PurchaseRequestRejectView.as_view(),
        name="superadmin-purchase-reject",
    ),
    path("assign/", views.DirectAssignView.as_view(), name="superadmin-assign"),
    path(
        "subscriptions/",
        views.SubscriptionListView.as_view(),
        name="superadmin-subscriptions",
    ),
    path("invoices/", views.SuperadminInvoiceListView.as_view(), name="superadmin-invoices"),
    path(
        "invoices/<uuid:uuid>/mark-paid/",
        views.SuperadminInvoiceMarkPaidView.as_view(),
        name="superadmin-invoice-mark-paid",
    ),
    path("payments/", views.PaymentListView.as_view(), name="superadmin-payments"),
    path("ledger/", views.LedgerListView.as_view(), name="superadmin-ledger"),
    path(
        "ledger/adjustment/",
        views.LedgerAdjustmentView.as_view(),
        name="superadmin-ledger-adjustment",
    ),
    *superadmin_lead_urlpatterns,
]

clinic_urlpatterns = [
    path("me/", views.ClinicMeView.as_view(), name="clinic-me"),
    path("dashboard/", views.ClinicDashboardView.as_view(), name="clinic-dashboard"),
    path("packages/", views.ClinicPackageListView.as_view(), name="clinic-packages"),
    path("offers/", views.ClinicOfferListView.as_view(), name="clinic-offers"),
    path(
        "subscriptions/<uuid:uuid>/accept/",
        views.ClinicOfferAcceptView.as_view(),
        name="clinic-offer-accept",
    ),
    path(
        "subscriptions/<uuid:uuid>/reject/",
        views.ClinicOfferRejectView.as_view(),
        name="clinic-offer-reject",
    ),
    path("invoices/", views.ClinicInvoiceListView.as_view(), name="clinic-invoices"),
    path(
        "invoices/<uuid:uuid>/submit-payment/",
        views.ClinicInvoiceSubmitPaymentView.as_view(),
        name="clinic-invoice-submit-payment",
    ),
    path(
        "purchase-requests/",
        views.ClinicPurchaseRequestListCreateView.as_view(),
        name="clinic-purchase-requests",
    ),
    path(
        "subscriptions/",
        views.ClinicSubscriptionListView.as_view(),
        name="clinic-subscriptions",
    ),
    path("payments/", views.ClinicPaymentListView.as_view(), name="clinic-payments"),
    path("ledger/", views.ClinicLedgerListView.as_view(), name="clinic-ledger"),
    path("specialities/", views.ClinicSpecialityListView.as_view(), name="clinic-specialities"),
    path("doctors/", views.ClinicDoctorListView.as_view(), name="clinic-doctors"),
    path(
        "doctors/import/template/",
        views.ClinicDoctorImportTemplateView.as_view(),
        name="clinic-doctors-import-template",
    ),
    path(
        "doctors/import/",
        views.ClinicDoctorImportView.as_view(),
        name="clinic-doctors-import",
    ),
    path(
        "doctors/<uuid:uuid>/",
        views.ClinicDoctorDetailView.as_view(),
        name="clinic-doctor-detail",
    ),
    path(
        "appointments/",
        views.ClinicAppointmentListView.as_view(),
        name="clinic-appointments",
    ),
    path(
        "appointments/<int:pk>/",
        views.ClinicAppointmentDetailView.as_view(),
        name="clinic-appointment-detail",
    ),
]
