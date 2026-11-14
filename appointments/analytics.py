"""Shared appointment analytics helpers for clinic + superadmin dashboards."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db.models import Count, QuerySet
from django.utils.dateparse import parse_date

from appointments.models import Appointment
from appointments.services import pakistan_today
from catalog.models import Clinic, DoctorClinic, DoctorProfile


def parse_date_filters(
    query_params,
    *,
    default_current_month: bool = True,
) -> dict[str, Any]:
    """
    Parse date_from / date_to / today from query params.

    Default (when no date params): current calendar month in Asia/Karachi.
    `today=1` restricts to pakistan_today() only.
    """
    today_flag = str(query_params.get("today") or "").lower() in ("1", "true", "yes")
    raw_from = (query_params.get("date_from") or "").strip()
    raw_to = (query_params.get("date_to") or "").strip()

    if today_flag:
        day = pakistan_today()
        return {"date_from": day, "date_to": day, "today": True}

    date_from = parse_date(raw_from) if raw_from else None
    date_to = parse_date(raw_to) if raw_to else None

    if date_from is None and date_to is None and default_current_month:
        day = pakistan_today()
        date_from = day.replace(day=1)
        if day.month == 12:
            next_month = date(day.year + 1, 1, 1)
        else:
            next_month = date(day.year, day.month + 1, 1)
        date_to = next_month - timedelta(days=1)

    return {
        "date_from": date_from,
        "date_to": date_to,
        "today": False,
    }


def apply_date_filters(
    qs: QuerySet,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    today: bool = False,
) -> QuerySet:
    if today:
        day = pakistan_today()
        return qs.filter(token_date=day)
    if date_from is not None:
        qs = qs.filter(token_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(token_date__lte=date_to)
    return qs


def status_counts(qs: QuerySet) -> dict[str, int]:
    rows = qs.values("status").annotate(c=Count("id"))
    out = {
        Appointment.Status.UPCOMING: 0,
        Appointment.Status.COMPLETED: 0,
        Appointment.Status.CANCELLED: 0,
        Appointment.Status.REJECTED: 0,
    }
    for row in rows:
        key = row["status"]
        if key in out:
            out[key] = int(row["c"])
    return out


def unique_patients(qs: QuerySet) -> int:
    return (
        qs.exclude(patient_id__isnull=True)
        .values("patient_id")
        .distinct()
        .count()
    )


def today_upcoming_count(clinic: Clinic | None = None, doctor: DoctorProfile | None = None) -> int:
    qs = Appointment.objects.filter(
        status=Appointment.Status.UPCOMING,
        token_date=pakistan_today(),
    )
    if clinic is not None:
        qs = qs.filter(clinic=clinic)
    if doctor is not None:
        qs = qs.filter(doctor=doctor)
    return qs.count()


def _doctor_display_name(doctor: DoctorProfile) -> str:
    return f"Dr. {doctor.full_name}".strip()


def doctor_contributions(clinic: Clinic, qs: QuerySet) -> dict[str, Any]:
    """
    Contribution rows for doctors linked to clinic, based on filtered qs
    (already clinic-scoped). Percentages use all-status totals.
    """
    total = qs.count()
    linked = (
        DoctorClinic.objects.filter(clinic=clinic, doctor__is_active=True)
        .select_related("doctor")
        .order_by("doctor__first_name", "doctor__last_name", "doctor_id")
    )
    linked_by_id = {link.doctor_id: link.doctor for link in linked}

    grouped = {
        row["doctor_id"]: int(row["c"])
        for row in qs.values("doctor_id").annotate(c=Count("id"))
    }

    # Per-doctor status breakdown in one query.
    status_by_doctor: dict[int, dict[str, int]] = {}
    for row in qs.values("doctor_id", "status").annotate(c=Count("id")):
        did = row["doctor_id"]
        bucket = status_by_doctor.setdefault(
            did,
            {
                Appointment.Status.UPCOMING: 0,
                Appointment.Status.COMPLETED: 0,
                Appointment.Status.CANCELLED: 0,
                Appointment.Status.REJECTED: 0,
            },
        )
        if row["status"] in bucket:
            bucket[row["status"]] = int(row["c"])

    contributions: list[dict[str, Any]] = []
    for doctor_id, doctor in linked_by_id.items():
        count = grouped.get(doctor_id, 0)
        percentage = round(100.0 * count / total, 1) if total else 0.0
        contributions.append(
            {
                "doctor_uuid": str(doctor.uuid),
                "doctor_id": doctor_id,
                "name": _doctor_display_name(doctor),
                "appointment_count": count,
                "percentage": percentage,
                "status_counts": status_by_doctor.get(
                    doctor_id,
                    {
                        Appointment.Status.UPCOMING: 0,
                        Appointment.Status.COMPLETED: 0,
                        Appointment.Status.CANCELLED: 0,
                        Appointment.Status.REJECTED: 0,
                    },
                ),
            }
        )

    contributions.sort(key=lambda r: (-r["appointment_count"], r["name"]))

    with_appts = [r for r in contributions if r["appointment_count"] > 0]
    zero = [
        {"name": r["name"], "doctor_uuid": r["doctor_uuid"]}
        for r in contributions
        if r["appointment_count"] == 0
    ]

    top = with_appts[0] if with_appts else None
    lowest = with_appts[-1] if with_appts else None

    def _compact(row: dict | None) -> dict | None:
        if row is None:
            return None
        return {
            "name": row["name"],
            "doctor_uuid": row["doctor_uuid"],
            "appointment_count": row["appointment_count"],
            "percentage": row["percentage"],
        }

    return {
        "doctor_contributions": contributions,
        "top_doctor": _compact(top),
        "lowest_doctor": _compact(lowest),
        "doctors_with_zero_appointments": zero,
    }


def clinic_appointments_qs(clinic: Clinic, filters: dict[str, Any] | None = None) -> QuerySet:
    qs = Appointment.objects.filter(clinic=clinic)
    filters = filters or {}
    return apply_date_filters(
        qs,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        today=bool(filters.get("today")),
    )


def clinic_snapshot(clinic: Clinic, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    filters = filters or {}
    qs = clinic_appointments_qs(clinic, filters)
    contrib = doctor_contributions(clinic, qs)
    total_doctors = DoctorClinic.objects.filter(
        clinic=clinic, doctor__is_active=True
    ).count()

    return {
        "clinic_id": clinic.id,
        "clinic_name": clinic.name,
        "filters": {
            "date_from": filters["date_from"].isoformat()
            if filters.get("date_from")
            else None,
            "date_to": filters["date_to"].isoformat() if filters.get("date_to") else None,
            "today": bool(filters.get("today")),
        },
        "total_doctors": total_doctors,
        "total_appointments": qs.count(),
        "unique_patients": unique_patients(qs),
        "today_upcoming": today_upcoming_count(clinic=clinic),
        "status_counts": status_counts(qs),
        "top_doctor": contrib["top_doctor"],
        "lowest_doctor": contrib["lowest_doctor"],
        "doctors_with_zero_appointments": contrib["doctors_with_zero_appointments"],
        "doctor_contributions": contrib["doctor_contributions"],
    }


def clinic_rankings(
    filters: dict[str, Any] | None = None,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    filters = filters or {}
    qs = Appointment.objects.filter(clinic__isnull=False)
    qs = apply_date_filters(
        qs,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        today=bool(filters.get("today")),
    )
    total = qs.count()
    rows = (
        qs.values("clinic_id", "clinic__name")
        .annotate(appointment_count=Count("id"))
        .order_by("-appointment_count", "clinic__name")
    )
    if limit is not None:
        rows = rows[:limit]

    doctor_counts = {
        row["clinic_id"]: int(row["c"])
        for row in DoctorClinic.objects.filter(doctor__is_active=True)
        .values("clinic_id")
        .annotate(c=Count("id"))
    }

    out: list[dict[str, Any]] = []
    for row in rows:
        count = int(row["appointment_count"])
        cid = row["clinic_id"]
        out.append(
            {
                "clinic_id": cid,
                "name": row["clinic__name"],
                "appointment_count": count,
                "percentage": round(100.0 * count / total, 1) if total else 0.0,
                "doctors_count": doctor_counts.get(cid, 0),
            }
        )
    return out


def platform_appointment_kpis(filters: dict[str, Any] | None = None) -> dict[str, Any]:
    filters = filters or {}
    qs = Appointment.objects.all()
    qs = apply_date_filters(
        qs,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        today=bool(filters.get("today")),
    )
    return {
        "total_appointments": qs.count(),
        "status_counts": status_counts(qs),
        "active_doctors": DoctorProfile.objects.filter(is_active=True).count(),
        "clinic_rankings": clinic_rankings(filters, limit=10),
    }


def doctor_clinic_stats(
    doctor: DoctorProfile,
    clinic: Clinic,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Full-aggregate stats for one doctor at one clinic (not capped by recent list)."""
    filters = filters or {}
    qs = Appointment.objects.filter(doctor=doctor, clinic=clinic)
    qs = apply_date_filters(
        qs,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        today=bool(filters.get("today")),
    )
    counts = status_counts(qs)
    clinic_total = clinic_appointments_qs(clinic, filters).count()
    doctor_total = qs.count()
    percentage = (
        round(100.0 * doctor_total / clinic_total, 1) if clinic_total else 0.0
    )
    return {
        "status_counts": counts,
        "upcoming_count": counts[Appointment.Status.UPCOMING],
        "completed_count": counts[Appointment.Status.COMPLETED],
        "cancelled_count": counts[Appointment.Status.CANCELLED],
        "rejected_count": counts[Appointment.Status.REJECTED],
        "total_appointments": doctor_total,
        "unique_patients": unique_patients(qs),
        "today_upcoming": today_upcoming_count(clinic=clinic, doctor=doctor),
        "contribution_percentage": percentage,
    }
