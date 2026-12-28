from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from catalog.models import Clinic, DoctorAvailability, DoctorProfile
from patients.models import PatientProfile

from .models import Appointment

PAKISTAN_TZ = ZoneInfo("Asia/Karachi")
TOKEN_REPORTING_OFFSET_MINUTES = 5
MIN_CONSULTATION_DURATION_MINUTES = 5


def pakistan_now() -> datetime:
    return timezone.now().astimezone(PAKISTAN_TZ)


def pakistan_today() -> date:
    return pakistan_now().date()


def pakistan_localtime(dt: datetime) -> datetime:
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, PAKISTAN_TZ)
    return dt.astimezone(PAKISTAN_TZ)


def format_clock(t: time) -> str:
    if t.hour == 0 and t.minute == 0:
        return "12:00 AM"
    return t.strftime("%I:%M %p").lstrip("0")


def format_end_clock(t: time) -> str:
    """Midnight means end of day."""
    if t.hour == 0 and t.minute == 0:
        return "12:00 AM"
    return format_clock(t)


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def resolve_end_minutes(start: time, end: time) -> int:
    start_m = _minutes(start)
    end_m = _minutes(end)
    if end_m <= start_m:
        end_m += 24 * 60
    return end_m


def _coerce_time(value: time | str) -> time:
    if isinstance(value, time):
        return value
    parts = [int(x) for x in str(value).split(":")[:3]]
    while len(parts) < 3:
        parts.append(0)
    return time(*parts)


def _minutes_to_time(minutes: int) -> time:
    minutes %= 24 * 60
    return time(hour=minutes // 60, minute=minutes % 60)


def generate_shift_slots(
    shift_start: time | str,
    shift_end: time | str,
    consultation_duration: int,
) -> list[dict]:
    """Divide a doctor shift into sequential slots with token + reporting times.

    - actual slot start = shift_start + slot_index * consultation_duration
    - token_number = slot_index + 1 (sequence starts from the beginning of shift)
    - token_display_time (patient reporting time) = actual start - 5 minutes
    """
    start = _coerce_time(shift_start)
    end = _coerce_time(shift_end)
    if start == end:
        return []
    duration = max(
        int(consultation_duration or 15), MIN_CONSULTATION_DURATION_MINUTES
    )
    start_m = _minutes(start)
    end_m = resolve_end_minutes(start, end)

    slots: list[dict] = []
    cursor = start_m
    token_number = 1
    while cursor + duration <= end_m:
        display_m = cursor - TOKEN_REPORTING_OFFSET_MINUTES
        slots.append(
            {
                "token_number": token_number,
                "slot_index": token_number - 1,
                "actual_slot_start": _minutes_to_time(cursor),
                "actual_slot_end": _minutes_to_time(cursor + duration),
                "token_display_time": _minutes_to_time(display_m),
                "display_day_offset": -1 if display_m < 0 else 0,
            }
        )
        cursor += duration
        token_number += 1

    if not slots and start_m < end_m:
        display_m = start_m - TOKEN_REPORTING_OFFSET_MINUTES
        slots.append(
            {
                "token_number": 1,
                "slot_index": 0,
                "actual_slot_start": _minutes_to_time(start_m),
                "actual_slot_end": _minutes_to_time(min(end_m, start_m + duration)),
                "token_display_time": _minutes_to_time(display_m),
                "display_day_offset": -1 if display_m < 0 else 0,
            }
        )
    return slots


def token_display_datetime(actual_start: datetime) -> datetime:
    """Patient reporting time: exactly 5 minutes before the actual slot start."""
    return actual_start - timedelta(minutes=TOKEN_REPORTING_OFFSET_MINUTES)


def generate_slot_times(start: time, end: time, session_mins: int) -> list[time]:
    return [
        row["actual_slot_start"]
        for row in generate_shift_slots(start, end, session_mins)
    ]


def generate_slots_for_windows(
    windows: list[dict],
    session_mins: int,
) -> list[time]:
    """Union of slots across multiple {start, end} windows (HH:MM:SS or time)."""
    slots: list[time] = []
    seen: set[str] = set()
    for win in windows:
        start = win["start"]
        end = win["end"]
        if isinstance(start, str):
            parts = [int(x) for x in start.split(":")[:3]]
            start = time(*parts)
        if isinstance(end, str):
            parts = [int(x) for x in end.split(":")[:3]]
            end = time(*parts)
        for slot in generate_slot_times(start, end, session_mins):
            key = slot.strftime("%H:%M:%S")
            if key not in seen:
                seen.add(key)
                slots.append(slot)
    slots.sort()
    return slots


def _window_dicts(day_rows: list[DoctorAvailability]) -> list[dict]:
    windows = []
    for row in day_rows:
        if not row.is_active:
            continue
        windows.append(
            {
                "start": row.start_time.strftime("%H:%M:%S"),
                "end": row.end_time.strftime("%H:%M:%S"),
            }
        )
    return windows


def _timing_label(windows: list[dict]) -> str:
    if not windows:
        return ""
    parts = []
    for win in windows:
        start_parts = [int(x) for x in win["start"].split(":")[:3]]
        end_parts = [int(x) for x in win["end"].split(":")[:3]]
        start_t = time(*start_parts)
        end_t = time(*end_parts)
        parts.append(f"{format_clock(start_t)} – {format_end_clock(end_t)}")
    return ", ".join(parts)


def upcoming_available_dates(
    doctor: DoctorProfile,
    *,
    clinic: Clinic | int | None = None,
    days_ahead: int = 42,
    limit: int = 42,
) -> list[dict]:
    """Return upcoming dates with open windows (weekly + date overrides)."""
    today = pakistan_today()
    qs = DoctorAvailability.objects.filter(doctor=doctor)
    if clinic is not None:
        clinic_id = clinic.pk if isinstance(clinic, Clinic) else int(clinic)
        qs = qs.filter(clinic_id=clinic_id)
    else:
        qs = qs.filter(clinic__isnull=False)

    slots = list(qs.order_by("specific_date", "weekday", "start_time"))
    by_weekday: dict[int, list[DoctorAvailability]] = {}
    by_date: dict[str, list[DoctorAvailability]] = {}
    for slot in slots:
        if slot.specific_date is not None:
            by_date.setdefault(slot.specific_date.isoformat(), []).append(slot)
        elif slot.is_active:
            by_weekday.setdefault(slot.weekday, []).append(slot)

    horizon = today + timedelta(days=days_ahead)
    booked_times_by_date: dict[str, list[str]] = {}
    for appt in (
        Appointment.objects.filter(
            doctor=doctor,
            token_date__gte=today,
            token_date__lte=horizon,
        )
        .exclude(status=Appointment.Status.CANCELLED)
        .only("token_date", "scheduled_at")
    ):
        key = appt.token_date.isoformat()
        local_t = pakistan_localtime(appt.scheduled_at).time().strftime("%H:%M:%S")
        booked_times_by_date.setdefault(key, []).append(local_t)

    options: list[dict] = []
    for offset in range(0, days_ahead + 1):
        day = today + timedelta(days=offset)
        key = day.isoformat()

        if key in by_date:
            day_slots = by_date[key]
            windows = _window_dicts(day_slots)
            if not windows:
                # Explicit closed override (or empty active windows).
                continue
            clinic_id_for_day = day_slots[0].clinic_id if day_slots[0].clinic_id else None
        else:
            day_slots = by_weekday.get(day.weekday())
            if not day_slots:
                continue
            windows = _window_dicts(day_slots)
            if not windows:
                continue
            clinic_id_for_day = day_slots[0].clinic_id if day_slots[0].clinic_id else None

        booked_times = sorted(set(booked_times_by_date.get(key, [])))
        starts = [w["start"] for w in windows]
        ends = [w["end"] for w in windows]
        options.append(
            {
                "date": key,
                "label": day.strftime("%a %d %b %Y"),
                "start": min(starts),
                "end": max(ends) if "00:00:00" not in ends else "00:00:00",
                "timing": _timing_label(windows),
                "windows": windows,
                "booked_count": len(booked_times),
                "booked_times": booked_times,
                "clinic_id": clinic_id_for_day,
            }
        )
        if len(options) >= limit:
            break
    return options


class ActiveAppointmentExists(ValueError):
    """Patient already holds an active appointment at this clinic."""

    def __init__(self, appointment: Appointment):
        self.appointment = appointment
        super().__init__(
            "This patient already has an active appointment "
            f"({appointment.token_code})."
        )


class SameDayAppointmentExists(ValueError):
    """Patient already has an active appointment on this date."""

    def __init__(self, appointment: Appointment):
        self.appointment = appointment
        super().__init__(
            f"You already have Token {appointment.token_code} on "
            f"{appointment.token_date.strftime('%d %b %Y')}. "
            "Only one appointment per day is allowed."
        )


def active_upcoming_appointment(
    patient: PatientProfile,
    clinic: Clinic,
    *,
    lock: bool = False,
) -> Appointment | None:
    """First upcoming appointment for this patient at this clinic, if any."""
    qs = (
        Appointment.objects.filter(
            patient=patient,
            clinic=clinic,
            status=Appointment.Status.UPCOMING,
            token_date__gte=pakistan_today(),
        )
        .select_related("doctor", "clinic")
        .order_by("token_date", "scheduled_at", "id")
    )
    if lock:
        qs = qs.select_for_update()
    return qs.first()


def open_slot_options(
    doctor: DoctorProfile,
    option: dict,
    *,
    now: datetime | None = None,
) -> list[dict]:
    """Open time slots for one upcoming_available_dates option (excludes booked/past)."""
    windows = option.get("windows") or [
        {"start": option["start"], "end": option["end"]}
    ]
    booked = set(option.get("booked_times") or [])
    current = now or pakistan_now()
    if timezone.is_naive(current):
        current = timezone.make_aware(current, PAKISTAN_TZ)
    current = current.astimezone(PAKISTAN_TZ)
    is_today = option["date"] == current.date().isoformat()
    now_t = current.time()
    slots: list[dict] = []
    for slot in generate_slots_for_windows(windows, doctor.session_time):
        key = slot.strftime("%H:%M:%S")
        if key in booked:
            continue
        if is_today and slot <= now_t:
            continue
        slots.append({"time": key, "label": format_clock(slot)})
    return slots


def next_token_number(doctor: DoctorProfile, token_date: date) -> int:
    agg = Appointment.objects.filter(
        doctor=doctor, token_date=token_date
    ).aggregate(m=Max("token_number"))
    return (agg["m"] or 0) + 1


def tentative_booking_estimate(
    doctor: DoctorProfile,
    token_date: date,
    *,
    clinic: Clinic | int | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Next token number, actual slot time and reporting time for a booking.

    The actual slot time is anchored on real bookings: last non-cancelled
    appointment's scheduled_at + consultation_duration. With no bookings yet it
    starts at the window start (for today, the next open slot after now, so a
    past time is never offered). The patient-facing reporting time is always
    5 minutes before the actual slot start.
    """
    current = now or pakistan_now()
    if timezone.is_naive(current):
        current = timezone.make_aware(current, PAKISTAN_TZ)
    current = current.astimezone(PAKISTAN_TZ)
    if token_date < current.date():
        return None

    days_ahead = max((token_date - current.date()).days, 0)
    options = upcoming_available_dates(
        doctor,
        clinic=clinic,
        days_ahead=days_ahead,
        limit=days_ahead + 1,
    )
    key = token_date.isoformat()
    option = next((o for o in options if o["date"] == key), None)
    if option is None:
        return None
    open_slots = open_slot_options(doctor, option, now=current)
    if not open_slots:
        return None

    start = _coerce_time(option["start"])
    session_mins = max(
        int(doctor.session_time or 15), MIN_CONSULTATION_DURATION_MINUTES
    )
    token_number = next_token_number(doctor, token_date)

    last_scheduled = (
        Appointment.objects.filter(
            doctor=doctor,
            token_date=token_date,
        )
        .exclude(status=Appointment.Status.CANCELLED)
        .aggregate(m=Max("scheduled_at"))["m"]
    )
    if last_scheduled is not None:
        if timezone.is_naive(last_scheduled):
            last_scheduled = timezone.make_aware(last_scheduled, PAKISTAN_TZ)
        scheduled_at = last_scheduled.astimezone(PAKISTAN_TZ) + timedelta(
            minutes=session_mins
        )
    else:
        scheduled_at = timezone.make_aware(
            datetime.combine(token_date, start), PAKISTAN_TZ
        )

    if scheduled_at <= current:
        override = time.fromisoformat(open_slots[0]["time"])
        scheduled_at = timezone.make_aware(
            datetime.combine(token_date, override), PAKISTAN_TZ
        )

    windows = option.get("windows") or [
        {"start": option["start"], "end": option["end"]}
    ]
    latest_end = 0
    for win in windows:
        s_t = _coerce_time(win["start"])
        e_t = _coerce_time(win["end"])
        latest_end = max(latest_end, resolve_end_minutes(s_t, e_t))
    local = scheduled_at.astimezone(PAKISTAN_TZ)
    if local.hour * 60 + local.minute >= latest_end:
        return None

    return {
        "token_number": token_number,
        "start_time": start,
        "slot_time": local.time().replace(microsecond=0),
        "scheduled_at": scheduled_at,
        "token_display_time": token_display_datetime(scheduled_at),
    }


class CancellationNotAllowed(Exception):
    """Patient-facing cancellation refused; ``code`` is a stable machine value."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def cancel_appointment_by_patient(
    appointment_id: int,
    patient: PatientProfile,
    clinic: Clinic,
    *,
    min_lead: timedelta = timedelta(minutes=60),
    now: datetime | None = None,
) -> Appointment:
    """
    Cancel an upcoming appointment belonging to this patient at this clinic.

    Raises CancellationNotAllowed with a stable code when the cancel is refused.
    """
    current = now or timezone.now()
    if timezone.is_naive(current):
        current = timezone.make_aware(current, PAKISTAN_TZ)

    with transaction.atomic():
        appt = (
            Appointment.objects.select_for_update()
            .filter(pk=appointment_id, patient=patient, clinic=clinic)
            .select_related("doctor", "clinic")
            .first()
        )
        if appt is None:
            raise CancellationNotAllowed(
                "appointment_not_found",
                "No matching appointment was found.",
            )
        if appt.status != Appointment.Status.UPCOMING:
            raise CancellationNotAllowed(
                "not_cancellable",
                "This appointment can no longer be cancelled.",
            )
        if appt.visit_started_at is not None:
            raise CancellationNotAllowed(
                "visit_already_started",
                "The visit has already started, so this appointment cannot be cancelled.",
            )
        scheduled = appt.scheduled_at
        if timezone.is_naive(scheduled):
            scheduled = timezone.make_aware(scheduled, PAKISTAN_TZ)
        if scheduled - current < min_lead:
            raise CancellationNotAllowed(
                "cancel_window_closed",
                "Cancellations close before the appointment time.",
            )

        stamp = pakistan_localtime(current).isoformat(timespec="seconds")
        line = f"Cancelled by patient via assistant at {stamp}"
        appt.status = Appointment.Status.CANCELLED
        appt.notes = (f"{appt.notes}\n{line}" if appt.notes else line).strip()
        appt.save(update_fields=["status", "notes", "updated_at"])
        return appt


def auto_cancel_expired_appointments(*, today: date | None = None) -> int:
    """Cancels UPCOMING appointments whose date has passed without completion."""
    cutoff = today or pakistan_today()
    now_label = pakistan_localtime(timezone.now()).strftime("%d %b %Y %I:%M %p")
    cancelled = 0
    with transaction.atomic():
        qs = (
            Appointment.objects.select_for_update()
            .filter(status=Appointment.Status.UPCOMING, token_date__lt=cutoff)
            .select_related("doctor", "clinic")
            .order_by("token_date", "token_number", "id")
        )
        for appt in qs:
            appt.status = Appointment.Status.CANCELLED
            line = (
                f"Auto-cancelled: appointment date "
                f"{appt.token_date.strftime('%d %b %Y')} passed without completion "
                f"({now_label})."
            )
            appt.notes = f"{appt.notes}\n{line}" if appt.notes else line
            appt.save(update_fields=["status", "notes", "updated_at"])
            cancelled += 1
    return cancelled


def can_cancel_appointment(
    appointment: Appointment,
    *,
    min_lead: timedelta = timedelta(minutes=60),
    now: datetime | None = None,
) -> tuple[bool, datetime | None]:
    """
    Return (allowed, cancel_until) for an appointment without mutating it.

    ``cancel_until`` is scheduled_at - min_lead when status is upcoming.
    """
    current = now or timezone.now()
    if timezone.is_naive(current):
        current = timezone.make_aware(current, PAKISTAN_TZ)
    if appointment.status != Appointment.Status.UPCOMING:
        return False, None
    if appointment.visit_started_at is not None:
        return False, None
    scheduled = appointment.scheduled_at
    if timezone.is_naive(scheduled):
        scheduled = timezone.make_aware(scheduled, PAKISTAN_TZ)
    cancel_until = scheduled - min_lead
    return (scheduled - current) >= min_lead, cancel_until


def book_token(
    patient: PatientProfile,
    doctor: DoctorProfile,
    token_date: date,
    start_time: time | None = None,
    *,
    slot_time: time | None = None,
    clinic: Clinic | None = None,
    notes: str = "Booked via WhatsApp",
    payment_method: str = "",
    payment_status: str = "",
    payment_amount_expected=None,
    payment_amount_received=None,
    payment_reference: str = "",
    payment_ocr_raw: dict | None = None,
    payment_ocr_status: str = "",
    payment_verified_at=None,
    enforce_single_active: bool = False,
    allow_past_slot: bool = False,
) -> Appointment:
    with transaction.atomic():
        # Lock the patient row so concurrent bookings for the same patient
        # cannot both pass the one-active-per-day check.
        PatientProfile.objects.select_for_update().filter(pk=patient.pk).exists()
        if (
            slot_time is not None
            and not allow_past_slot
            and token_date == pakistan_today()
            and slot_time <= pakistan_now().time()
        ):
            raise ValueError("Selected time has already passed.")
        if clinic is not None:
            from catalog.booking_eligibility import (
                is_doctor_bookable_at_clinic,
                vacation_block_message,
            )

            if not is_doctor_bookable_at_clinic(
                doctor, clinic, for_date=token_date
            ):
                raise ValueError(vacation_block_message())
        if enforce_single_active:
            if clinic is None:
                raise ValueError("A clinic is required to enforce one active appointment.")
            active = active_upcoming_appointment(patient, clinic, lock=True)
            if active is not None:
                raise ActiveAppointmentExists(active)

        # One active appointment per patient per day (any doctor/clinic).
        same_day = (
            Appointment.objects.select_for_update()
            .filter(
                patient=patient,
                token_date=token_date,
                status=Appointment.Status.UPCOMING,
            )
            .order_by("token_number", "id")
            .first()
        )
        if same_day is not None:
            raise SameDayAppointmentExists(same_day)

        locked = (
            Appointment.objects.select_for_update()
            .filter(doctor=doctor, token_date=token_date)
            .aggregate(m=Max("token_number"))
        )
        next_token = (locked["m"] or 0) + 1

        day_start = start_time or time(9, 0)
        if slot_time is not None:
            base = datetime.combine(token_date, slot_time)
            if timezone.is_naive(base):
                base = timezone.make_aware(base, PAKISTAN_TZ)
            scheduled_at = base
            taken = (
                Appointment.objects.select_for_update()
                .filter(
                    doctor=doctor,
                    token_date=token_date,
                    scheduled_at=scheduled_at,
                )
                .exclude(status=Appointment.Status.CANCELLED)
                .exists()
            )
            if taken:
                raise ValueError("This time slot is already booked. Please pick another.")
        else:
            base = datetime.combine(token_date, day_start)
            if timezone.is_naive(base):
                base = timezone.make_aware(base, PAKISTAN_TZ)
            scheduled_at = base + timedelta(
                minutes=doctor.consultation_duration * (next_token - 1)
            )

        create_kwargs: dict = {
            "patient": patient,
            "doctor": doctor,
            "clinic": clinic,
            "scheduled_at": scheduled_at,
            "token_display_time": token_display_datetime(scheduled_at),
            "token_date": token_date,
            "token_number": next_token,
            "status": Appointment.Status.UPCOMING,
            "notes": notes,
        }
        if payment_method:
            create_kwargs["payment_method"] = payment_method
        if payment_status:
            create_kwargs["payment_status"] = payment_status
        elif payment_method == Appointment.PaymentMethod.CASH_AT_CLINIC:
            create_kwargs["payment_status"] = Appointment.PaymentStatus.PENDING
        elif payment_method == Appointment.PaymentMethod.BANK_TRANSFER:
            create_kwargs["payment_status"] = Appointment.PaymentStatus.PAID
        if payment_amount_expected is not None:
            create_kwargs["payment_amount_expected"] = payment_amount_expected
        if payment_amount_received is not None:
            create_kwargs["payment_amount_received"] = payment_amount_received
        if payment_reference:
            create_kwargs["payment_reference"] = payment_reference
        if payment_ocr_raw is not None:
            create_kwargs["payment_ocr_raw"] = payment_ocr_raw
        if payment_ocr_status:
            create_kwargs["payment_ocr_status"] = payment_ocr_status
        elif payment_method == Appointment.PaymentMethod.CASH_AT_CLINIC:
            create_kwargs["payment_ocr_status"] = Appointment.PaymentOcrStatus.SKIPPED
        if payment_verified_at is not None:
            create_kwargs["payment_verified_at"] = payment_verified_at

        return Appointment.objects.create(**create_kwargs)


def queue_info(appointment: Appointment) -> dict:
    """Live token queue / ETA for a single appointment."""
    doctor = appointment.doctor
    day = appointment.token_date
    session_mins = doctor.consultation_duration
    today = pakistan_today()
    now = timezone.now()

    day_qs = Appointment.objects.filter(doctor=doctor, token_date=day).exclude(
        status=Appointment.Status.CANCELLED
    )

    # Currently serving = lowest remaining upcoming token for this doctor/day
    now_serving_appt = (
        day_qs.filter(status=Appointment.Status.UPCOMING)
        .order_by("token_number")
        .first()
    )
    now_serving_number = now_serving_appt.token_number if now_serving_appt else None
    now_serving_code = now_serving_appt.token_code if now_serving_appt else None

    completed_count = day_qs.filter(status=Appointment.Status.COMPLETED).count()
    total_upcoming = day_qs.filter(status=Appointment.Status.UPCOMING).count()

    people_ahead = day_qs.filter(
        status=Appointment.Status.UPCOMING,
        token_number__lt=appointment.token_number,
    ).count()

    status_value = str(appointment.status)
    wait_minutes = 0
    phase = "waiting"

    if appointment.status == Appointment.Status.COMPLETED:
        phase = "completed"
        message = (
            f"Token {appointment.token_code} is done. "
            "Thank you — hope you feel better soon."
        )
    elif appointment.status == Appointment.Status.CANCELLED:
        phase = "cancelled"
        message = f"Token {appointment.token_code} was cancelled."
    elif (
        now_serving_number is not None
        and now_serving_number == appointment.token_number
    ):
        phase = "now"
        wait_minutes = 0
        message = (
            f"It's your turn now — Token {appointment.token_code}. "
            "Please proceed to the doctor."
        )
    else:
        phase = "waiting"
        wait_minutes = people_ahead * session_mins
        serving_label = now_serving_code or "—"
        if wait_minutes <= 0:
            message = (
                f"Now serving {serving_label}. "
                f"Your token {appointment.token_code} is next — stay nearby."
            )
        elif wait_minutes < 60:
            message = (
                f"Now serving {serving_label}. "
                f"About {wait_minutes} min until Token {appointment.token_code}."
            )
        else:
            hours = wait_minutes // 60
            mins = wait_minutes % 60
            eta_label = f"{hours}h {mins}m" if mins else f"{hours}h"
            message = (
                f"Now serving {serving_label}. "
                f"About {eta_label} until Token {appointment.token_code}."
            )

    if day == today and phase in ("waiting", "now"):
        estimated = now + timedelta(minutes=wait_minutes)
    else:
        estimated = appointment.scheduled_at

    local_estimated = pakistan_localtime(estimated)
    approx = format_clock(local_estimated.time())
    date_label = appointment.token_date.strftime("%d %b %Y")
    reporting_dt = appointment.reporting_time or appointment.scheduled_at
    reporting_local = pakistan_localtime(reporting_dt)

    return {
        "appointment_id": appointment.id,
        "token_code": appointment.token_code,
        "token_number": appointment.token_number,
        "token_date": appointment.token_date.isoformat(),
        "is_today": day == today,
        "position": appointment.token_number,
        "people_ahead": people_ahead,
        "wait_minutes": wait_minutes,
        "session_minutes": session_mins,
        "now_serving_number": now_serving_number,
        "now_serving_code": now_serving_code,
        "completed_count": completed_count,
        "upcoming_count": total_upcoming,
        "phase": phase,
        "estimated_at": estimated.isoformat(),
        "scheduled_at": appointment.scheduled_at.isoformat(),
        "token_display_time": reporting_dt.isoformat(),
        "reporting_time_label": format_clock(reporting_local.time()),
        "approx_time": approx,
        "date_label": date_label,
        "doctor_name": doctor.full_name,
        "doctor_id": doctor.id,
        "clinic_id": appointment.clinic_id,
        "clinic_name": appointment.clinic.name if appointment.clinic_id else None,
        "status": status_value,
        "message": message,
        "updated_at": now.isoformat(),
    }


def lookup_patient_token(
    patient: PatientProfile,
    query: str,
    *,
    today_only: bool = True,
) -> Appointment | None:
    """Find a patient's appointment by token code (AH-003) or token number (3)."""
    raw = (query or "").strip().upper()
    if not raw:
        return None

    qs = Appointment.objects.filter(patient=patient).select_related("doctor", "clinic")
    if today_only:
        qs = qs.filter(token_date=pakistan_today())

    # Full token code e.g. AH-003 or AH003
    compact = raw.replace(" ", "")
    if "-" in compact or any(ch.isalpha() for ch in compact):
        for appt in qs.order_by("-token_date", "token_number"):
            code = appt.token_code.upper().replace(" ", "")
            if code == compact or code.replace("-", "") == compact.replace("-", ""):
                return appt

    # Numeric token number
    digits = "".join(ch for ch in raw if ch.isdigit())
    if digits:
        num = int(digits)
        match = qs.filter(token_number=num).order_by("-token_date", "token_number").first()
        if match:
            return match

    return None
