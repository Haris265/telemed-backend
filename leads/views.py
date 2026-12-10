import ipaddress

from django.db.models import Q
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from accounts.permissions import IsSuperAdmin

from .models import ContactLead
from .serializers import (
    ContactLeadCreateSerializer,
    ContactLeadSerializer,
    ContactLeadUpdateSerializer,
)
from .services import handle_new_lead

SUCCESS_DETAIL = "Thanks for reaching out. Our team will contact you shortly."


def _client_ip(request) -> str | None:
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    raw = forwarded or (request.META.get("REMOTE_ADDR") or "").strip()
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


class ContactLeadCreateView(APIView):
    """Public contact/demo form submission."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "contact"

    def post(self, request):
        ser = ContactLeadCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)

        # Honeypot: bots fill hidden fields. Pretend success, store nothing.
        if data.pop("website", ""):
            return Response({"detail": SUCCESS_DETAIL}, status=status.HTTP_201_CREATED)

        source = (data.pop("source", "") or "").strip()
        lead = ContactLead.objects.create(
            **data,
            source=source or "landing_contact_form",
            ip_address=_client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:255],
        )
        handle_new_lead(lead)
        return Response(
            {"detail": SUCCESS_DETAIL, "reference": str(lead.uuid)},
            status=status.HTTP_201_CREATED,
        )


class SuperadminLeadListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = ContactLeadSerializer

    def get_queryset(self):
        qs = ContactLead.objects.all()
        status_filter = (self.request.query_params.get("status") or "").strip()
        if status_filter:
            qs = qs.filter(status=status_filter)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(full_name__icontains=q)
                | Q(email__icontains=q)
                | Q(phone__icontains=q)
                | Q(clinic_name__icontains=q)
            )
        return qs.order_by("-created_at", "-id")


class SuperadminLeadDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsSuperAdmin]
    queryset = ContactLead.objects.all()
    http_method_names = ["get", "patch", "head", "options"]

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return ContactLeadUpdateSerializer
        return ContactLeadSerializer
