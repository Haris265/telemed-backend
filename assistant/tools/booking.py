"""Two-phase booking tools and pending discard."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from appointments.models import Appointment
from appointments.services import (
    ActiveAppointmentExists,
    active_upcoming_appointment,
    pakistan_today,
    tentative_booking_estimate,
)
from patients.serializers import clean_name

from catalog.booking_eligibility import (
    is_doctor_bookable_at_clinic,
    vacation_block_message,
)

from assistant.context import ClinicContext
from assistant.repo import ClinicCatalogRepo
from assistant.services import slots as slot_svc
from assistant.services.booking import book_cash_appointment
from assistant.services.cancellation import cancel_flags
from assistant.services.patients import find_patient_by_phone, get_or_create_patient
from assistant.session_store import set_patient_name, set_pending

PAYMENT_CASH = "pay cash at the clinic"
FEE_LABEL = "consultation fee"


class NameArgs(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)


class PrepareBookingArgs(BaseModel):
    doctor_id: int = Field(..., gt=0)
    token_date: str = Field(..., description="YYYY-MM-DD")


class EmptyArgs(BaseModel):
    pass


def _appointment_facts(appt: Appointment) -> dict:
    flags = cancel_flags(appt)
    return {
        "token_code": appt.token_code,
        "doctor": f"Dr. {appt.doctor.full_name}",
        "date_label": appt.token_date.strftime("%d %b %Y"),
        "time_label": slot_svc.label_reporting_time(appt),
        "can_cancel": flags["can_cancel"],
        "cancel_until": flags["cancel_until"],
    }


def _fee_fields(doctor) -> dict:
    return {
        "fee": str(doctor.consultation_fee),
        "fee_label": FEE_LABEL,
        "payment": PAYMENT_CASH,
    }


def build_booking_tools(ctx: ClinicContext, session: dict):
    from . import err, ok, wrap_tool

    repo = ClinicCatalogRepo(ctx.clinic)

    def set_patient_name_tool(name: str) -> str:
        cleaned = clean_name(name)
        if not cleaned:
            return err("invalid_argument", "Please provide a real name (not only digits).")
        set_patient_name(session, cleaned)
        return ok({"patient_name": cleaned})

    def prepare_booking(doctor_id: int, token_date: str) -> str:
        doctor = repo.get_doctor(doctor_id)
        if doctor is None:
            return err("not_in_clinic", "That doctor is not available at this clinic.")
        if not doctor.is_active:
            return err("doctor_inactive", "That doctor is currently inactive.")
        try:
            day = date.fromisoformat(token_date)
        except ValueError:
            return err("invalid_argument", "token_date must be YYYY-MM-DD.")
        if not is_doctor_bookable_at_clinic(doctor, ctx.clinic, for_date=day):
            return err("doctor_on_vacation", vacation_block_message())
        if day < pakistan_today():
            return err("past_slot", "That date is in the past.")
        patient = find_patient_by_phone(ctx.phone)
        if patient is not None:
            active = active_upcoming_appointment(patient, ctx.clinic)
            if active is not None:
                return err(
                    "active_appointment_exists",
                    "This patient already has an active appointment.",
                    appointment=_appointment_facts(active),
                )
        est = tentative_booking_estimate(doctor, day, clinic=ctx.clinic)
        if est is None:
            return err(
                "slot_unavailable",
                "That date has no open slots.",
                hint="Pick another date from the availability list.",
            )
        fee_fields = _fee_fields(doctor)
        pending = {
            "type": "booking",
            "doctor_id": doctor.id,
            "doctor_name": f"Dr. {doctor.full_name}",
            "token_date": day.isoformat(),
            "tentative_token_number": est["token_number"],
            "tentative_time": est["token_display_time"].isoformat(),
            "fee": fee_fields["fee"],
            "fee_label": fee_fields["fee_label"],
            "payment": fee_fields["payment"],
            "prepared_at_turn": int(session.get("turn_no") or 0),
        }
        set_pending(session, pending)
        return ok(
            {
                "confirm_summary": {
                    "doctor": pending["doctor_name"],
                    "clinic": ctx.clinic.name,
                    "date": day.isoformat(),
                    "date_label": day.strftime("%d %b %Y"),
                    "time": slot_svc.label_datetime(est["token_display_time"]),
                    "reporting_time": slot_svc.label_datetime(
                        est["token_display_time"]
                    ),
                    "tentative": True,
                    "token_number_preview": est["token_number"],
                    **fee_fields,
                }
            }
        )

    def confirm_booking() -> str:
        pending = session.get("pending")
        if not pending or pending.get("type") != "booking":
            return err("no_pending_action", "There is no booking waiting for confirmation.")
        if int(pending.get("prepared_at_turn") or 0) >= int(session.get("turn_no") or 0):
            return err(
                "pending_not_confirmed",
                "Wait for the patient to confirm in a new message before booking.",
            )
        name = clean_name(session.get("patient_name") or "")
        if not name:
            return err("needs_name", "Ask for the patient's name before confirming.")
        doctor = repo.get_doctor(int(pending["doctor_id"]))
        if doctor is None or not doctor.is_active:
            set_pending(session, None)
            return err("not_in_clinic", "That doctor is no longer available at this clinic.")
        day = date.fromisoformat(pending["token_date"])
        if not is_doctor_bookable_at_clinic(doctor, ctx.clinic, for_date=day):
            set_pending(session, None)
            return err("doctor_on_vacation", vacation_block_message())
        est = tentative_booking_estimate(doctor, day, clinic=ctx.clinic)
        if est is None:
            set_pending(session, None)
            return err(
                "slot_unavailable",
                "That date is no longer available. Offer another date.",
            )
        patient = get_or_create_patient(phone=ctx.phone, name=name)
        try:
            appt = book_cash_appointment(
                patient=patient,
                doctor=doctor,
                clinic=ctx.clinic,
                token_date=day,
                start_time=est["start_time"],
                slot_time=est["slot_time"],
            )
        except ActiveAppointmentExists as exc:
            set_pending(session, None)
            return err(
                "active_appointment_exists",
                str(exc),
                appointment=_appointment_facts(exc.appointment),
            )
        except ValueError as exc:
            msg = str(exc)
            code = "duplicate_booking" if "already have Token" in msg else "slot_taken"
            return err(code, msg)
        set_pending(session, None)
        return ok(
            {
                "token_code": appt.token_code,
                "doctor": f"Dr. {doctor.full_name}",
                "clinic": ctx.clinic.name,
                "date_label": day.strftime("%d %b %Y"),
                "time_label": slot_svc.label_reporting_time(appt),
                "token_number": appt.token_number,
                "tentative": True,
                **_fee_fields(doctor),
            }
        )

    def discard_pending() -> str:
        set_pending(session, None)
        return ok({"discarded": True})

    return [
        wrap_tool(
            "set_patient_name",
            "Store the patient's name in the session before booking.",
            NameArgs,
            lambda name: set_patient_name_tool(name),
        ),
        wrap_tool(
            "prepare_booking",
            "Stage a cash booking for the date the patient chose. The patient never "
            "picks a time: the server assigns the next token and a tentative time "
            "in queue order. Does not book yet.",
            PrepareBookingArgs,
            lambda doctor_id, token_date: prepare_booking(doctor_id, token_date),
        ),
        wrap_tool(
            "confirm_booking",
            "Book the pending appointment only after the patient explicitly says yes in a later message.",
            EmptyArgs,
            lambda: confirm_booking(),
        ),
        wrap_tool(
            "discard_pending",
            "Clear any pending booking or cancellation when the patient changes their mind.",
            EmptyArgs,
            lambda: discard_pending(),
        ),
    ]
