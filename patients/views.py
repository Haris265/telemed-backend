import logging
import time as time_module
import uuid
from datetime import date, time
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Max, Min, Q
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsPatient
from appointments.models import Appointment, ClinicalNote, Prescription
from appointments.serializers import (
    AppointmentDetailSerializer,
    AppointmentSerializer,
    ClinicalNoteSerializer,
    PrescriptionSerializer,
)
from appointments.services import (
    book_token,
    lookup_patient_token,
    pakistan_today,
    queue_info,
    upcoming_available_dates,
)
from assistant import phone
from assistant.vendor.outbound import VendorOutboundError, send_vendor_message
from catalog.booking_eligibility import not_on_vacation_q
from catalog.models import Clinic, DoctorAvailability, DoctorClinic, DoctorProfile, Speciality
from catalog.serializers import (
    ClinicSerializer,
    DoctorAvailabilitySerializer,
    SpecialitySerializer,
)
from catalog.services.geo import haversine_km
from whatsapp.meta_client import MetaWhatsAppClient

from .models import PatientProfile, SymptomCheck
from .serializers import (
    PatientBookSerializer,
    PatientClinicListSerializer,
    PatientDoctorSerializer,
    PatientProfileSerializer,
    PatientSpecialitySerializer,
    RequestOtpSerializer,
    SymptomCheckRequestSerializer,
    SymptomCheckResultSerializer,
    VerifyOtpSerializer,
    cache_otp,
    generate_otp,
)
from .services.symptom_llm import analyze_symptoms_with_llm
from .services.symptom_triage import (
    DISCLAIMER,
    doctors_for_specialities,
    triage_symptoms,
)

logger = logging.getLogger(__name__)


def _parse_int_list(query_params, *keys) -> list[int]:
    values: list[int] = []
    for key in keys:
        raws = (
            query_params.getlist(key)
            if hasattr(query_params, "getlist")
            else [query_params.get(key)]
        )
        for raw in raws:
            if raw in (None, ""):
                continue
            for part in str(raw).split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    values.append(int(part))
                except ValueError as exc:
                    raise ValidationError(
                        {"detail": f"Invalid {key} value: {part}"}
                    ) from exc
    return sorted(set(values))


def _parse_decimal_param(query_params, key: str) -> Decimal | None:
    raw = query_params.get(key)
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError({"detail": f"Invalid {key} value."}) from exc


def _doctor_search_q(query: str) -> Q:
    q_obj = Q()
    for token in query.split():
        q_obj &= Q(first_name__icontains=token) | Q(last_name__icontains=token)
    return q_obj


def _filter_clinics_queryset(qs, query_params):
    q = (query_params.get("q") or query_params.get("search") or "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q)
            | Q(address__icontains=q)
            | Q(city__icontains=q)
            | Q(area__icontains=q)
        )
    city = (query_params.get("city") or "").strip()
    if city:
        qs = qs.filter(city__icontains=city)
    area = (query_params.get("area") or "").strip()
    if area:
        qs = qs.filter(area__icontains=area)
    spec_ids = _parse_int_list(query_params, "speciality", "speciality_id")
    if spec_ids:
        qs = qs.filter(
            doctor_clinics__doctor__is_active=True,
            doctor_clinics__doctor__specialities__id__in=spec_ids,
        ).distinct()
    doctor_param = (query_params.get("doctor") or "").strip()
    if doctor_param:
        doc_uuid = None
        try:
            doc_uuid = uuid.UUID(doctor_param)
        except (ValueError, AttributeError):
            doc_uuid = None
        if doc_uuid is not None:
            qs = qs.filter(
                doctor_clinics__doctor__is_active=True,
                doctor_clinics__doctor__uuid=doc_uuid,
            ).distinct()
        else:
            qs = qs.filter(
                doctor_clinics__doctor__is_active=True
            ).filter(
                Q(doctor_clinics__doctor__first_name__icontains=doctor_param)
                | Q(doctor_clinics__doctor__last_name__icontains=doctor_param)
            ).distinct()
    return qs


def _otp_test_phone_set() -> set[str]:
    raw = getattr(settings, "OTP_TEST_PHONES", "") or ""
    out: set[str] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        canon = phone.canonical_phone(part)
        out.update(phone.phone_variants(canon))
        out.add(part)
    return out


def _is_otp_test_phone(phone_value: str) -> bool:
    if not phone_value:
        return False
    tests = _otp_test_phone_set()
    if phone_value in tests:
        return True
    return phone.canonical_phone(phone_value) in tests


def _otp_test_code() -> str:
    code = (getattr(settings, "OTP_TEST_CODE", "") or "123456").strip()
    return code if code.isdigit() and len(code) == 6 else "123456"


def _patient_for_user(user) -> PatientProfile | None:
    return getattr(user, "patient_profile", None) or PatientProfile.objects.filter(
        user=user
    ).first()


class ClinicInfoView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        number = (settings.CLINIC_WHATSAPP_NUMBER or "").strip()
        digits = "".join(ch for ch in number if ch.isdigit())
        if not digits:
            digits = MetaWhatsAppClient().get_display_phone_digits()
        prefill = "2"
        link = f"https://wa.me/{digits}" if digits else ""
        if link and prefill:
            link = f"{link}?text={prefill}"
        return Response(
            {
                "whatsapp_number": digits,
                "whatsapp_link": link,
                "book_prefill": prefill,
                "webhook_path": "/api/whatsapp/webhook/",
            }
        )


class PatientContactPhoneView(APIView):
    """Public support/contact number for the patient app."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        phone = (settings.PATIENT_CONTACT_PHONE or "").strip()
        display = (settings.PATIENT_CONTACT_PHONE_DISPLAY or "").strip() or phone
        digits = "".join(ch for ch in phone if ch.isdigit())
        link = f"https://wa.me/{digits}" if digits else ""
        return Response(
            {
                "phone": phone,
                "display": display,
                "digits": digits,
                "whatsapp_link": link,
            }
        )



class RequestOtpView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        ser = RequestOtpSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        phone_value = ser.validated_data["phone"]

        cooldown = int(getattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 60) or 0)
        cooldown_key = f"otp_cooldown:{phone.canonical_phone(phone_value)}"
        if cooldown > 0:
            sent_at = cache.get(cooldown_key)
            if sent_at:
                elapsed = time_module.time() - float(sent_at)
                remaining = max(1, int(cooldown - elapsed))
                if remaining > 0:
                    return Response(
                        {
                            "detail": "Please wait before requesting another code.",
                            "retry_after": remaining,
                            "resend_cooldown_seconds": cooldown,
                        },
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                        headers={"Retry-After": str(remaining)},
                    )

        if _is_otp_test_phone(phone_value):
            otp = _otp_test_code()
        else:
            otp = generate_otp()

        channel = getattr(settings, "OTP_VENDOR_CHANNEL", "parent") or "parent"
        body = (
            f"Your PatientCare verification code is {otp}.\n"
            "This code expires in 5 minutes. Do not share it with anyone."
        )
        try:
            send_vendor_message(
                channel=channel,
                number=phone_value,
                message=body,
                type="otp",
                ttl_seconds=300,
                idempotency_key=f"otp-{phone_value}-{uuid.uuid4().hex[:12]}",
            )
        except VendorOutboundError as exc:
            logger.exception(
                "Failed sending OTP via vendor channel=%s phone=%s: %s",
                channel,
                phone_value,
                exc,
            )
            return Response(
                {"detail": "Unable to send verification code. Please try again."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        cache_otp(phone_value, otp, timeout=300)
        if cooldown > 0:
            cache.set(cooldown_key, time_module.time(), timeout=cooldown)

        patient = PatientProfile.objects.filter(phone=phone_value).first()
        payload = {
            "detail": "OTP sent.",
            "phone": phone_value,
            "needs_name": patient is None or not (patient.name or "").strip(),
            "resend_cooldown_seconds": cooldown,
        }
        if settings.DEBUG:
            payload["otp"] = otp
        return Response(payload)


class VerifyOtpView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        ser = VerifyOtpSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.save()
        return Response(data)


class MeView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        return Response(PatientProfileSerializer(patient).data)

    def patch(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        ser = PatientProfileSerializer(patient, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)


class PatientSpecialityListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = PatientSpecialitySerializer
    pagination_class = None

    def get_queryset(self):
        return (
            Speciality.objects.filter(is_active=True)
            .annotate(
                doctor_count=Count(
                    "doctors",
                    filter=Q(doctors__is_active=True),
                    distinct=True,
                )
            )
            .order_by("name")
        )


def _filter_doctors_queryset(qs, params):
    spec_ids = _parse_int_list(params, "speciality", "speciality_id")
    if spec_ids:
        qs = qs.filter(specialities__id__in=spec_ids)

    clinic_ids = _parse_int_list(params, "clinic", "clinic_id")
    if clinic_ids:
        qs = qs.filter(
            Q(doctor_clinics__clinic_id__in=clinic_ids)
            | Q(clinic_id__in=clinic_ids)
        )

    q = (params.get("q") or params.get("search") or "").strip()
    if q:
        qs = qs.filter(_doctor_search_q(q))

    doctor_param = (params.get("doctor") or "").strip()
    if doctor_param:
        try:
            doc_uuid = uuid.UUID(doctor_param)
        except ValueError as exc:
            raise ValidationError({"detail": "Invalid doctor uuid."}) from exc
        qs = qs.filter(uuid=doc_uuid)

    city = (params.get("city") or "").strip()
    if city:
        qs = qs.filter(
            Q(doctor_clinics__clinic__city__icontains=city)
            | Q(clinic__city__icontains=city)
        )
    area = (params.get("area") or "").strip()
    if area:
        qs = qs.filter(
            Q(doctor_clinics__clinic__area__icontains=area)
            | Q(clinic__area__icontains=area)
        )

    raw_date = (params.get("date") or "").strip()
    if raw_date:
        try:
            day = date.fromisoformat(raw_date[:10])
        except ValueError as exc:
            raise ValidationError(
                {"detail": "Invalid date. Use YYYY-MM-DD."}
            ) from exc
        weekday = day.weekday()
        avail_q = Q(
            availabilities__is_active=True,
            availabilities__specific_date=day,
        ) | Q(
            availabilities__is_active=True,
            availabilities__specific_date__isnull=True,
            availabilities__weekday=weekday,
        )
        if clinic_ids:
            avail_q &= Q(availabilities__clinic_id__in=clinic_ids)
        qs = qs.filter(avail_q).exclude(
            availabilities__specific_date=day,
            availabilities__is_active=False,
        )

    fee_min = _parse_decimal_param(params, "fee_min")
    fee_max = _parse_decimal_param(params, "fee_max")
    if fee_min is not None:
        qs = qs.filter(consultation_fee__gte=fee_min)
    if fee_max is not None:
        qs = qs.filter(consultation_fee__lte=fee_max)

    sort = (params.get("sort") or "name").strip().lower()
    if sort == "fee_asc":
        qs = qs.order_by("consultation_fee", "first_name", "last_name")
    elif sort == "fee_desc":
        qs = qs.order_by("-consultation_fee", "first_name", "last_name")
    elif sort == "session_time":
        qs = qs.order_by("session_time", "first_name", "last_name")
    elif sort in ("name", ""):
        qs = qs.order_by("first_name", "last_name")
    else:
        raise ValidationError({"detail": "Invalid sort value."})

    return qs.distinct()


def _clinic_active_doctors_qs(clinic):
    return (
        DoctorProfile.objects.filter(
            is_active=True,
            doctor_clinics__clinic=clinic,
        )
        .filter(not_on_vacation_q(prefix="doctor_clinics__"))
        .select_related("clinic")
        .prefetch_related("specialities", "doctor_clinics__clinic")
        .distinct()
    )


class PatientDoctorListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = PatientDoctorSerializer

    def get_queryset(self):
        qs = (
            DoctorProfile.objects.filter(is_active=True)
            .select_related("clinic")
            .prefetch_related("specialities", "doctor_clinics__clinic")
        )
        return _filter_doctors_queryset(qs, self.request.query_params)


class PatientClinicSpecialitiesView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, pk):
        clinic = Clinic.objects.filter(pk=pk, is_active=True).first()
        if not clinic:
            return Response(
                {"detail": "Clinic not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        doctors = _clinic_active_doctors_qs(clinic).order_by(
            "first_name", "last_name"
        )
        spec_counts: dict[int, int] = {}
        spec_objs = {}
        for doctor in doctors:
            for spec in doctor.specialities.all():
                if not spec.is_active:
                    continue
                spec_counts[spec.id] = spec_counts.get(spec.id, 0) + 1
                spec_objs[spec.id] = spec
        specialities = sorted(spec_objs.values(), key=lambda s: s.name.lower())
        for spec in specialities:
            spec.doctor_count = spec_counts[spec.id]
        return Response(
            {
                "clinic": {
                    "id": clinic.id,
                    "name": clinic.name,
                    "address": clinic.address,
                    "city": clinic.city,
                    "area": clinic.area,
                    "phone": clinic.phone,
                },
                "count": len(specialities),
                "specialities": PatientSpecialitySerializer(
                    specialities, many=True
                ).data,
            }
        )


class PatientClinicSpecialityDoctorsView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = PatientDoctorSerializer

    def get_queryset(self):
        clinic = Clinic.objects.filter(
            pk=self.kwargs["pk"], is_active=True
        ).first()
        if not clinic:
            raise NotFound("Clinic not found.")
        speciality = Speciality.objects.filter(
            pk=self.kwargs["speciality_id"], is_active=True
        ).first()
        if not speciality:
            raise NotFound("Speciality not found.")
        qs = _clinic_active_doctors_qs(clinic).filter(
            specialities__id=speciality.id
        )
        return _filter_doctors_queryset(qs, self.request.query_params)


class PatientDoctorFilterOptionsView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        specialities = (
            Speciality.objects.filter(is_active=True)
            .annotate(
                doctor_count=Count(
                    "doctors",
                    filter=Q(doctors__is_active=True),
                    distinct=True,
                )
            )
            .order_by("name")
        )
        clinics = (
            Clinic.objects.filter(is_active=True)
            .annotate(
                doctor_count=Count(
                    "doctor_clinics__doctor",
                    filter=Q(doctor_clinics__doctor__is_active=True),
                    distinct=True,
                )
            )
            .order_by("name")
        )
        clinics_data = [
            {
                "id": clinic.id,
                "name": clinic.name,
                "city": clinic.city,
                "area": clinic.area,
                "doctor_count": clinic.doctor_count,
            }
            for clinic in clinics
        ]
        cities = sorted({row["city"] for row in clinics_data if row["city"]})
        areas = sorted(
            {(row["city"], row["area"]) for row in clinics_data if row["area"]},
            key=lambda pair: (pair[0], pair[1]),
        )
        fee = DoctorProfile.objects.filter(is_active=True).aggregate(
            min_fee=Min("consultation_fee"),
            max_fee=Max("consultation_fee"),
        )
        return Response(
            {
                "specialities": PatientSpecialitySerializer(
                    specialities, many=True
                ).data,
                "clinics": clinics_data,
                "cities": cities,
                "areas": [
                    {"city": city, "area": area} for city, area in areas
                ],
                "fee_range": {
                    "min": (
                        f"{Decimal(str(fee['min_fee'])):.2f}"
                        if fee["min_fee"] is not None
                        else "0.00"
                    ),
                    "max": (
                        f"{Decimal(str(fee['max_fee'])):.2f}"
                        if fee["max_fee"] is not None
                        else "0.00"
                    ),
                },
                "sort_options": [
                    {"value": "name", "label": "Name (A-Z)"},
                    {"value": "fee_asc", "label": "Fee: Low to High"},
                    {"value": "fee_desc", "label": "Fee: High to Low"},
                    {"value": "session_time", "label": "Session time"},
                ],
            }
        )


class PatientDoctorAvailabilityView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, uuid):
        doctor = DoctorProfile.objects.filter(uuid=uuid, is_active=True).first()
        if not doctor:
            return Response({"detail": "Doctor not found."}, status=404)

        clinic_param = request.query_params.get("clinic")
        clinic = None
        if clinic_param:
            try:
                clinic_id = int(clinic_param)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid clinic id."}, status=400)
            clinic = Clinic.objects.filter(pk=clinic_id, is_active=True).first()
            if not clinic:
                return Response({"detail": "Clinic not found."}, status=404)
            if not DoctorClinic.objects.filter(doctor=doctor, clinic=clinic).exists():
                return Response(
                    {"detail": "Doctor is not linked to this clinic."},
                    status=400,
                )

        weekly_qs = DoctorAvailability.objects.filter(
            doctor=doctor,
            is_active=True,
            clinic__isnull=False,
            specific_date__isnull=True,
        )
        if clinic is not None:
            weekly_qs = weekly_qs.filter(clinic=clinic)
        weekly = weekly_qs.order_by("weekday", "start_time")
        dates = upcoming_available_dates(doctor, clinic=clinic)
        return Response(
            {
                "doctor": PatientDoctorSerializer(doctor).data,
                "clinic_id": clinic.id if clinic else None,
                "weekly": DoctorAvailabilitySerializer(weekly, many=True).data,
                "dates": dates,
            }
        )


class PatientDoctorClinicsView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, uuid):
        doctor = DoctorProfile.objects.filter(uuid=uuid, is_active=True).first()
        if not doctor:
            return Response({"detail": "Doctor not found."}, status=404)
        # Mirror legacy single-clinic FK into DoctorClinic.
        if doctor.clinic_id and not DoctorClinic.objects.filter(
            doctor=doctor, clinic_id=doctor.clinic_id
        ).exists():
            DoctorClinic.objects.get_or_create(
                doctor=doctor,
                clinic_id=doctor.clinic_id,
                defaults={"is_primary": True},
            )
        links = (
            DoctorClinic.objects.filter(doctor=doctor, clinic__is_active=True)
            .select_related("clinic")
            .order_by("-is_primary", "clinic__name")
        )
        results = []
        for link in links:
            data = ClinicSerializer(link.clinic).data
            data["is_primary"] = link.is_primary
            data["has_schedule"] = DoctorAvailability.objects.filter(
                doctor=doctor, clinic=link.clinic, is_active=True
            ).exists()
            results.append(data)
        return Response({"doctor_uuid": str(doctor.uuid), "clinics": results})


class PatientAppointmentListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = AppointmentSerializer

    def get_queryset(self):
        patient = _patient_for_user(self.request.user)
        if not patient:
            return Appointment.objects.none()
        qs = (
            Appointment.objects.filter(patient=patient)
            .select_related("doctor", "clinic")
            .annotate(_attachment_count=Count("attachments"))
            .order_by("-token_date", "token_number", "-created_at")
        )
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs

    def list(self, request, *args, **kwargs):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        return super().list(request, *args, **kwargs)

    def post(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        ser = PatientBookSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        doctor = ser.validated_data["doctor"]
        clinic = ser.validated_data["clinic"]
        token_date = ser.validated_data["token_date"]
        start_raw = ser.validated_data["start"]
        parts = [int(x) for x in start_raw.split(":")[:3]]
        start_time = time(*parts)

        notes = "Booked via App"
        symptoms = (ser.validated_data.get("symptoms") or "").strip()
        symptom_check_id = ser.validated_data.get("symptom_check_id")
        if symptom_check_id:
            check = SymptomCheck.objects.filter(
                pk=symptom_check_id, patient=patient
            ).first()
            if check:
                symptoms = check.symptoms_text.strip()
        if symptoms:
            notes = f"{notes}\nSymptoms: {symptoms}"

        try:
            appt = book_token(
                patient,
                doctor,
                token_date,
                start_time,
                slot_time=ser.validated_data.get("slot_time"),
                clinic=clinic,
                notes=notes,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "appointment": AppointmentSerializer(appt).data,
                "queue": queue_info(appt),
            },
            status=status.HTTP_201_CREATED,
        )


class PatientAppointmentsUnreadCountView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        qs = Appointment.objects.filter(
            patient=patient,
            status=Appointment.Status.UPCOMING,
            token_date__gte=pakistan_today(),
        )
        if patient.appointments_seen_at:
            qs = qs.filter(created_at__gt=patient.appointments_seen_at)
        return Response({"count": qs.count()})


class PatientAppointmentsMarkSeenView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        patient.appointments_seen_at = timezone.now()
        patient.save(update_fields=["appointments_seen_at", "updated_at"])
        return Response(
            {"appointments_seen_at": patient.appointments_seen_at.isoformat()}
        )


class PatientAppointmentDetailView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, pk):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        appt = (
            Appointment.objects.filter(pk=pk, patient=patient)
            .select_related("patient", "doctor")
            .prefetch_related(
                "prescription__items",
                "doctor__specialities",
                "attachments",
            )
            .select_related("clinical_note")
            .first()
        )
        if not appt:
            return Response({"detail": "Appointment not found."}, status=404)

        return Response(
            AppointmentDetailSerializer(appt, context={"request": request}).data
        )


class PatientHistoryView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        appointments = (
            Appointment.objects.filter(patient=patient)
            .select_related("patient", "doctor")
            .prefetch_related(
                "prescription__items",
                "doctor__specialities",
                "attachments",
            )
            .select_related("clinical_note")
            .order_by("-token_date", "-token_number", "-created_at")
        )

        completed = appointments.filter(status=Appointment.Status.COMPLETED)
        last_completed = completed.first()

        doctors_seen = []
        seen_ids = set()
        for appt in completed.order_by("-token_date", "-token_number"):
            if appt.doctor_id in seen_ids:
                continue
            seen_ids.add(appt.doctor_id)
            doctor = appt.doctor
            doctors_seen.append(
                {
                    "id": doctor.id,
                    "uuid": str(doctor.uuid),
                    "full_name": doctor.full_name,
                    "specialities": [
                        {"id": s.id, "name": s.name}
                        for s in doctor.specialities.filter(is_active=True)
                    ],
                    "visit_count": completed.filter(doctor_id=doctor.id).count(),
                    "last_visit_date": (
                        completed.filter(doctor_id=doctor.id)
                        .order_by("-token_date")
                        .values_list("token_date", flat=True)
                        .first()
                        .isoformat()
                        if completed.filter(doctor_id=doctor.id).exists()
                        else None
                    ),
                }
            )

        return Response(
            {
                "total_visits": completed.count(),
                "total_appointments": appointments.count(),
                "doctors_seen_count": len(doctors_seen),
                "last_visit_date": (
                    last_completed.token_date.isoformat() if last_completed else None
                ),
                "last_clinical_note": (
                    ClinicalNoteSerializer(last_completed.clinical_note).data
                    if last_completed
                    and ClinicalNote.objects.filter(appointment=last_completed).exists()
                    else None
                ),
                "last_prescription": (
                    PrescriptionSerializer(last_completed.prescription).data
                    if last_completed
                    and Prescription.objects.filter(appointment=last_completed).exists()
                    else None
                ),
                "doctors_seen": doctors_seen,
                "visit_history": AppointmentDetailSerializer(
                    appointments, many=True, context={"request": request}
                ).data,
            }
        )


class PatientAppointmentQueueView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, pk):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)
        appt = (
            Appointment.objects.filter(pk=pk, patient=patient)
            .select_related("doctor")
            .first()
        )
        if not appt:
            return Response({"detail": "Appointment not found."}, status=404)
        if appt.token_date != pakistan_today():
            return Response(
                {"detail": "Live queue is only available for today's appointment."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(queue_info(appt))


class SymptomCheckView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        ser = SymptomCheckRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        symptoms = ser.validated_data["symptoms"]
        result = triage_symptoms(symptoms)

        check = SymptomCheck.objects.create(
            patient=patient,
            symptoms_text=symptoms,
            urgency=result.urgency,
            summary=result.summary,
        )
        if result.recommended_specialities:
            check.recommended_specialities.set(result.recommended_specialities)

        doctors = list(
            doctors_for_specialities(result.recommended_specialities, limit=20)
        )
        return Response(
            SymptomCheckResultSerializer(
                check,
                context={"recommended_doctors": doctors},
            ).data,
            status=status.HTTP_201_CREATED,
        )


class SymptomCheckAiView(APIView):
    """LLM symptom routing: suggests specialities + DB doctors for the patient."""

    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        ser = SymptomCheckRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        symptoms = ser.validated_data["symptoms"]

        active = list(Speciality.objects.filter(is_active=True).order_by("name"))
        result = analyze_symptoms_with_llm(symptoms, active)
        is_emergency = result["is_emergency"]

        matched_specialities: list[Speciality] = []
        seen_spec_ids: set[int] = set()
        all_doctors: list[DoctorProfile] = []
        seen_doctor_ids: set[int] = set()
        recommendation_payloads: list[dict] = []

        if not is_emergency:
            for rec in result["recommendations"]:
                spec = rec.get("speciality")
                spec_doctors: list[DoctorProfile] = []
                if spec is not None:
                    if spec.id not in seen_spec_ids:
                        seen_spec_ids.add(spec.id)
                        matched_specialities.append(spec)
                    spec_doctors = list(
                        doctors_for_specialities([spec], limit=20)
                    )
                    for doctor in spec_doctors:
                        if doctor.id in seen_doctor_ids:
                            continue
                        seen_doctor_ids.add(doctor.id)
                        all_doctors.append(doctor)
                recommendation_payloads.append(
                    {
                        "specialty": rec["specialty"],
                        "speciality": (
                            SpecialitySerializer(spec).data if spec else None
                        ),
                        "reason": rec["reason"],
                        "citation": rec["citation"],
                        "doctors": PatientDoctorSerializer(
                            spec_doctors, many=True
                        ).data,
                    }
                )

        check = SymptomCheck.objects.create(
            patient=patient,
            symptoms_text=symptoms,
            urgency=(
                SymptomCheck.Urgency.EMERGENCY
                if is_emergency
                else SymptomCheck.Urgency.ROUTINE
            ),
            summary=result["message"],
        )
        if matched_specialities:
            check.recommended_specialities.set(matched_specialities)

        return Response(
            {
                "id": check.id,
                "engine": result["engine"],
                "is_emergency": is_emergency,
                "message": result["message"],
                "emergency_advice": result["emergency_advice"],
                "recommendations": recommendation_payloads,
                "recommended_specialities": SpecialitySerializer(
                    matched_specialities, many=True
                ).data,
                "recommended_doctors": PatientDoctorSerializer(
                    all_doctors, many=True
                ).data,
                "disclaimer": DISCLAIMER,
                "created_at": check.created_at,
            },
            status=status.HTTP_201_CREATED,
        )


class PatientClinicListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = PatientClinicListSerializer

    def get_queryset(self):
        qs = Clinic.objects.filter(is_active=True).annotate(
            doctor_count=Count(
                "doctor_clinics__doctor",
                filter=Q(doctor_clinics__doctor__is_active=True),
                distinct=True,
            )
        )
        qs = _filter_clinics_queryset(qs, self.request.query_params)
        sort = (self.request.query_params.get("sort") or "name").strip().lower()
        if sort == "city":
            qs = qs.order_by("city", "name")
        elif sort == "area":
            qs = qs.order_by("area", "name")
        elif sort in ("name", ""):
            qs = qs.order_by("name")
        else:
            raise ValidationError({"detail": "Invalid sort value."})
        return qs


class NearbyClinicsView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        try:
            lat = float(request.query_params.get("lat", ""))
            lng = float(request.query_params.get("lng", ""))
        except (TypeError, ValueError):
            return Response(
                {"detail": "Query params lat and lng are required as numbers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
            return Response(
                {"detail": "lat/lng out of valid range."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        area_q = (request.query_params.get("area") or "").strip()
        match_mode = "area" if area_q else "nearby"

        try:
            radius_km = float(request.query_params.get("radius_km", "5"))
        except (TypeError, ValueError):
            radius_km = 5.0
        radius_km = max(0.5, min(radius_km, 25.0))

        results = []
        clinics = Clinic.objects.filter(is_active=True).annotate(
            doctor_count=Count(
                "doctor_clinics__doctor",
                filter=Q(doctor_clinics__doctor__is_active=True)
                & not_on_vacation_q(prefix="doctor_clinics__"),
                distinct=True,
            )
        )
        clinics = _filter_clinics_queryset(clinics, request.query_params)

        for clinic in clinics:
            distance = haversine_km(
                lat,
                lng,
                float(clinic.latitude),
                float(clinic.longitude),
            )
            if distance <= radius_km:
                results.append(
                    {
                        "id": clinic.id,
                        "name": clinic.name,
                        "address": clinic.address,
                        "city": clinic.city,
                        "area": clinic.area,
                        "phone": clinic.phone,
                        "latitude": float(clinic.latitude),
                        "longitude": float(clinic.longitude),
                        "distance_km": round(distance, 2),
                        "doctor_count": clinic.doctor_count,
                    }
                )

        results.sort(key=lambda row: row["distance_km"])
        return Response(
            {
                "lat": lat,
                "lng": lng,
                "radius_km": radius_km,
                "area": area_q,
                "match_mode": match_mode,
                "count": len(results),
                "results": results,
            }
        )


class PatientClinicDetailView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request, pk):
        clinic = Clinic.objects.filter(pk=pk, is_active=True).first()
        if not clinic:
            return Response({"detail": "Clinic not found."}, status=404)

        doctors = _clinic_active_doctors_qs(clinic).order_by(
            "first_name", "last_name"
        )
        spec_param = (request.query_params.get("speciality") or "").strip()
        if spec_param:
            try:
                spec_id = int(spec_param)
            except ValueError:
                return Response(
                    {"detail": "Invalid speciality id."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            doctors = doctors.filter(specialities__id=spec_id).distinct()
        speciality_map = {}
        for doctor in doctors:
            for spec in doctor.specialities.all():
                if not spec.is_active:
                    continue
                if spec.id not in speciality_map:
                    speciality_map[spec.id] = {
                        "id": spec.id,
                        "name": spec.name,
                        "display_icon": spec.display_icon,
                        "is_active": spec.is_active,
                        "doctor_count": 0,
                    }
                speciality_map[spec.id]["doctor_count"] += 1

        specialities = sorted(speciality_map.values(), key=lambda s: s["name"])

        return Response(
            {
                "id": clinic.id,
                "name": clinic.name,
                "address": clinic.address,
                "city": clinic.city,
                "area": clinic.area,
                "phone": clinic.phone,
                "latitude": float(clinic.latitude),
                "longitude": float(clinic.longitude),
                "specialities": specialities,
                "doctors": PatientDoctorSerializer(doctors, many=True).data,
            }
        )


class PatientTokenLookupView(APIView):
    """Live queue status for today's appointment by token number/code."""

    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        patient = _patient_for_user(request.user)
        if not patient:
            return Response({"detail": "Patient profile not found."}, status=404)

        q = (request.query_params.get("q") or request.query_params.get("token") or "").strip()
        if not q:
            return Response(
                {"detail": "Enter your token number (e.g. 5 or AH-005)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        appt = lookup_patient_token(patient, q, today_only=True)
        if not appt:
            return Response(
                {
                    "detail": (
                        "No appointment found for today with that token. "
                        "Live queue is only available for today's appointment."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(queue_info(appt))