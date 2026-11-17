"""Shared rules for whether a doctor can accept new bookings at a clinic."""

from __future__ import annotations

from datetime import date

from django.db.models import Q
from django.utils import timezone

from catalog.models import Clinic, DoctorClinic, DoctorProfile


def doctor_clinic_link(
    doctor: DoctorProfile | int,
    clinic: Clinic | int,
) -> DoctorClinic | None:
    doctor_id = doctor.pk if isinstance(doctor, DoctorProfile) else doctor
    clinic_id = clinic.pk if isinstance(clinic, Clinic) else clinic
    return (
        DoctorClinic.objects.filter(doctor_id=doctor_id, clinic_id=clinic_id)
        .select_related("doctor", "clinic")
        .first()
    )


def is_link_on_vacation(
    link: DoctorClinic,
    on_date: date | None = None,
) -> bool:
    """True when the clinic link is on vacation for ``on_date`` (default: today)."""
    if not link.on_vacation:
        return False
    day = on_date or timezone.localdate()
    start = link.vacation_from
    end = link.vacation_until
    if start is None and end is None:
        return True
    if start is None or end is None:
        # Incomplete range treated as not active until both dates are set.
        return False
    return start <= day <= end


def vacation_link_q(
    *,
    on_date: date | None = None,
    prefix: str = "",
) -> Q:
    """
    Q matching DoctorClinic rows that are effectively on vacation for ``on_date``.

    ``prefix`` is a related-name prefix, e.g. ``\"doctor_clinics__\"`` or
    ``\"doctors__doctor_clinics__\"``. Empty prefix means filtering DoctorClinic itself.
    """
    day = on_date or timezone.localdate()
    p = prefix
    return Q(**{f"{p}on_vacation": True}) & (
        Q(**{f"{p}vacation_from__isnull": True, f"{p}vacation_until__isnull": True})
        | Q(
            **{
                f"{p}vacation_from__lte": day,
                f"{p}vacation_until__gte": day,
            }
        )
    )


def not_on_vacation_q(
    *,
    on_date: date | None = None,
    prefix: str = "",
) -> Q:
    """Q matching rows that are NOT effectively on vacation for ``on_date``."""
    return ~vacation_link_q(on_date=on_date, prefix=prefix)


def is_doctor_bookable_at_clinic(
    doctor: DoctorProfile | int,
    clinic: Clinic | int,
    *,
    for_date: date | None = None,
) -> bool:
    """True when the doctor can be offered/booked at this clinic on ``for_date``."""
    link = doctor_clinic_link(doctor, clinic)
    if link is None:
        return False
    if not link.clinic.is_active:
        return False
    if not link.doctor.is_active:
        return False
    if is_link_on_vacation(link, for_date):
        return False
    return True


def vacation_block_message() -> str:
    return "That doctor is on vacation at this clinic and is not available for booking."
