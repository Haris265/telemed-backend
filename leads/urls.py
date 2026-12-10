from django.urls import path

from .views import (
    ContactLeadCreateView,
    SuperadminLeadDetailView,
    SuperadminLeadListView,
)

urlpatterns = [
    path("contact/", ContactLeadCreateView.as_view(), name="public-contact"),
]

superadmin_lead_urlpatterns = [
    path("leads/", SuperadminLeadListView.as_view(), name="superadmin-leads"),
    path(
        "leads/<int:pk>/",
        SuperadminLeadDetailView.as_view(),
        name="superadmin-lead-detail",
    ),
]
