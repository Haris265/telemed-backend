"""Doctor roster tools for clinic portal bot."""

from __future__ import annotations

from django.db.models import Prefetch, Q
from pydantic import BaseModel, Field

from appointments.analytics import parse_date_filters
from billing.serializers import (
    ClinicDoctorCreateSerializer,
    ClinicDoctorDetailSerializer,
    ClinicDoctorListSerializer,
    ClinicDoctorUpdateSerializer,
)
from catalog.availability_write import (
    AvailabilityWriteError,
    replace_weekly_availability,
    set_date_availability,
)
from catalog.models import DoctorClinic, DoctorProfile, Speciality
from catalog.serializers import DoctorProfileSerializer, SpecialitySerializer
from clinic_bot.booking_slots import clinic_doctor, schedule_payload
from clinic_bot.context import ClinicAdminContext


class ListDoctorsArgs(BaseModel):
    q: str | None = Field(default=None, description="Search name/email")
    speciality_id: int | None = Field(default=None)
    limit: int = Field(default=20, ge=1, le=50)


class CountDoctorsArgs(BaseModel):
    q: str | None = Field(default=None, description="Search name/email")
    speciality_id: int | None = Field(default=None)
    on_vacation: bool | None = Field(
        default=None,
        description="If true/false, count only doctors on/off vacation at this clinic",
    )


class DoctorUuidArgs(BaseModel):
    doctor_uuid: str = Field(description="Doctor UUID")


class CreateDoctorArgs(BaseModel):
    first_name: str
    last_name: str
    email: str
    password: str = Field(min_length=6)
    speciality_ids: list[int]
    session_time: int = Field(default=15, ge=5, le=240)
    consultation_fee: float | None = None


class PatchDoctorArgs(BaseModel):
    doctor_uuid: str
    first_name: str | None = None
    last_name: str | None = None
    speciality_ids: list[int] | None = None
    session_time: int | None = Field(default=None, ge=5, le=240)
    is_active: bool | None = None
    on_vacation: bool | None = None
    vacation_from: str | None = None
    vacation_until: str | None = None
    commission_type: str | None = None
    commission_value: float | None = None
    discounted_commission_type: str | None = None
    discounted_commission_value: float | None = None
    consultation_fee: float | None = None


class EmptyArgs(BaseModel):
    pass


class WeeklySlotArgs(BaseModel):
    weekday: int = Field(ge=0, le=6, description="0=Mon … 6=Sun")
    start_time: str = Field(description="HH:MM or HH:MM:SS")
    end_time: str = Field(description="HH:MM or HH:MM:SS")


class ReplaceWeeklyScheduleArgs(BaseModel):
    doctor_id: int = Field(description="Doctor profile id")
    slots: list[WeeklySlotArgs] = Field(
        description="Full weekly windows to keep (replaces all weekly rows)"
    )


class DateHourSlotArgs(BaseModel):
    start_time: str = Field(description="HH:MM or HH:MM:SS")
    end_time: str = Field(description="HH:MM or HH:MM:SS")


class SetDoctorDateHoursArgs(BaseModel):
    doctor_id: int = Field(description="Doctor profile id")
    date: str = Field(description="YYYY-MM-DD")
    closed: bool = Field(
        default=False,
        description="If true, mark the date closed (weekly hours ignored)",
    )
    slots: list[DateHourSlotArgs] | None = Field(
        default=None,
        description="Custom windows for the date; empty/omit with closed=false clears override",
    )


def _doctors_qs(clinic):
    return (
        DoctorProfile.objects.filter(doctor_clinics__clinic=clinic)
        .select_related("user", "clinic")
        .prefetch_related(
            "specialities",
            "subscriptions",
            "bank_accounts",
            Prefetch(
                "doctor_clinics",
                queryset=DoctorClinic.objects.filter(clinic=clinic),
                to_attr="_clinic_links_for_request",
            ),
        )
        .distinct()
    )


def build_doctor_tools(ctx: ClinicAdminContext):
    from . import err, ok, require_unlocked, serializer_errors, wrap_tool

    clinic = ctx.clinic

    def list_specialities() -> str:
        qs = Speciality.objects.filter(is_active=True).order_by("name")[:100]
        return ok(SpecialitySerializer(qs, many=True).data)

    def _filtered_doctors_qs(
        q: str | None = None,
        speciality_id: int | None = None,
        *,
        active_only: bool = True,
        on_vacation: bool | None = None,
    ):
        qs = _doctors_qs(clinic)
        if active_only:
            qs = qs.filter(is_active=True)
        if q:
            qs = qs.filter(
                Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(user__email__icontains=q)
            )
        if speciality_id:
            qs = qs.filter(specialities__id=speciality_id)
        if on_vacation is not None:
            qs = qs.filter(
                doctor_clinics__clinic=clinic,
                doctor_clinics__on_vacation=on_vacation,
            )
        return qs.distinct()

    def list_doctors(
        q: str | None = None,
        speciality_id: int | None = None,
        limit: int = 20,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        qs = _filtered_doctors_qs(q, speciality_id)
        total = qs.count()
        page = qs[:limit]
        data = ClinicDoctorListSerializer(
            page, many=True, context={"clinic": clinic}
        ).data
        return ok({"total": total, "returned": len(data), "results": data})

    def count_doctors(
        q: str | None = None,
        speciality_id: int | None = None,
        on_vacation: bool | None = None,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        base = _filtered_doctors_qs(q, speciality_id, active_only=True)
        total = base.count()
        on_vac = base.filter(
            doctor_clinics__clinic=clinic,
            doctor_clinics__on_vacation=True,
        ).distinct().count()
        if on_vacation is True:
            filtered_total = on_vac
        elif on_vacation is False:
            filtered_total = base.filter(
                doctor_clinics__clinic=clinic,
                doctor_clinics__on_vacation=False,
            ).distinct().count()
        else:
            filtered_total = total
        return ok(
            {
                "total": filtered_total if on_vacation is not None else total,
                "active": total,
                "on_vacation": on_vac,
                "filters": {
                    "q": q,
                    "speciality_id": speciality_id,
                    "on_vacation": on_vacation,
                },
            }
        )

    def get_doctor(doctor_uuid: str) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = _doctors_qs(clinic).filter(uuid=doctor_uuid).first()
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        data = ClinicDoctorDetailSerializer(
            doctor,
            context={
                "clinic": clinic,
                "date_filters": parse_date_filters({}, default_current_month=False),
            },
        ).data
        return ok(data)

    def create_doctor(
        first_name: str,
        last_name: str,
        email: str,
        password: str,
        speciality_ids: list[int],
        session_time: int = 15,
        consultation_fee: float | None = None,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        payload = {
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "password": password,
            "speciality_ids": speciality_ids,
            "session_time": session_time,
        }
        if consultation_fee is not None:
            payload["consultation_fee"] = consultation_fee
        ser = ClinicDoctorCreateSerializer(data=payload, context={"clinic": clinic})
        if not ser.is_valid():
            return serializer_errors(ser)
        doctor = ser.save()
        return ok(DoctorProfileSerializer(doctor).data)

    def patch_doctor(**kwargs) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor_uuid = kwargs.pop("doctor_uuid")
        doctor = _doctors_qs(clinic).filter(uuid=doctor_uuid).first()
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        payload = {k: v for k, v in kwargs.items() if v is not None}
        ser = ClinicDoctorUpdateSerializer(
            data=payload,
            partial=True,
            context={"clinic": clinic, "doctor": doctor},
        )
        if not ser.is_valid():
            return serializer_errors(ser)
        updated = ser.save()
        data = ClinicDoctorDetailSerializer(
            updated,
            context={
                "clinic": clinic,
                "date_filters": parse_date_filters({}, default_current_month=False),
            },
        ).data
        return ok(data)

    def delete_doctor(doctor_uuid: str) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = _doctors_qs(clinic).filter(uuid=doctor_uuid).first()
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        deleted, _ = DoctorClinic.objects.filter(doctor=doctor, clinic=clinic).delete()
        if not deleted:
            return err("not_found", "Doctor is not linked to this clinic.")
        return ok({"deleted": True, "doctor_uuid": doctor_uuid})

    def import_guidance() -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        return ok(
            {
                "message": (
                    "Upload doctors via Clinic Portal → Doctors → Import. "
                    "Download template from GET /api/clinic/doctors/import/template/ "
                    "then POST the file to /api/clinic/doctors/import/."
                ),
                "template_url": "/api/clinic/doctors/import/template/",
                "import_url": "/api/clinic/doctors/import/",
            }
        )

    def replace_doctor_weekly_schedule(
        doctor_id: int, slots: list[dict]
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = clinic_doctor(clinic, doctor_id)
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        try:
            replace_weekly_availability(doctor, clinic, slots)
        except AvailabilityWriteError as exc:
            return err(exc.code, exc.message)
        payload = schedule_payload(doctor, clinic)
        payload["note"] = (
            "Weekly schedule replaced for this clinic. "
            "Existing appointments were not auto-cancelled."
        )
        return ok(payload)

    def set_doctor_date_hours(
        doctor_id: int,
        date: str,
        closed: bool = False,
        slots: list[dict] | None = None,
    ) -> str:
        locked = require_unlocked(ctx)
        if locked:
            return locked
        doctor = clinic_doctor(clinic, doctor_id)
        if not doctor:
            return err("not_found", "Doctor not found in this clinic.")
        try:
            result = set_date_availability(
                doctor,
                clinic,
                date,
                closed=closed,
                slots=slots,
            )
        except AvailabilityWriteError as exc:
            return err(exc.code, exc.message)
        schedule = schedule_payload(doctor, clinic)
        return ok(
            {
                "date": result["date"],
                "closed": result["closed"],
                "cleared": result.get("cleared", False),
                "override_slot_count": len(result.get("slots") or []),
                "schedule": schedule,
                "note": (
                    "Date override updated. Existing appointments were not auto-cancelled."
                ),
            }
        )

    return [
        wrap_tool(
            "list_specialities",
            "List active medical specialities (for creating doctors).",
            EmptyArgs,
            lambda: list_specialities(),
        ),
        wrap_tool(
            "list_doctors",
            "List doctors linked to this clinic (search by name/email). "
            "Response includes exact `total` (full match count) and `returned` (page size). "
            "Use `total` for how many doctors exist — never treat page length as the full count.",
            ListDoctorsArgs,
            list_doctors,
        ),
        wrap_tool(
            "count_doctors",
            "Return exact doctor counts for this clinic (prefer this for 'kitne doctors'). "
            "Supports optional q, speciality_id, on_vacation filters. No result rows.",
            CountDoctorsArgs,
            count_doctors,
        ),
        wrap_tool(
            "get_doctor",
            "Get one clinic doctor detail by UUID (commission, vacation, stats).",
            DoctorUuidArgs,
            get_doctor,
        ),
        wrap_tool(
            "create_doctor",
            "Create a doctor and link to this clinic.",
            CreateDoctorArgs,
            create_doctor,
        ),
        wrap_tool(
            "patch_doctor",
            "Update doctor profile, vacation, or commission for this clinic.",
            PatchDoctorArgs,
            patch_doctor,
        ),
        wrap_tool(
            "delete_doctor",
            "Unlink a doctor from this clinic (does not delete the user globally).",
            DoctorUuidArgs,
            delete_doctor,
        ),
        wrap_tool(
            "doctor_import_guidance",
            "Explain how to bulk-import doctors via spreadsheet (cannot upload in chat).",
            EmptyArgs,
            lambda: import_guidance(),
        ),
        wrap_tool(
            "replace_doctor_weekly_schedule",
            "Replace a doctor's recurring weekly working days/hours at this clinic. "
            "weekday: 0=Mon … 6=Sun. times HH:MM or HH:MM:SS. "
            "Replaces ALL weekly rows; date overrides are kept. "
            "Call get_doctor_schedule first; confirm before replacing the whole week.",
            ReplaceWeeklyScheduleArgs,
            replace_doctor_weekly_schedule,
        ),
        wrap_tool(
            "set_doctor_date_hours",
            "Set one calendar date override for a doctor at this clinic: "
            "closed=true (day off), custom slots, or empty slots to clear override. "
            "Does not change the weekly schedule.",
            SetDoctorDateHoursArgs,
            set_doctor_date_hours,
        ),
    ]
