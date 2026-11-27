"""Deterministic click-to-book for clinic portal bot slot buttons."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from billing.serializers import ClinicAppointmentCreateSerializer
from clinic_bot.booking_slots import (
    clinic_doctor,
    normalize_patient_phone,
    normalize_slot_key,
    verify_slot_open,
)
from clinic_bot.context import ClinicAdminContext
from clinic_bot.formatting import appointment_brief
from clinic_bot.session_store import append_message, load_session, save_session


@dataclass
class BookSlotResult:
    reply: str
    session_id: str
    status: int = 200
    brief: dict[str, Any] | None = None
    outcome: str = "ok"


def _friendly_serializer_errors(errors) -> str:
    """Flatten DRF errors into a short user-facing string."""
    parts: list[str] = []
    if isinstance(errors, dict):
        for key, value in errors.items():
            if isinstance(value, (list, tuple)):
                msg = "; ".join(str(v) for v in value)
            else:
                msg = str(value)
            if key == "patient_phone":
                parts.append(
                    "Phone invalid — valid mobile dein jaise 03XXXXXXXXX."
                )
            elif key == "patient_name":
                parts.append("Patient name invalid.")
            elif key == "detail":
                parts.append(msg)
            else:
                parts.append(f"{key}: {msg}")
    else:
        parts.append(str(errors))
    return " ".join(parts) or "Booking failed. Details check karein."


def book_slot_from_pending(
    *,
    ctx: ClinicAdminContext,
    session_id: str | None,
    date: str,
    time: str,
    doctor_id: int | None = None,
    patient_name: str | None = None,
    patient_phone: str | None = None,
) -> BookSlotResult:
    if ctx.access_locked:
        return BookSlotResult(
            reply=(
                "Clinic package is locked. Accept offer and pay invoice to book "
                "appointments."
            ),
            session_id=session_id or "",
            status=403,
            outcome="package_locked",
        )

    session = load_session(ctx.clinic_id, ctx.user_id, session_id)
    pending = dict(session.get("pending_booking") or {})
    doc_id = doctor_id or pending.get("doctor_id")
    name = (patient_name or pending.get("patient_name") or "").strip()
    raw_phone = (patient_phone or pending.get("patient_phone") or "").strip()
    phone = normalize_patient_phone(raw_phone)
    token_date = (date or pending.get("token_date") or "").strip()
    slot_key = normalize_slot_key(time)

    if not doc_id or not name or not token_date or not slot_key:
        return BookSlotResult(
            reply=(
                "Booking draft incomplete. Pehle patient name, phone, doctor aur date "
                "confirm karein, phir slot button dubara tap karein."
            ),
            session_id=str(session.get("session_id") or ""),
            status=400,
            outcome="incomplete_draft",
        )

    if not phone:
        return BookSlotResult(
            reply=(
                "Patient phone invalid ya missing. Valid mobile number bhejein "
                "jaise 03XXXXXXXXX, phir slot dubara select karein."
            ),
            session_id=str(session.get("session_id") or ""),
            status=400,
            outcome="invalid_phone",
        )

    # Persist normalized phone back into draft for retries
    pending["patient_phone"] = phone
    pending["patient_name"] = name
    pending["doctor_id"] = int(doc_id)
    pending["token_date"] = token_date
    session["pending_booking"] = pending

    doctor = clinic_doctor(ctx.clinic, int(doc_id))
    if not doctor:
        return BookSlotResult(
            reply="Doctor not found in this clinic.",
            session_id=str(session.get("session_id") or ""),
            status=404,
            outcome="not_found",
        )

    ok_slot, open_labels = verify_slot_open(
        doctor, ctx.clinic, token_date, slot_key
    )
    if not ok_slot:
        hint = ", ".join(open_labels[:8]) or "no open slots"
        return BookSlotResult(
            reply=f"Woh slot available nahi. Open slots: {hint}",
            session_id=str(session.get("session_id") or ""),
            status=400,
            outcome="slot_unavailable",
        )

    ser = ClinicAppointmentCreateSerializer(
        data={
            "patient_name": name,
            "patient_phone": phone,
            "doctor": int(doc_id),
            "token_date": token_date,
            "slot_time": slot_key,
            "notes": "Booked by clinic portal bot",
            "patient_type": "normal",
            "jamat_name": "",
        },
        context={"clinic": ctx.clinic},
    )
    if not ser.is_valid():
        return BookSlotResult(
            reply=_friendly_serializer_errors(ser.errors),
            session_id=str(session.get("session_id") or ""),
            status=400,
            outcome="validation_error",
        )

    appt = ser.save()
    brief = appointment_brief(appt)
    label = brief.get("time") or slot_key
    reply = (
        f"Booked: {brief.get('token') or appt.id} — {brief.get('patient')} — "
        f"{brief.get('doctor')} — {brief.get('date')}, {label} — {brief.get('status')}"
    )
    append_message(session, "user", f"Book {label}")
    append_message(session, "assistant", reply)
    session["pending_booking"] = None
    session["last_slot_buttons"] = []
    save_session(session)
    return BookSlotResult(
        reply=reply,
        session_id=str(session.get("session_id") or ""),
        status=200,
        brief=brief,
        outcome="ok",
    )
