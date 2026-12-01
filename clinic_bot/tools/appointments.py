"""Appointment tools for clinic portal bot."""

from __future__ import annotations

from django.db.models import Count, Q
from django.utils import timezone
from pydantic import BaseModel, Field

from appointments.models import Appointment
from appointments.serializers import AppointmentDetailSerializer, AppointmentSerializer
from billing.serializers import (
    ClinicAppointmentCreateSerializer,
    ClinicAppointmentUpdateSerializer,
)
from clinic_bot.booking_slots import (
    clinic_doctor,
    normalize_patient_phone,
    normalize_slot_key,
    open_slots_for_doctor,
    schedule_payload,
    slot_buttons_from_days,
    verify_slot_open,
)
from clinic_bot.context import ClinicAdminContext
from clinic_bot.formatting import appointment_brief


class ListAppointmentsArgs(BaseModel):
    today: bool = Field(default=False, description="If true, only today's tokens")
    status: str | None = None
    doctor_id: int | None = None
    q: str | None = Field(default=None, description="Search patient/doctor name/phone")
    date_from: str | None = None
    date_to: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class AppointmentIdArgs(BaseModel):
    appointment_id: int


class DoctorIdArgs(BaseModel):
    doctor_id: int = Field(description="Doctor profile id")


class OpenSlotsArgs(BaseModel):
    doctor_id: int
    date: str | None = Field(
        default=None, description="YYYY-MM-DD; omit for next available days"
    )
    patient_name: str | None = Field(
        default=None, description="If set with phone, stores pending booking draft"
    )
    patient_phone: str | None = None


class CreateAppointmentArgs(BaseModel):
    patient_name: str
    patient_phone: str
    doctor_id: int = Field(description="Doctor profile id")
    token_date: str = Field(description="YYYY-MM-DD")
    slot_time: str = Field(description="Required open slot, e.g. 09:15:00 or 9:15 AM")
    notes: str = ""
    patient_type: str = Field(default="normal", description="normal or discounted")
    jamat_name: str = ""


class UpdateAppointmentArgs(BaseModel):
    appointment_id: int
    status: str | None = None
    notes: str | None = None
    doctor_id: int | None = None
    token_date: str | None = None
    patient_type: str | None = None
    jamat_name: str | None = None


def _appointments_qs(clinic):
    return (
        Appointment.objects.filter(clinic=clinic)
        .select_related("patient", "doctor", "clinic")
        .annotate(_attachment_count=Count("attachments"))
    )


def build_appointment_tools(ctx: ClinicAdminContext, session: dict | None = None):
    from . import err, ok, require_unlocked, serializer_errors, wrap_tool

    clinic = ctx.clinic
    session = session if session is not None else {}

    def list_appointments(
        today: bool = False,
        status: str | None = None,
        doctor_id: int | None = None,
        q: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 20,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        qs = _appointments_qs(clinic)
        if today:
            qs = qs.filter(token_date=timezone.localdate())
        if status:
            qs = qs.filter(status=status)
        if doctor_id:
            qs = qs.filter(doctor_id=doctor_id)
        if date_from:
            qs = qs.filter(token_date__gte=date_from)
        if date_to:
            qs = qs.filter(token_date__lte=date_to)
        if q:
            qs = qs.filter(
                Q(patient__name__icontains=q)
                | Q(patient__phone__icontains=q)
                | Q(doctor__first_name__icontains=q)
                | Q(doctor__last_name__icontains=q)
            )
        qs = qs.order_by("-created_at", "-id")
        total = qs.count()
        page = list(qs[:limit])
        items = [appointment_brief(a) for a in page]
        return ok({"total": total, "returned": len(items), "items": items})

    def get_appointment(appointment_id: int) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        appt = (
            _appointments_qs(clinic)
            .prefetch_related("attachments")
            .filter(pk=appointment_id)
            .first()
        )
        if not appt:
            return err("not_found", "Appointment not found.")
        detail = AppointmentDetailSerializer(appt).data
        return ok({"brief": appointment_brief(appt), "detail": detail})

    def get_doctor_schedule(doctor_id: int) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = clinic_doctor(clinic, doctor_id)
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        return ok(schedule_payload(doctor, clinic))

    def get_open_slots(
        doctor_id: int,
        date: str | None = None,
        patient_name: str | None = None,
        patient_phone: str | None = None,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = clinic_doctor(clinic, doctor_id)
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        days = open_slots_for_doctor(
            doctor, clinic, on_date=date, days=7 if not date else 1
        )
        # Chips for one day only (avoids repeated 12:00 PM labels across days)
        buttons = slot_buttons_from_days(days, doctor_id=doctor_id, single_day=True)
        open_count = sum(len(d.get("slots") or []) for d in days)
        has_open_slots = open_count > 0

        payload: dict = {
            "doctor_id": doctor_id,
            "doctor_name": doctor.full_name,
            "session_minutes": doctor.session_time,
            "days": days,
            "slot_buttons": buttons,
            "has_open_slots": has_open_slots,
        }

        if date and not has_open_slots:
            empty_reason = "not_working" if not days else "no_bookable"
            next_days = open_slots_for_doctor(doctor, clinic, on_date=None, days=7)
            next_open_days = [
                {
                    "date": d["date"],
                    "date_label": d.get("date_label") or d["date"],
                    "slot_count": len(d.get("slots") or []),
                }
                for d in next_days
                if d.get("slots")
            ]
            payload["requested_date"] = date
            payload["empty_reason"] = empty_reason
            payload["message"] = (
                f"{doctor.full_name} has no open slots on {date}."
            )
            payload["next_open_days"] = next_open_days
            payload["ui_hint"] = (
                "Tell the admin clearly: this doctor has NO slots on the requested "
                "date. Do not invent times. Offer next_open_days and call "
                "get_open_slots again with a chosen date for tap buttons."
            )
            # Empty day → no chips (do not auto-switch to another day)
            buttons = []
            payload["slot_buttons"] = buttons
        else:
            payload["ui_hint"] = (
                "slot_buttons are for ONE day only (pending token_date). "
                "Ask the admin to tap a slot. Mention other days from `days` "
                "in text if needed, then call get_open_slots again with that date."
            )

        session["last_slot_buttons"] = buttons
        pending = dict(session.get("pending_booking") or {})
        pending["doctor_id"] = doctor_id
        if date:
            pending["token_date"] = date
        elif buttons:
            pending["token_date"] = buttons[0]["date"]
        elif days:
            pending["token_date"] = days[0]["date"]
        if patient_name:
            pending["patient_name"] = patient_name.strip()
        if patient_phone:
            normalized = normalize_patient_phone(patient_phone)
            if normalized is None:
                return err(
                    "invalid_phone",
                    "Patient phone invalid. Enter a valid mobile like 03XXXXXXXXX.",
                    hint=str(patient_phone),
                )
            pending["patient_phone"] = normalized
        session["pending_booking"] = pending
        payload["pending_booking"] = pending
        return ok(payload)

    def create_appointment(
        patient_name: str,
        patient_phone: str,
        doctor_id: int,
        token_date: str,
        slot_time: str,
        notes: str = "",
        patient_type: str = "normal",
        jamat_name: str = "",
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = clinic_doctor(clinic, doctor_id)
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        phone = normalize_patient_phone(patient_phone)
        if not phone:
            return err(
                "invalid_phone",
                "Patient phone invalid. Enter a valid mobile like 03XXXXXXXXX.",
                hint=str(patient_phone),
            )
        slot_key = normalize_slot_key(slot_time)
        if not slot_key:
            return err(
                "invalid_argument",
                "slot_time is required (e.g. 09:15:00 or 9:15 AM).",
            )
        ok_slot, open_labels = verify_slot_open(doctor, clinic, token_date, slot_key)
        if not ok_slot:
            return err(
                "slot_unavailable",
                "That time is not an open slot for this doctor on the selected date.",
                hint=", ".join(open_labels[:12]) or "No open slots that day.",
            )
        payload = {
            "patient_name": patient_name,
            "patient_phone": phone,
            "doctor": doctor_id,
            "token_date": token_date,
            "slot_time": slot_key,
            "notes": notes,
            "patient_type": patient_type,
            "jamat_name": jamat_name,
        }
        ser = ClinicAppointmentCreateSerializer(
            data=payload, context={"clinic": clinic}
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        appt = ser.save()
        appt = _appointments_qs(clinic).filter(pk=appt.pk).first() or appt
        session["pending_booking"] = None
        session["last_slot_buttons"] = []
        return ok(
            {
                "brief": appointment_brief(appt),
                "appointment": AppointmentSerializer(appt).data,
            }
        )

    def update_appointment(**kwargs) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        appointment_id = kwargs.pop("appointment_id")
        appt = _appointments_qs(clinic).filter(pk=appointment_id).first()
        if not appt:
            return err("not_found", "Appointment not found.")
        payload = {}
        for key, value in kwargs.items():
            if value is None:
                continue
            if key == "doctor_id":
                payload["doctor"] = value
            else:
                payload[key] = value
        ser = ClinicAppointmentUpdateSerializer(
            appt, data=payload, partial=True, context={"clinic": clinic}
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        updated = ser.save()
        updated = _appointments_qs(clinic).filter(pk=updated.pk).first() or updated
        return ok(
            {
                "brief": appointment_brief(updated),
                "detail": AppointmentDetailSerializer(updated).data,
            }
        )

    def delete_appointment(appointment_id: int) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        appt = _appointments_qs(clinic).filter(pk=appointment_id).first()
        if not appt:
            return err("not_found", "Appointment not found.")
        appt.delete()
        return ok({"deleted": True, "appointment_id": appointment_id})

    return [
        wrap_tool(
            "list_appointments",
            "List clinic appointments with optional filters (today, status, doctor, dates). "
            "Returns `items` with Pakistan date/time.",
            ListAppointmentsArgs,
            list_appointments,
        ),
        wrap_tool(
            "get_appointment",
            "Get one appointment by id (includes Pakistan-formatted `brief`).",
            AppointmentIdArgs,
            get_appointment,
        ),
        wrap_tool(
            "get_doctor_schedule",
            "Get which weekdays/hours this clinic doctor works (before booking). "
            "Times are Pakistan 12-hour format.",
            DoctorIdArgs,
            get_doctor_schedule,
        ),
        wrap_tool(
            "get_open_slots",
            "List open bookable slots for a doctor (optional date). "
            "Pass patient_name + patient_phone to store a pending booking so the UI "
            "can show clickable slot buttons. Prefer this before create_appointment.",
            OpenSlotsArgs,
            get_open_slots,
        ),
        wrap_tool(
            "create_appointment",
            "Book only with a verified open slot_time from get_open_slots. "
            "Prefer asking the admin to tap a slot button instead of typing times.",
            CreateAppointmentArgs,
            create_appointment,
        ),
        wrap_tool(
            "update_appointment",
            "Update appointment status, notes, doctor, date, or patient type.",
            UpdateAppointmentArgs,
            update_appointment,
        ),
        wrap_tool(
            "delete_appointment",
            "Delete an appointment by id.",
            AppointmentIdArgs,
            delete_appointment,
        ),
    ]
