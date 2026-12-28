"""Shared write helpers for DoctorAvailability (weekly + date overrides)."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from rest_framework.exceptions import ValidationError

from catalog.models import Clinic, DoctorAvailability, DoctorProfile
from catalog.serializers import DoctorAvailabilitySerializer


class AvailabilityWriteError(Exception):
    def __init__(self, message: str, *, code: str = "invalid_schedule"):
        self.message = message
        self.code = code
        super().__init__(message)


def parse_clock_time(value: Any) -> time:
    if isinstance(value, time):
        return value
    raw = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(raw, fmt).time()
        except ValueError:
            continue
    raise AvailabilityWriteError(
        f"Invalid time '{value}'. Use HH:MM or HH:MM:SS.",
        code="invalid_time",
    )


def parse_calendar_date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    raw = str(value).strip()[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise AvailabilityWriteError(
            "Invalid date. Use YYYY-MM-DD.",
            code="invalid_date",
        ) from exc


def _validate_window(
    *,
    clinic: Clinic,
    weekday: int,
    start_time: time,
    end_time: time,
    is_active: bool = True,
) -> dict[str, Any]:
    if weekday < 0 or weekday > 6:
        raise AvailabilityWriteError(
            "weekday must be 0 (Mon) through 6 (Sun).",
            code="invalid_weekday",
        )
    serializer = DoctorAvailabilitySerializer(
        data={
            "clinic": clinic.pk,
            "weekday": weekday,
            "start_time": start_time.strftime("%H:%M:%S"),
            "end_time": end_time.strftime("%H:%M:%S"),
            "is_active": is_active,
        }
    )
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        raise AvailabilityWriteError(
            str(exc.detail),
            code="invalid_schedule",
        ) from exc
    data = serializer.validated_data
    return {
        "weekday": data["weekday"],
        "start_time": data["start_time"],
        "end_time": data["end_time"],
        "is_active": data.get("is_active", True),
    }


def normalize_weekday_slot_payload(item: Any) -> Any:
    """Accept closed-day aliases (closed/is_closed/enabled) and missing times."""
    if not isinstance(item, dict):
        return item
    data = dict(item)
    if "is_active" not in data:
        if "closed" in data:
            data["is_active"] = not bool(data.get("closed"))
        elif "is_closed" in data:
            data["is_active"] = not bool(data.get("is_closed"))
        elif "enabled" in data:
            data["is_active"] = bool(data.get("enabled"))
    if not bool(data.get("is_active", True)):
        if not data.get("start_time"):
            data["start_time"] = "00:00:00"
        if not data.get("end_time"):
            data["end_time"] = "00:00:00"
    return data


def replace_weekly_availability(
    doctor: DoctorProfile,
    clinic: Clinic,
    slots: list[dict[str, Any]],
) -> list[DoctorAvailability]:
    """Replace recurring weekly windows; date overrides are kept."""
    if not isinstance(slots, list):
        raise AvailabilityWriteError("slots must be a list.")

    validated: list[dict[str, Any]] = []
    for item in slots:
        if not isinstance(item, dict):
            raise AvailabilityWriteError("Each slot must be an object.")
        item = normalize_weekday_slot_payload(item)
        start = parse_clock_time(item.get("start_time"))
        end = parse_clock_time(item.get("end_time"))
        weekday = int(item.get("weekday"))
        is_active = bool(item.get("is_active", True))
        row = _validate_window(
            clinic=clinic,
            weekday=weekday,
            start_time=start,
            end_time=end,
            is_active=is_active,
        )
        validated.append({**row, "specific_date": None})

    DoctorAvailability.objects.filter(
        doctor=doctor, clinic=clinic, specific_date__isnull=True
    ).delete()
    objs = [
        DoctorAvailability(doctor=doctor, clinic=clinic, **row) for row in validated
    ]
    DoctorAvailability.objects.bulk_create(objs)
    return list(
        DoctorAvailability.objects.filter(
            doctor=doctor, clinic=clinic, specific_date__isnull=True
        ).order_by("weekday", "start_time")
    )


def set_date_availability(
    doctor: DoctorProfile,
    clinic: Clinic,
    on_date: date | str,
    *,
    closed: bool = False,
    slots: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Set per-date override: closed, custom windows, or clear (fall back to weekly)."""
    specific_date = parse_calendar_date(on_date)
    weekday = specific_date.weekday()
    base_qs = DoctorAvailability.objects.filter(
        doctor=doctor,
        clinic=clinic,
        specific_date=specific_date,
    )

    if closed:
        base_qs.delete()
        marker = DoctorAvailability.objects.create(
            doctor=doctor,
            clinic=clinic,
            weekday=weekday,
            specific_date=specific_date,
            start_time=time(0, 0),
            end_time=time(0, 0),
            is_active=False,
        )
        return {
            "date": specific_date.isoformat(),
            "closed": True,
            "slots": [marker],
        }

    slot_list = slots if slots is not None else []
    if not isinstance(slot_list, list):
        raise AvailabilityWriteError("slots must be a list.")

    if not slot_list:
        base_qs.delete()
        return {
            "date": specific_date.isoformat(),
            "closed": False,
            "slots": [],
            "cleared": True,
        }

    validated: list[dict[str, Any]] = []
    for item in slot_list:
        if not isinstance(item, dict):
            raise AvailabilityWriteError("Each slot must be an object.")
        start = parse_clock_time(item.get("start_time"))
        end = parse_clock_time(item.get("end_time"))
        is_active = bool(item.get("is_active", True))
        row = _validate_window(
            clinic=clinic,
            weekday=weekday,
            start_time=start,
            end_time=end,
            is_active=is_active,
        )
        validated.append(
            {
                "weekday": weekday,
                "specific_date": specific_date,
                "start_time": row["start_time"],
                "end_time": row["end_time"],
                "is_active": row["is_active"],
            }
        )

    base_qs.delete()
    objs = [
        DoctorAvailability(doctor=doctor, clinic=clinic, **row) for row in validated
    ]
    DoctorAvailability.objects.bulk_create(objs)
    result = list(
        DoctorAvailability.objects.filter(
            doctor=doctor,
            clinic=clinic,
            specific_date=specific_date,
        ).order_by("start_time")
    )
    return {
        "date": specific_date.isoformat(),
        "closed": False,
        "slots": result,
        "cleared": False,
    }
