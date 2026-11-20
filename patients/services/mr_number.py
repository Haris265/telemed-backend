"""Platform-wide Medical Record (MR) number allocation."""

from __future__ import annotations

import re

from django.db import IntegrityError, transaction

from patients.models import PatientProfile

MR_PREFIX = "MR-"
_MR_RE = re.compile(r"^MR-(\d+)$")


def format_mr_number(n: int) -> str:
    width = max(6, len(str(n)))
    return f"{MR_PREFIX}{n:0{width}d}"


def _max_mr_suffix_locked() -> int:
    """Return max numeric suffix among existing MR numbers (rows locked)."""
    max_n = 0
    qs = (
        PatientProfile.objects.select_for_update()
        .exclude(mr_number__isnull=True)
        .exclude(mr_number="")
        .filter(mr_number__startswith=MR_PREFIX)
        .only("mr_number")
    )
    for row in qs:
        match = _MR_RE.match(row.mr_number or "")
        if match:
            max_n = max(max_n, int(match.group(1)))
    return max_n


@transaction.atomic
def allocate_mr_number() -> str:
    return format_mr_number(_max_mr_suffix_locked() + 1)


def ensure_mr_number(patient: PatientProfile) -> PatientProfile:
    """Idempotent: assign MR if missing and persist."""
    if (patient.mr_number or "").strip():
        return patient
    for _ in range(5):
        try:
            with transaction.atomic():
                # Re-read under lock if already saved
                if patient.pk:
                    locked = (
                        PatientProfile.objects.select_for_update()
                        .filter(pk=patient.pk)
                        .first()
                    )
                    if locked and (locked.mr_number or "").strip():
                        patient.mr_number = locked.mr_number
                        return patient
                mr = allocate_mr_number()
                patient.mr_number = mr
                if patient.pk:
                    PatientProfile.objects.filter(pk=patient.pk).update(mr_number=mr)
                else:
                    patient.save()
                return patient
        except IntegrityError:
            continue
    raise IntegrityError("Could not allocate a unique MR number.")


def create_patient(*, phone: str, name: str, **kwargs) -> PatientProfile:
    """Create a patient with a freshly allocated MR number."""
    kwargs.pop("mr_number", None)
    for _ in range(5):
        try:
            with transaction.atomic():
                mr = allocate_mr_number()
                return PatientProfile.objects.create(
                    phone=phone,
                    name=name,
                    mr_number=mr,
                    **kwargs,
                )
        except IntegrityError:
            continue
    raise IntegrityError("Could not create patient with a unique MR number.")
