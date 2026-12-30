import random
import re
import string

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from appointments.serializers import AppointmentSerializer
from catalog.models import Clinic, DoctorProfile, Speciality
from catalog.serializers import SpecialitySerializer

from .models import PatientProfile, SymptomCheck
from .services.mr_number import create_patient

User = get_user_model()


def normalize_phone(phone: str) -> str:
    return "".join(ch for ch in phone if ch.isdigit())


def otp_cache_keys(phone_value: str) -> list[str]:
    """All cache keys that may hold an OTP for this phone (03… / 92… variants)."""
    from assistant.phone import canonical_phone, phone_variants

    keys: set[str] = {f"otp:{phone_value}"}
    try:
        canon = canonical_phone(phone_value)
        keys.add(f"otp:{canon}")
        keys.update(f"otp:{v}" for v in phone_variants(canon))
    except Exception:
        pass
    return sorted(keys)


def cache_otp(phone_value: str, otp: str, *, timeout: int = 300) -> None:
    for key in otp_cache_keys(phone_value):
        cache.set(key, otp, timeout=timeout)


def get_cached_otp(phone_value: str):
    for key in otp_cache_keys(phone_value):
        cached = cache.get(key)
        if cached is not None:
            return cached
    return None


def clear_cached_otp(phone_value: str) -> None:
    for key in otp_cache_keys(phone_value):
        cache.delete(key)


def clean_name(value: str) -> str:
    name = re.sub(r"\s+", " ", (value or "").strip())
    if len(name) < 2 or name.isdigit():
        return ""
    return name[:150]


def generate_otp() -> str:
    return "".join(random.choices(string.digits, k=6))


def issue_tokens_for_user(user: User) -> dict:
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role
    refresh["email"] = user.email
    refresh["full_name"] = user.get_full_name() or user.username
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
    }


class PatientProfileSerializer(serializers.ModelSerializer):
    def validate_name(self, value):
        cleaned = clean_name(value)
        if not cleaned:
            raise serializers.ValidationError("Enter a valid name.")
        return cleaned

    class Meta:
        model = PatientProfile
        fields = (
            "id",
            "uuid",
            "phone",
            "name",
            "mr_number",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "uuid",
            "phone",
            "mr_number",
            "is_verified",
            "created_at",
            "updated_at",
        )


class PatientDetailSerializer(PatientProfileSerializer):
    appointments = serializers.SerializerMethodField()

    class Meta(PatientProfileSerializer.Meta):
        fields = (*PatientProfileSerializer.Meta.fields, "appointments")

    def get_appointments(self, obj):
        qs = obj.appointments.select_related("doctor").order_by(
            "-token_date", "token_number", "-created_at"
        )
        return AppointmentSerializer(qs, many=True).data


class RequestOtpSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)

    def validate_phone(self, value):
        phone = normalize_phone(value)
        if len(phone) < 10:
            raise serializers.ValidationError("Enter a valid phone number.")
        return phone


class VerifyOtpSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    otp = serializers.CharField(max_length=6)
    name = serializers.CharField(max_length=150, required=False, allow_blank=True)

    def validate_phone(self, value):
        phone = normalize_phone(value)
        if len(phone) < 10:
            raise serializers.ValidationError("Enter a valid phone number.")
        return phone

    def validate_otp(self, value):
        otp = (value or "").strip()
        if not otp.isdigit() or len(otp) != 6:
            raise serializers.ValidationError("OTP must be 6 digits.")
        return otp

    def validate(self, attrs):
        phone = attrs["phone"]
        cached = get_cached_otp(phone)
        if not cached or str(cached) != attrs["otp"]:
            raise serializers.ValidationError({"otp": "Invalid or expired OTP."})
        return attrs

    @transaction.atomic
    def save(self, **kwargs):
        phone = self.validated_data["phone"]
        name_in = clean_name(self.validated_data.get("name") or "")
        patient = PatientProfile.objects.filter(phone=phone).first()

        if patient:
            if name_in and (not patient.name or patient.name.isdigit()):
                patient.name = name_in
            patient.is_verified = True
            patient.save()
        else:
            if not name_in:
                raise serializers.ValidationError(
                    {"name": "Full name is required for new patients."}
                )
            patient = create_patient(
                phone=phone,
                name=name_in,
                is_verified=True,
            )

        username = f"patient_{phone}"
        user = patient.user
        if user is None:
            user = User.objects.filter(username=username).first()
            if user is None:
                user = User(
                    username=username,
                    role=User.Role.PATIENT,
                    first_name=patient.name.split()[0][:30],
                    last_name=" ".join(patient.name.split()[1:])[:150],
                )
                user.set_unusable_password()
                user.save()
            else:
                user.role = User.Role.PATIENT
                user.save(update_fields=["role"])
            patient.user = user
            patient.save(update_fields=["user", "updated_at"])
        else:
            if user.role != User.Role.PATIENT:
                user.role = User.Role.PATIENT
                user.save(update_fields=["role"])

        clear_cached_otp(phone)
        tokens = issue_tokens_for_user(user)
        return {
            **tokens,
            "patient": PatientProfileSerializer(patient).data,
            "needs_name": False,
        }


class PatientSpecialitySerializer(SpecialitySerializer):
    doctor_count = serializers.SerializerMethodField()

    class Meta(SpecialitySerializer.Meta):
        fields = (*SpecialitySerializer.Meta.fields, "doctor_count")

    def get_doctor_count(self, obj):
        value = getattr(obj, "doctor_count", None)
        if value is not None:
            return value
        return obj.doctors.filter(is_active=True).count()


class PatientDoctorSerializer(serializers.ModelSerializer):
    specialities = SpecialitySerializer(many=True, read_only=True)
    full_name = serializers.CharField(read_only=True)
    clinics = serializers.SerializerMethodField()

    class Meta:
        model = DoctorProfile
        fields = (
            "id",
            "uuid",
            "first_name",
            "last_name",
            "full_name",
            "specialities",
            "session_time",
            "consultation_fee",
            "clinics",
            "is_active",
        )

    def get_clinics(self, obj):
        clinics: dict[int, dict] = {}
        cache = getattr(obj, "_prefetched_objects_cache", {})
        links = cache.get("doctor_clinics")
        if links is None:
            links = obj.doctor_clinics.select_related("clinic")
        for link in links:
            clinic = link.clinic
            if clinic is not None and clinic.is_active:
                clinics[clinic.id] = {
                    "id": clinic.id,
                    "name": clinic.name,
                    "city": clinic.city,
                    "area": clinic.area,
                }
        legacy = getattr(obj, "clinic", None)
        if legacy is not None and legacy.is_active:
            clinics.setdefault(
                legacy.id,
                {
                    "id": legacy.id,
                    "name": legacy.name,
                    "city": legacy.city,
                    "area": legacy.area,
                },
            )
        return sorted(clinics.values(), key=lambda row: row["name"])


class PatientClinicListSerializer(serializers.ModelSerializer):
    doctor_count = serializers.SerializerMethodField()
    specialities = serializers.SerializerMethodField()

    class Meta:
        model = Clinic
        fields = (
            "id",
            "name",
            "address",
            "city",
            "area",
            "phone",
            "latitude",
            "longitude",
            "doctor_count",
            "specialities",
        )

    def get_doctor_count(self, obj):
        value = getattr(obj, "doctor_count", None)
        if value is not None:
            return value
        return (
            obj.doctor_clinics.filter(doctor__is_active=True)
            .values("doctor_id")
            .distinct()
            .count()
        )

    def get_specialities(self, obj):
        spec_map: dict[int, dict] = {}
        links = (
            obj.doctor_clinics.filter(doctor__is_active=True)
            .select_related("doctor")
            .prefetch_related("doctor__specialities")
        )
        for link in links:
            for spec in link.doctor.specialities.all():
                if spec.is_active:
                    spec_map[spec.id] = {"id": spec.id, "name": spec.name}
        return sorted(spec_map.values(), key=lambda row: row["name"])


class PatientBookSerializer(serializers.Serializer):
    doctor_uuid = serializers.UUIDField()
    clinic_id = serializers.IntegerField()
    token_date = serializers.DateField()
    slot_time = serializers.TimeField(required=False)
    symptoms = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    symptom_check_id = serializers.IntegerField(required=False, min_value=1)

    def validate_symptom_check_id(self, value):
        if value is None:
            return value
        request = self.context.get("request")
        patient = getattr(getattr(request, "user", None), "patient_profile", None)
        if patient is None and request:
            patient = PatientProfile.objects.filter(user=request.user).first()
        if patient is None:
            raise serializers.ValidationError("Patient profile not found.")
        if not SymptomCheck.objects.filter(pk=value, patient=patient).exists():
            raise serializers.ValidationError("Symptom check not found.")
        return value

    def validate(self, attrs):
        from appointments.services import (
            generate_slots_for_windows,
            pakistan_now,
            pakistan_today,
            upcoming_available_dates,
        )
        from catalog.models import Clinic, DoctorClinic

        doctor = DoctorProfile.objects.filter(
            uuid=attrs["doctor_uuid"], is_active=True
        ).first()
        if not doctor:
            raise serializers.ValidationError(
                {"doctor_uuid": "Doctor not found or inactive."}
            )

        clinic = Clinic.objects.filter(pk=attrs["clinic_id"], is_active=True).first()
        if not clinic:
            raise serializers.ValidationError({"clinic_id": "Clinic not found."})
        if not DoctorClinic.objects.filter(doctor=doctor, clinic=clinic).exists():
            raise serializers.ValidationError(
                {"clinic_id": "This doctor does not practice at the selected clinic."}
            )
        from catalog.booking_eligibility import (
            is_doctor_bookable_at_clinic,
            vacation_block_message,
        )

        token_date = attrs["token_date"]
        if not is_doctor_bookable_at_clinic(doctor, clinic, for_date=token_date):
            raise serializers.ValidationError({"doctor_uuid": vacation_block_message()})

        options = upcoming_available_dates(doctor, clinic=clinic)
        allowed = {o["date"] for o in options}
        if token_date.isoformat() not in allowed:
            raise serializers.ValidationError(
                {"token_date": "Selected date is not available at this clinic."}
            )
        match = next(o for o in options if o["date"] == token_date.isoformat())
        attrs["start"] = match["start"]
        attrs["doctor"] = doctor
        attrs["clinic"] = clinic
        attrs["windows"] = match.get("windows") or [
            {"start": match["start"], "end": match["end"]}
        ]

        slot_time = attrs.get("slot_time")
        if slot_time is None:
            raise serializers.ValidationError(
                {"slot_time": "Please select a time slot."}
            )

        valid = generate_slots_for_windows(attrs["windows"], doctor.session_time)
        if slot_time not in valid:
            raise serializers.ValidationError(
                {"slot_time": "Selected time is not available for this clinic."}
            )

        booked = set(match.get("booked_times") or [])
        slot_key = slot_time.strftime("%H:%M:%S")
        if slot_key in booked:
            raise serializers.ValidationError(
                {"slot_time": "This time slot is already booked."}
            )

        if token_date == pakistan_today():
            now = pakistan_now().time()
            if slot_time <= now:
                raise serializers.ValidationError(
                    {"slot_time": "Selected time has already passed."}
                )

        attrs["slot_time"] = slot_time
        return attrs


class SymptomCheckRequestSerializer(serializers.Serializer):
    symptoms = serializers.CharField(min_length=1, max_length=4000)

    def validate_symptoms(self, value):
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("Please describe your symptoms.")
        return text


class SymptomCheckResultSerializer(serializers.ModelSerializer):
    recommended_specialities = SpecialitySerializer(many=True, read_only=True)
    recommended_doctors = serializers.SerializerMethodField()
    disclaimer = serializers.SerializerMethodField()
    symptoms = serializers.CharField(source="symptoms_text", read_only=True)

    class Meta:
        model = SymptomCheck
        fields = (
            "id",
            "symptoms",
            "urgency",
            "summary",
            "disclaimer",
            "recommended_specialities",
            "recommended_doctors",
            "created_at",
        )

    def get_disclaimer(self, obj):
        from .services.symptom_triage import DISCLAIMER

        return DISCLAIMER

    def get_recommended_doctors(self, obj):
        doctors = self.context.get("recommended_doctors")
        if doctors is None:
            return []
        return PatientDoctorSerializer(doctors, many=True).data