"""Doctor availability tool."""

from __future__ import annotations

from datetime import date as date_cls

from pydantic import BaseModel, Field

from appointments.services import tentative_booking_estimate
from assistant.context import ClinicContext
from assistant.repo import ClinicCatalogRepo
from assistant.services import slots as slot_svc


class AvailabilityArgs(BaseModel):
    doctor_id: int = Field(..., gt=0)
    date: str | None = Field(
        default=None,
        description="Optional ISO date YYYY-MM-DD. Omit for next available dates.",
    )


def build_availability_tools(ctx: ClinicContext, session: dict):
    from . import err, ok, wrap_tool

    repo = ClinicCatalogRepo(ctx.clinic)

    def get_doctor_availability(doctor_id: int, date: str | None = None) -> str:
        doctor = repo.get_doctor(doctor_id)
        if doctor is None:
            return err("not_in_clinic", "That doctor is not available at this clinic.")
        if not doctor.is_active:
            return err("doctor_inactive", "That doctor is currently inactive.")
        if date:
            try:
                token_date = date_cls.fromisoformat(date)
            except ValueError:
                return err("invalid_argument", "date must be YYYY-MM-DD.")
            est = tentative_booking_estimate(doctor, token_date, clinic=ctx.clinic)
            if est is None:
                return err(
                    "slot_unavailable",
                    "No open slots on that date. Offer another date.",
                )
            session["last_offered_slots"] = None
            return ok(
                {
                    "doctor_id": doctor.id,
                    "doctor_name": f"Dr. {doctor.full_name}",
                    "date": token_date.isoformat(),
                    "date_label": token_date.strftime("%a %d %b %Y"),
                    "tentative_time": slot_svc.label_datetime(
                        est["token_display_time"]
                    ),
                    "token_display_time": est["token_display_time"].isoformat(),
                    "tentative_token_number": est["token_number"],
                    "note": (
                        "Patient does not choose a time. Call prepare_booking with "
                        "this doctor_id and token_date; the server assigns the next "
                        "token and reporting time (5 minutes before the actual slot)."
                    ),
                }
            )
        dates = slot_svc.next_available_dates(doctor, ctx.clinic, limit=5)
        numbered_dates = [
            {
                "n": i,
                "date": d["date"],
                "date_label": d["date_label"],
                "open_slot_count": d.get("open_slot_count"),
                "timing": d.get("timing") or "",
            }
            for i, d in enumerate(dates, start=1)
        ]
        session["last_offered_dates"] = {
            "doctor_id": doctor.id,
            "items": [
                {"date": d["date"], "date_label": d["date_label"]} for d in dates
            ],
        }
        session["last_offered_slots"] = None
        return ok(
            {
                "doctor_id": doctor.id,
                "doctor_name": f"Dr. {doctor.full_name}",
                "dates": numbered_dates,
                "list_hint": (
                    "Show only these dates as 1. 2. 3. with date_label. Do not list "
                    "exact times; the patient may reply with only the date number."
                ),
            }
        )

    return [
        wrap_tool(
            "get_doctor_availability",
            "Return open dates for one doctor at this clinic, or the tentative "
            "booking time for one chosen date. Patients pick a date only; never "
            "offer or mention exact time slots.",
            AvailabilityArgs,
            lambda doctor_id, date=None: get_doctor_availability(doctor_id, date),
        )
    ]
