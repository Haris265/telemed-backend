"""Billing test helpers."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from billing.models import ClinicSubscription, Package


def unlock_clinic(clinic, *, code: str | None = None) -> ClinicSubscription:
    """Give clinic an active paid package so HasActiveClinicPackage allows ops."""
    today = timezone.localdate()
    pkg_code = code or f"unlock-{clinic.id}"
    pkg = Package.objects.create(
        name=f"Unlock {clinic.name}",
        code=pkg_code,
        clinic=clinic,
        price=Decimal("1000.00"),
        duration_days=30,
        is_active=True,
    )
    return ClinicSubscription.objects.create(
        clinic=clinic,
        package=pkg,
        status=ClinicSubscription.Status.ACTIVE,
        is_active=True,
        start_date=today - timedelta(days=1),
        end_date=today + timedelta(days=30),
    )
