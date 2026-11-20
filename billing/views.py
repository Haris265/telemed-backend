from datetime import datetime

from django.db.models import Count, Prefetch, Q
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsClinicAdmin, IsSuperAdmin
from appointments.analytics import (
    clinic_snapshot,
    parse_date_filters,
    platform_appointment_kpis,
)
from appointments.models import Appointment
from appointments.serializers import AppointmentDetailSerializer, AppointmentSerializer
from catalog.models import Clinic, DoctorClinic, DoctorProfile, Speciality
from catalog.serializers import DoctorProfileSerializer, SpecialitySerializer

from .doctor_import import build_import_template_bytes, import_doctors_for_clinic
from .models import ClinicSubscription, Invoice, LedgerEntry, Package, Payment, PurchaseRequest
from .permissions import HasActiveClinicPackage
from .serializers import (
    AcceptOfferSerializer,
    ApprovePurchaseSerializer,
    ClinicAdminCreateSerializer,
    ClinicAdminProfileSerializer,
    ClinicAppointmentCreateSerializer,
    ClinicAppointmentUpdateSerializer,
    ClinicBillingSerializer,
    ClinicDoctorCreateSerializer,
    ClinicDoctorDetailSerializer,
    ClinicDoctorListSerializer,
    ClinicDoctorUpdateSerializer,
    ClinicSubscriptionSerializer,
    DirectAssignSerializer,
    InvoiceSerializer,
    LedgerAdjustmentSerializer,
    LedgerEntrySerializer,
    MarkInvoicePaidSerializer,
    PackageSerializer,
    PaymentSerializer,
    PurchaseRequestCreateSerializer,
    PurchaseRequestSerializer,
    RejectOfferSerializer,
    RejectPurchaseSerializer,
    SubmitInvoicePaymentSerializer,
)
from .services import (
    active_subscription_summary,
    cash_collected_since,
    clinic_access_state,
    clinic_ledger_balance,
    clinic_payment_summary,
)


class SuperadminDashboardView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        today = timezone.localdate()
        month_start = today.replace(day=1)
        month_start_dt = timezone.make_aware(datetime.combine(month_start, datetime.min.time()))
        filters = parse_date_filters(request.query_params, default_current_month=True)
        kpis = platform_appointment_kpis(filters)

        return Response(
            {
                "active_subscriptions": ClinicSubscription.objects.filter(
                    status=ClinicSubscription.Status.ACTIVE,
                    is_active=True,
                    start_date__lte=today,
                    end_date__gte=today,
                ).count(),
                "pending_requests": PurchaseRequest.objects.filter(
                    status=PurchaseRequest.Status.PENDING
                ).count(),
                "total_packages": Package.objects.filter(is_active=True).count(),
                "total_clinics": Clinic.objects.filter(is_active=True).count(),
                "cash_collected_month": str(cash_collected_since(month_start_dt)),
                "recent_payments": PaymentSerializer(
                    Payment.objects.select_related("clinic", "recorded_by").order_by(
                        "-paid_at"
                    )[:5],
                    many=True,
                ).data,
                "pending_request_list": PurchaseRequestSerializer(
                    PurchaseRequest.objects.filter(status=PurchaseRequest.Status.PENDING)
                    .select_related("clinic", "package", "requested_by")
                    .order_by("-created_at")[:5],
                    many=True,
                ).data,
                # Appointment analytics (backward-compatible additions)
                "total_appointments": kpis["total_appointments"],
                "status_counts": kpis["status_counts"],
                "active_doctors": kpis["active_doctors"],
                "clinic_rankings": kpis["clinic_rankings"],
                "analytics_filters": {
                    "date_from": filters["date_from"].isoformat()
                    if filters.get("date_from")
                    else None,
                    "date_to": filters["date_to"].isoformat()
                    if filters.get("date_to")
                    else None,
                    "today": bool(filters.get("today")),
                },
            }
        )


class SuperadminClinicAnalyticsListView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        filters = parse_date_filters(request.query_params, default_current_month=True)
        kpis = platform_appointment_kpis(filters)
        return Response(
            {
                "filters": {
                    "date_from": filters["date_from"].isoformat()
                    if filters.get("date_from")
                    else None,
                    "date_to": filters["date_to"].isoformat()
                    if filters.get("date_to")
                    else None,
                    "today": bool(filters.get("today")),
                },
                "total_appointments": kpis["total_appointments"],
                "clinics": kpis["clinic_rankings"],
            }
        )


class SuperadminClinicAnalyticsDetailView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request, pk: int):
        clinic = Clinic.objects.filter(pk=pk).first()
        if clinic is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        filters = parse_date_filters(request.query_params, default_current_month=True)
        payload = clinic_snapshot(clinic, filters)
        payload["city"] = clinic.city or ""
        payload["area"] = clinic.area or ""
        payload["is_active"] = clinic.is_active
        return Response(payload)


class PackageListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = PackageSerializer
    queryset = Package.objects.select_related("clinic").all()

    def get_queryset(self):
        qs = super().get_queryset()
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        active = self.request.query_params.get("is_active")
        if active is not None:
            qs = qs.filter(is_active=active.lower() in ("1", "true", "yes"))
        return qs.order_by("-created_at", "-id")


class PackageDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = PackageSerializer
    queryset = Package.objects.all()
    lookup_field = "uuid"

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            # Soft-deactivate when package has subscription/request history
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])


class SuperadminClinicListView(generics.ListCreateAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = ClinicBillingSerializer
    queryset = Clinic.objects.all()

    def get_queryset(self):
        qs = super().get_queryset()
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(
                Q(name__icontains=q)
                | Q(city__icontains=q)
                | Q(phone__icontains=q)
                | Q(owner_name__icontains=q)
            )
        active = self.request.query_params.get("is_active")
        if active is None:
            qs = qs.filter(is_active=True)
        else:
            qs = qs.filter(is_active=active.lower() in ("1", "true", "yes"))
        # Prefetch related rows used by ClinicBillingSerializer method fields
        # so list pages avoid per-clinic query fan-out.
        return qs.prefetch_related(
            "clinic_admins__user",
            "subscriptions__package",
            "invoices__package",
            "invoices__subscription",
            "ledger_entries",
            "payments",
        ).order_by("-created_at", "-id")


class SuperadminClinicDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = ClinicBillingSerializer
    queryset = Clinic.objects.all()

    def perform_destroy(self, instance):
        # Soft-deactivate to avoid breaking FK history (doctors, appts, billing).
        instance.is_active = False
        instance.save(update_fields=["is_active"])


class ClinicAdminCreateView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request):
        serializer = ClinicAdminCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = serializer.save()
        return Response(
            ClinicAdminProfileSerializer(profile).data,
            status=status.HTTP_201_CREATED,
        )


class PurchaseRequestListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = PurchaseRequestSerializer

    def get_queryset(self):
        qs = PurchaseRequest.objects.select_related(
            "clinic", "package", "requested_by", "reviewed_by"
        )
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(
                Q(clinic__name__icontains=q) | Q(package__name__icontains=q)
            )
        return qs


class PurchaseRequestApproveView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, uuid):
        try:
            purchase_request = PurchaseRequest.objects.select_related(
                "clinic", "package"
            ).get(uuid=uuid)
        except PurchaseRequest.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = ApprovePurchaseSerializer(
            data=request.data,
            context={"request": request, "purchase_request": purchase_request},
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "invoice": InvoiceSerializer(result["invoice"]).data,
                "subscription": ClinicSubscriptionSerializer(result["subscription"]).data,
            }
        )


class PurchaseRequestRejectView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, uuid):
        try:
            purchase_request = PurchaseRequest.objects.get(uuid=uuid)
        except PurchaseRequest.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = RejectPurchaseSerializer(
            data=request.data,
            context={"request": request, "purchase_request": purchase_request},
        )
        serializer.is_valid(raise_exception=True)
        try:
            updated = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(PurchaseRequestSerializer(updated).data)


class DirectAssignView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request):
        serializer = DirectAssignSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "subscription": ClinicSubscriptionSerializer(result["subscription"]).data,
            },
            status=status.HTTP_201_CREATED,
        )


class SuperadminInvoiceListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = InvoiceSerializer

    def get_queryset(self):
        qs = Invoice.objects.select_related("clinic", "package", "subscription")
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(
                Q(clinic__name__icontains=q) | Q(package__name__icontains=q)
            )
        return qs


class SuperadminInvoiceMarkPaidView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, uuid):
        try:
            invoice = Invoice.objects.select_related(
                "clinic", "package", "subscription", "purchase_request"
            ).get(uuid=uuid)
        except Invoice.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = MarkInvoicePaidSerializer(
            data=request.data,
            context={"request": request, "invoice": invoice},
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "invoice": InvoiceSerializer(result["invoice"]).data,
                "payment": PaymentSerializer(result["payment"]).data,
                "subscription": ClinicSubscriptionSerializer(result["subscription"]).data,
            }
        )


class SubscriptionListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = ClinicSubscriptionSerializer

    def get_queryset(self):
        qs = ClinicSubscription.objects.select_related("clinic", "package")
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs


class PaymentListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = PaymentSerializer

    def get_queryset(self):
        qs = Payment.objects.select_related("clinic", "recorded_by")
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(clinic__name__icontains=q)
        return qs


class LedgerListView(generics.ListAPIView):
    permission_classes = [IsSuperAdmin]
    serializer_class = LedgerEntrySerializer

    def get_queryset(self):
        qs = LedgerEntry.objects.select_related("clinic", "created_by")
        clinic_id = self.request.query_params.get("clinic")
        if clinic_id:
            qs = qs.filter(clinic_id=clinic_id)
        return qs

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        clinic_id = request.query_params.get("clinic")
        balance = None
        active_sub = None
        payment_summary = None
        if clinic_id:
            try:
                clinic = Clinic.objects.get(pk=clinic_id)
                balance = str(clinic_ledger_balance(clinic))
                active_sub = active_subscription_summary(clinic)
                payment_summary = clinic_payment_summary(clinic)
            except Clinic.DoesNotExist:
                balance = None
                active_sub = None
                payment_summary = None
        if isinstance(response.data, dict):
            response.data["ledger_balance"] = balance
            response.data["active_subscription"] = active_sub
            response.data["payment_summary"] = payment_summary
        else:
            response.data = {
                "results": response.data,
                "ledger_balance": balance,
                "active_subscription": active_sub,
                "payment_summary": payment_summary,
                "count": len(response.data),
                "next": None,
                "previous": None,
            }
        return response


class LedgerAdjustmentView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request):
        serializer = LedgerAdjustmentSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        entry = serializer.save()
        return Response(LedgerEntrySerializer(entry).data, status=status.HTTP_201_CREATED)


# --- Clinic portal ---


def _clinic_for(request):
    return request.user.clinic_admin_profile.clinic


class ClinicDashboardView(APIView):
    """Clinic Admin high-level appointment analytics (readable even if package locked)."""

    permission_classes = [IsClinicAdmin]

    def get(self, request):
        clinic = _clinic_for(request)
        filters = parse_date_filters(request.query_params, default_current_month=True)
        return Response(clinic_snapshot(clinic, filters))


class ClinicMeView(APIView):
    permission_classes = [IsClinicAdmin]

    def get(self, request):
        clinic = _clinic_for(request)
        data = ClinicBillingSerializer(clinic).data
        data["ledger_balance"] = str(clinic_ledger_balance(clinic))
        access = clinic_access_state(clinic)
        data.update(access)
        return Response(data)


class ClinicPackageListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = PackageSerializer

    def get_queryset(self):
        return (
            Package.objects.filter(
                is_active=True, clinic=_clinic_for(self.request)
            )
            .select_related("clinic")
            .order_by("-created_at", "-id")
        )


class ClinicOfferListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = ClinicSubscriptionSerializer

    def get_queryset(self):
        clinic = _clinic_for(self.request)
        status_filter = self.request.query_params.get("status") or (
            ClinicSubscription.Status.PENDING_CLINIC
        )
        return ClinicSubscription.objects.filter(
            clinic=clinic, status=status_filter, is_active=True
        ).select_related("clinic", "package")


class ClinicOfferAcceptView(APIView):
    permission_classes = [IsClinicAdmin]

    def post(self, request, uuid):
        try:
            subscription = ClinicSubscription.objects.select_related(
                "clinic", "package"
            ).get(uuid=uuid, clinic=_clinic_for(request))
        except ClinicSubscription.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = AcceptOfferSerializer(
            data=request.data or {},
            context={"request": request, "subscription": subscription},
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "subscription": ClinicSubscriptionSerializer(result["subscription"]).data,
                "invoice": InvoiceSerializer(result["invoice"]).data,
            }
        )


class ClinicOfferRejectView(APIView):
    permission_classes = [IsClinicAdmin]

    def post(self, request, uuid):
        try:
            subscription = ClinicSubscription.objects.get(
                uuid=uuid, clinic=_clinic_for(request)
            )
        except ClinicSubscription.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = RejectOfferSerializer(
            data=request.data or {},
            context={"request": request, "subscription": subscription},
        )
        serializer.is_valid(raise_exception=True)
        try:
            updated = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ClinicSubscriptionSerializer(updated).data)


class ClinicInvoiceListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = InvoiceSerializer

    def get_queryset(self):
        qs = Invoice.objects.filter(clinic=_clinic_for(self.request)).select_related(
            "clinic", "package", "subscription"
        )
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs


class ClinicInvoiceSubmitPaymentView(APIView):
    permission_classes = [IsClinicAdmin]

    def post(self, request, uuid):
        try:
            invoice = Invoice.objects.select_related("clinic", "package").get(
                uuid=uuid, clinic=_clinic_for(request)
            )
        except Invoice.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = SubmitInvoicePaymentSerializer(
            data=request.data,
            context={"request": request, "invoice": invoice},
        )
        serializer.is_valid(raise_exception=True)
        try:
            updated = serializer.save()
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(InvoiceSerializer(updated).data)


class ClinicPurchaseRequestListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsClinicAdmin]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return PurchaseRequestCreateSerializer
        return PurchaseRequestSerializer

    def get_queryset(self):
        clinic = _clinic_for(self.request)
        return PurchaseRequest.objects.filter(clinic=clinic).select_related(
            "clinic", "package", "requested_by"
        )

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["clinic"] = _clinic_for(self.request)
        return ctx

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        return Response(
            PurchaseRequestSerializer(obj).data, status=status.HTTP_201_CREATED
        )


class ClinicSubscriptionListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = ClinicSubscriptionSerializer

    def get_queryset(self):
        return ClinicSubscription.objects.filter(
            clinic=_clinic_for(self.request)
        ).select_related("clinic", "package")


class ClinicPaymentListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = PaymentSerializer

    def get_queryset(self):
        return Payment.objects.filter(clinic=_clinic_for(self.request)).select_related(
            "clinic", "recorded_by"
        )


class ClinicLedgerListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = LedgerEntrySerializer

    def get_queryset(self):
        return LedgerEntry.objects.filter(
            clinic=_clinic_for(self.request)
        ).select_related("clinic", "created_by")

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        clinic = _clinic_for(request)
        balance = str(clinic_ledger_balance(clinic))
        active_sub = active_subscription_summary(clinic)
        payment_summary = clinic_payment_summary(clinic)
        if isinstance(response.data, dict):
            response.data["ledger_balance"] = balance
            response.data["active_subscription"] = active_sub
            response.data["payment_summary"] = payment_summary
        else:
            response.data = {
                "results": response.data,
                "ledger_balance": balance,
                "active_subscription": active_sub,
                "payment_summary": payment_summary,
                "count": len(response.data),
                "next": None,
                "previous": None,
            }
        return response


def _clinic_doctors_qs(request):
    clinic = _clinic_for(request)
    return (
        DoctorProfile.objects.filter(
            doctor_clinics__clinic=clinic,
        )
        .select_related("user", "clinic")
        .prefetch_related(
            "specialities",
            "subscriptions",
            "bank_accounts",
            Prefetch(
                "doctor_clinics",
                queryset=DoctorClinic.objects.filter(clinic=clinic),
                to_attr="_clinic_links_for_request",
            ),
        )
        .distinct()
    )


class ClinicSpecialityListView(generics.ListAPIView):
    permission_classes = [IsClinicAdmin]
    serializer_class = SpecialitySerializer

    def get_queryset(self):
        return Speciality.objects.filter(is_active=True).order_by("name")


class ClinicDoctorListView(generics.ListCreateAPIView):
    """Clinic-scoped doctor roster: list + create."""

    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ClinicDoctorCreateSerializer
        return ClinicDoctorListSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["clinic"] = _clinic_for(self.request)
        return ctx

    def get_queryset(self):
        qs = _clinic_doctors_qs(self.request).filter(is_active=True)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(
                Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(user__email__icontains=q)
            )
        speciality = self.request.query_params.get("speciality")
        if speciality:
            qs = qs.filter(specialities__id=speciality)
        return qs.distinct()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        doctor = serializer.save()
        return Response(
            DoctorProfileSerializer(doctor, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ClinicDoctorDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Clinic-scoped doctor detail: retrieve, update, unlink (delete)."""

    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]
    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return _clinic_doctors_qs(self.request)

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return ClinicDoctorUpdateSerializer
        return ClinicDoctorDetailSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["clinic"] = _clinic_for(self.request)
        ctx["date_filters"] = parse_date_filters(
            self.request.query_params, default_current_month=False
        )
        if self.request.method == "PATCH":
            ctx["doctor"] = self.get_object()
        return ctx

    def update(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        doctor = serializer.save()
        detail = ClinicDoctorDetailSerializer(
            doctor,
            context={
                "request": request,
                "clinic": _clinic_for(request),
                "date_filters": parse_date_filters(
                    request.query_params, default_current_month=False
                ),
            },
        )
        return Response(detail.data)

    def destroy(self, request, *args, **kwargs):
        doctor = self.get_object()
        clinic = _clinic_for(request)
        deleted, _ = DoctorClinic.objects.filter(doctor=doctor, clinic=clinic).delete()
        if not deleted:
            return Response(
                {"detail": "Doctor is not linked to this clinic."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class ClinicDoctorImportTemplateView(APIView):
    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]

    def get(self, request):
        data = build_import_template_bytes()
        response = HttpResponse(
            data,
            content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            'attachment; filename="clinic_doctors_import_template.xlsx"'
        )
        return response


class ClinicDoctorImportView(APIView):
    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response(
                {"detail": "Upload a .xlsx or .csv file as 'file'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        clinic = _clinic_for(request)
        result = import_doctors_for_clinic(clinic, uploaded)
        return Response(result, status=status.HTTP_200_OK)


def _clinic_appointments_qs(request):
    return (
        Appointment.objects.filter(clinic=_clinic_for(request))
        .select_related("patient", "doctor", "clinic")
        .annotate(_attachment_count=Count("attachments"))
    )


class ClinicAppointmentListView(generics.ListCreateAPIView):
    """Clinic-scoped appointments: list + create."""

    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ClinicAppointmentCreateSerializer
        return AppointmentSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["clinic"] = _clinic_for(self.request)
        return ctx

    def get_queryset(self):
        qs = _clinic_appointments_qs(self.request)
        status_param = self.request.query_params.get("status")
        doctor = self.request.query_params.get("doctor")
        patient = self.request.query_params.get("patient")
        q = self.request.query_params.get("q")
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        today = self.request.query_params.get("today")
        if today and today.lower() in ("1", "true", "yes"):
            qs = qs.filter(token_date=timezone.localdate())
        if status_param:
            qs = qs.filter(status=status_param)
        if doctor:
            qs = qs.filter(doctor_id=doctor)
        if patient:
            qs = qs.filter(patient_id=patient)
        if date_from:
            qs = qs.filter(token_date__gte=date_from)
        if date_to:
            qs = qs.filter(token_date__lte=date_to)
        if q:
            qs = qs.filter(
                Q(patient__name__icontains=q)
                | Q(patient__phone__icontains=q)
                | Q(doctor__first_name__icontains=q)
                | Q(doctor__last_name__icontains=q)
            )
        return qs.order_by("-created_at", "-id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = serializer.save()
        return Response(
            AppointmentSerializer(appointment, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ClinicAppointmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Clinic-scoped appointment detail: retrieve, update, delete."""

    permission_classes = [IsClinicAdmin, HasActiveClinicPackage]
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return ClinicAppointmentUpdateSerializer
        return AppointmentDetailSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["clinic"] = _clinic_for(self.request)
        return ctx

    def get_queryset(self):
        return _clinic_appointments_qs(self.request).prefetch_related("attachments")

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        appointment = serializer.save()
        return Response(
            AppointmentDetailSerializer(
                appointment, context={"request": request}
            ).data
        )
