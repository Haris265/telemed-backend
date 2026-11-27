"""Open-slot helpers for clinic portal bot booking."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from appointments.services import (
    format_clock,
    open_slot_options,
    upcoming_available_dates,
)
from billing.clinic_doctors import WEEKDAY_LABELS, build_availability
from catalog.models import Clinic, DoctorProfile
from clinic_bot.formatting import format_pk_time
from patients.serializers import normalize_phone


def normalize_patient_phone(raw: str | None) -> str | None:
    """Digits-only phone; None if fewer than 10 digits after normalize.

    Strips a leading country code 92 when the remaining local number is >= 10.
    """
    if raw is None:
        return None
    digits = normalize_phone(str(raw))
    if not digits:
        return None
    if digits.startswith("92") and len(digits) >= 12:
        digits = digits[2:]
        if not digits.startswith("0") and len(digits) == 10:
            digits = "0" + digits
    if len(digits) < 10:
        return None
    return digits


def clinic_doctor(clinic: Clinic, doctor_id: int) -> DoctorProfile | None:
    return (
        DoctorProfile.objects.filter(
            pk=doctor_id,
            is_active=True,
            doctor_clinics__clinic=clinic,
        )
        .distinct()
        .first()
    )


def parse_slot_time(value: str | time | None) -> time | None:
    if value is None or value == "":
        return None
    if isinstance(value, time):
        return value
    text = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M %p", "%I:%M%p", "%I %p"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    # tolerate "9:15 AM" with extra spaces
    compact = " ".join(text.upper().replace(".", "").split())
    for fmt in ("%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(compact, fmt).time()
        except ValueError:
            continue
    return None


def normalize_slot_key(value: str | time | None) -> str | None:
    t = parse_slot_time(value) if not isinstance(value, time) else value
    if t is None and isinstance(value, str) and len(value) >= 5:
        # already HH:MM:SS?
        parts = value.strip().split(":")
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                h, m = int(parts[0]), int(parts[1])
                s = int(parts[2]) if len(parts) > 2 else 0
                t = time(h, m, s)
            except ValueError:
                return None
    if t is None:
        return None
    return t.strftime("%H:%M:%S")


def schedule_payload(doctor: DoctorProfile, clinic: Clinic) -> dict[str, Any]:
    raw = build_availability(doctor, clinic)
    weekly = []
    for row in raw.get("weekly") or []:
        weekly.append(
            {
                "weekday": row["weekday"],
                "weekday_label": row.get("weekday_label")
                or WEEKDAY_LABELS.get(row["weekday"], str(row["weekday"])),
                "start": format_pk_time(row["start_time"]),
                "end": format_pk_time(row["end_time"]),
                "start_raw": row["start_time"],
                "end_raw": row["end_time"],
            }
        )
    overrides = []
    for row in raw.get("date_overrides") or []:
        overrides.append(
            {
                "date": row.get("specific_date"),
                "weekday_label": row.get("weekday_label"),
                "start": format_pk_time(row["start_time"]),
                "end": format_pk_time(row["end_time"]),
            }
        )
    return {
        "doctor_id": doctor.id,
        "doctor_name": doctor.full_name,
        "session_minutes": doctor.session_time,
        "weekly": weekly,
        "date_overrides": overrides,
    }


def open_slots_for_doctor(
    doctor: DoctorProfile,
    clinic: Clinic,
    *,
    on_date: str | None = None,
    days: int = 7,
    max_slots_per_day: int = 24,
) -> list[dict[str, Any]]:
    options = upcoming_available_dates(
        doctor, clinic=clinic, days_ahead=max(days, 14), limit=max(days, 14)
    )
    if on_date:
        options = [o for o in options if o.get("date") == on_date]
        if not options:
            # Still try to build open list if date is in range but filtered out
            return []
    result: list[dict[str, Any]] = []
    for opt in options[:days]:
        slots = open_slot_options(doctor, opt)[:max_slots_per_day]
        if not slots and on_date is None:
            continue
        result.append(
            {
                "date": opt["date"],
                "date_label": opt.get("label") or opt["date"],
                "timing": opt.get("timing") or "",
                "slots": [
                    {
                        "time": s["time"],
                        "label": s.get("label") or format_clock(
                            parse_slot_time(s["time"]) or time(0, 0)
                        ),
                    }
                    for s in slots
                ],
            }
        )
        if on_date:
            break
    return result


def slot_buttons_from_days(
    days: list[dict[str, Any]],
    *,
    doctor_id: int,
    single_day: bool = True,
) -> list[dict[str, Any]]:
    """Build UI chip buttons. Default: only the first day that has slots.

    Flattening many days makes identical time labels look duplicated in the chat UI.
    """
    buttons: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    source_days = days
    if single_day:
        source_days = []
        for day in days:
            if day.get("slots"):
                source_days = [day]
                break
    for day in source_days:
        for slot in day.get("slots") or []:
            key = (str(day["date"]), str(slot["time"]))
            if key in seen:
                continue
            seen.add(key)
            buttons.append(
                {
                    "label": slot.get("label") or slot["time"],
                    "date": day["date"],
                    "time": slot["time"],
                    "doctor_id": doctor_id,
                }
            )
    return buttons[:40]


def verify_slot_open(
    doctor: DoctorProfile,
    clinic: Clinic,
    token_date: str | date,
    slot_time: str | time,
) -> tuple[bool, list[str]]:
    date_key = (
        token_date
        if isinstance(token_date, str)
        else token_date.isoformat()
    )
    want = normalize_slot_key(slot_time)
    days = open_slots_for_doctor(doctor, clinic, on_date=date_key, days=1)
    open_labels: list[str] = []
    open_keys: set[str] = set()
    for day in days:
        for s in day.get("slots") or []:
            open_keys.add(s["time"])
            open_labels.append(s.get("label") or s["time"])
    if want and want in open_keys:
        return True, open_labels
    return False, open_labels
