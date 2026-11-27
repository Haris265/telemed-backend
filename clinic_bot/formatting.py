"""Pakistan-local display helpers for clinic portal bot tool payloads."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from appointments.services import format_clock, pakistan_localtime


def format_pk_date(d: date | datetime | str | None) -> str:
    """e.g. 27 Nov 2026"""
    if d is None or d == "":
        return ""
    if isinstance(d, datetime):
        d = pakistan_localtime(d).date()
    elif isinstance(d, str):
        raw = d[:10]
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            return str(d)
    return d.strftime("%d %b %Y")


def format_pk_time(value: time | datetime | str | None) -> str:
    """e.g. 1:45 PM (Asia/Karachi)."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        return format_clock(pakistan_localtime(value).time())
    if isinstance(value, time):
        return format_clock(value)
    if isinstance(value, str):
        text = value.strip()
        # ISO datetime
        if "T" in text or text.endswith("Z") or "+" in text[10:]:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                return format_clock(pakistan_localtime(dt).time())
            except ValueError:
                pass
        # HH:MM or HH:MM:SS
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                return format_clock(datetime.strptime(text[:8], fmt).time())
            except ValueError:
                continue
        return text
    return str(value)


def appointment_brief(appt) -> dict[str, Any]:
    """Slim appointment dict with Pakistan display date/time for the LLM."""
    scheduled = getattr(appt, "scheduled_at", None)
    token_date = getattr(appt, "token_date", None)
    patient = getattr(appt, "patient", None)
    doctor = getattr(appt, "doctor", None)

    if scheduled is not None:
        time_display = format_pk_time(scheduled)
        date_display = format_pk_date(scheduled)
    else:
        time_display = ""
        date_display = format_pk_date(token_date)

    doctor_name = ""
    if doctor is not None:
        doctor_name = getattr(doctor, "full_name", None) or (
            f"{getattr(doctor, 'first_name', '')} {getattr(doctor, 'last_name', '')}".strip()
        )
        if doctor_name and not doctor_name.lower().startswith("dr"):
            doctor_name = f"Dr. {doctor_name}"

    token = getattr(appt, "token_code", None) or ""
    if not token:
        num = getattr(appt, "token_number", None)
        token = str(num) if num is not None else ""

    return {
        "id": getattr(appt, "id", None),
        "token": token,
        "patient": getattr(patient, "name", None) or "",
        "phone": getattr(patient, "phone", None) or "",
        "doctor": doctor_name,
        "date": date_display,
        "time": time_display,
        "status": getattr(appt, "status", None) or "",
    }
