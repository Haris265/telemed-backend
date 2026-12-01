"""Billing / packages / invoices tools for clinic portal bot."""

from __future__ import annotations

from pydantic import BaseModel, Field

from billing.models import ClinicSubscription, Invoice, LedgerEntry, Package, Payment, PurchaseRequest
from billing.serializers import (
    AcceptOfferSerializer,
    ClinicSubscriptionSerializer,
    InvoiceSerializer,
    LedgerEntrySerializer,
    PackageSerializer,
    PaymentSerializer,
    PurchaseRequestCreateSerializer,
    PurchaseRequestSerializer,
    RejectOfferSerializer,
    SubmitInvoicePaymentSerializer,
)
from billing.services import (
    active_subscription_summary,
    clinic_ledger_balance,
    clinic_payment_summary,
)
from clinic_bot.context import ClinicAdminContext


class EmptyArgs(BaseModel):
    pass


class LimitArgs(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class StatusLimitArgs(BaseModel):
    status: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class UuidArgs(BaseModel):
    uuid: str


class SubmitPaymentArgs(BaseModel):
    invoice_uuid: str
    notes: str = ""


class CreatePurchaseArgs(BaseModel):
    package_id: int
    notes: str = ""


class FakeRequest:
    """Minimal request stand-in for serializers that need request.user."""

    def __init__(self, user):
        self.user = user


def build_billing_tools(ctx: ClinicAdminContext):
    from . import err, ok, serializer_errors, wrap_tool

    clinic = ctx.clinic
    request = FakeRequest(ctx.user)

    def list_packages(limit: int = 20) -> str:
        qs = (
            Package.objects.filter(is_active=True, clinic=clinic)
            .select_related("clinic")
            .order_by("-created_at", "-id")[:limit]
        )
        return ok(PackageSerializer(qs, many=True).data)

    def list_offers(status: str | None = None, limit: int = 20) -> str:
        status_filter = status or ClinicSubscription.Status.PENDING_CLINIC
        qs = (
            ClinicSubscription.objects.filter(
                clinic=clinic, status=status_filter, is_active=True
            )
            .select_related("clinic", "package")[:limit]
        )
        return ok(ClinicSubscriptionSerializer(qs, many=True).data)

    def accept_offer(uuid: str) -> str:
        try:
            subscription = ClinicSubscription.objects.select_related(
                "clinic", "package"
            ).get(uuid=uuid, clinic=clinic)
        except ClinicSubscription.DoesNotExist:
            return err("not_found", "Offer not found.")
        ser = AcceptOfferSerializer(
            data={},
            context={"request": request, "subscription": subscription},
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        try:
            result = ser.save()
        except ValueError as exc:
            return err("validation_error", str(exc))
        return ok(
            {
                "subscription": ClinicSubscriptionSerializer(result["subscription"]).data,
                "invoice": InvoiceSerializer(result["invoice"]).data,
            }
        )

    def reject_offer(uuid: str) -> str:
        try:
            subscription = ClinicSubscription.objects.get(uuid=uuid, clinic=clinic)
        except ClinicSubscription.DoesNotExist:
            return err("not_found", "Offer not found.")
        ser = RejectOfferSerializer(
            data={},
            context={"request": request, "subscription": subscription},
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        try:
            updated = ser.save()
        except ValueError as exc:
            return err("validation_error", str(exc))
        return ok(ClinicSubscriptionSerializer(updated).data)

    def list_invoices(status: str | None = None, limit: int = 20) -> str:
        qs = Invoice.objects.filter(clinic=clinic).select_related(
            "clinic", "package", "subscription"
        )
        if status:
            qs = qs.filter(status=status)
        qs = qs[:limit]
        return ok(InvoiceSerializer(qs, many=True).data)

    def submit_invoice_payment(invoice_uuid: str, notes: str = "") -> str:
        try:
            invoice = Invoice.objects.select_related("clinic", "package").get(
                uuid=invoice_uuid, clinic=clinic
            )
        except Invoice.DoesNotExist:
            return err("not_found", "Invoice not found.")
        ser = SubmitInvoicePaymentSerializer(
            data={"notes": notes},
            context={"request": request, "invoice": invoice},
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        try:
            updated = ser.save()
        except ValueError as exc:
            return err("validation_error", str(exc))
        return ok(InvoiceSerializer(updated).data)

    def list_purchase_requests(limit: int = 20) -> str:
        qs = PurchaseRequest.objects.filter(clinic=clinic).select_related(
            "clinic", "package", "requested_by"
        )[:limit]
        return ok(PurchaseRequestSerializer(qs, many=True).data)

    def create_purchase_request(package_id: int, notes: str = "") -> str:
        ser = PurchaseRequestCreateSerializer(
            data={"package_id": package_id, "notes": notes},
            context={"clinic": clinic, "request": request},
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        obj = ser.save()
        return ok(PurchaseRequestSerializer(obj).data)

    def list_subscriptions(limit: int = 20) -> str:
        qs = ClinicSubscription.objects.filter(clinic=clinic).select_related(
            "clinic", "package"
        )[:limit]
        return ok(ClinicSubscriptionSerializer(qs, many=True).data)

    def list_payments(limit: int = 20) -> str:
        qs = Payment.objects.filter(clinic=clinic).select_related(
            "clinic", "recorded_by"
        )[:limit]
        return ok(PaymentSerializer(qs, many=True).data)

    def get_ledger(limit: int = 20) -> str:
        qs = LedgerEntry.objects.filter(clinic=clinic).select_related(
            "clinic", "created_by"
        )[:limit]
        return ok(
            {
                "results": LedgerEntrySerializer(qs, many=True).data,
                "ledger_balance": str(clinic_ledger_balance(clinic)),
                "active_subscription": active_subscription_summary(clinic),
                "payment_summary": clinic_payment_summary(clinic),
            }
        )

    return [
        wrap_tool(
            "list_packages",
            "List active billing packages available to this clinic.",
            LimitArgs,
            list_packages,
        ),
        wrap_tool(
            "list_offers",
            "List package offers/subscriptions (default: pending clinic acceptance).",
            StatusLimitArgs,
            list_offers,
        ),
        wrap_tool(
            "accept_offer",
            "Accept a pending package offer by subscription UUID (creates invoice).",
            UuidArgs,
            accept_offer,
        ),
        wrap_tool(
            "reject_offer",
            "Reject a pending package offer by subscription UUID.",
            UuidArgs,
            reject_offer,
        ),
        wrap_tool(
            "list_invoices",
            "List clinic invoices, optionally filtered by status.",
            StatusLimitArgs,
            list_invoices,
        ),
        wrap_tool(
            "submit_invoice_payment",
            "Submit payment for an invoice (notes only; slip upload is via portal UI).",
            SubmitPaymentArgs,
            submit_invoice_payment,
        ),
        wrap_tool(
            "list_purchase_requests",
            "List package purchase requests for this clinic.",
            LimitArgs,
            list_purchase_requests,
        ),
        wrap_tool(
            "create_purchase_request",
            "Request to purchase a package by package_id.",
            CreatePurchaseArgs,
            create_purchase_request,
        ),
        wrap_tool(
            "list_subscriptions",
            "List all clinic subscriptions/history.",
            LimitArgs,
            list_subscriptions,
        ),
        wrap_tool(
            "list_payments",
            "List recorded payments for this clinic.",
            LimitArgs,
            list_payments,
        ),
        wrap_tool(
            "get_ledger",
            "Get ledger entries plus balance and payment summary.",
            LimitArgs,
            get_ledger,
        ),
    ]
