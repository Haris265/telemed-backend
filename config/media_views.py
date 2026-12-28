"""Authenticated download for PHI media (visit attachments + payment slips)."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponseForbidden
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from appointments.models import Appointment, VisitAttachment

PHI_PREFIXES = ("visit_attachments/", "payment_slips/")
MEDIA_URL_SALT = "protected-media-url"


def protected_media_url(relative_path: str, request=None) -> str:
    rel = (relative_path or "").lstrip("/")
    sig = quote(signing.TimestampSigner(salt=MEDIA_URL_SALT).sign(rel), safe="")
    api_path = f"/api/media/protected/{rel}?sig={sig}"
    if request is not None:
        return request.build_absolute_uri(api_path)
    return api_path


def _user_may_access_appointment(user, appointment: Appointment) -> bool:
    role = getattr(user, "role", None)
    if role in ("admin", "superadmin"):
        return True
    if role == "doctor":
        doctor = getattr(user, "doctor_profile", None)
        return bool(doctor and appointment.doctor_id == doctor.id)
    if role == "patient":
        patient = getattr(user, "patient_profile", None)
        return bool(patient and appointment.patient_id == patient.id)
    if role == "clinic_admin":
        profile = getattr(user, "clinic_admin_profile", None)
        return bool(
            profile
            and appointment.clinic_id
            and appointment.clinic_id == profile.clinic_id
        )
    return False


class ProtectedMediaView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, path: str):
        rel = (path or "").lstrip("/")
        if not rel.startswith(PHI_PREFIXES) or ".." in rel.split("/"):
            return HttpResponseForbidden("Forbidden path.")

        media_root = Path(settings.MEDIA_ROOT).resolve()
        full = (media_root / rel).resolve()
        if not str(full).startswith(str(media_root)) or not full.is_file():
            raise Http404("Not found.")

        signed_ok = self._signed_request_valid(request, rel)
        if not signed_ok:
            user = getattr(request, "user", None)
            if not user or not user.is_authenticated:
                raise NotAuthenticated(
                    "Authentication credentials were not provided."
                )
            if not self._authorized(user, rel):
                raise PermissionDenied("Not allowed.")

        content_type, _ = mimetypes.guess_type(str(full))
        return FileResponse(
            full.open("rb"),
            content_type=content_type or "application/octet-stream",
            as_attachment=False,
            filename=full.name,
        )

    def _signed_request_valid(self, request, rel: str) -> bool:
        sig = request.query_params.get("sig")
        if not sig:
            return False
        max_age = int(
            getattr(settings, "PROTECTED_MEDIA_URL_MAX_AGE_SECONDS", 3600)
            or 3600
        )
        try:
            unsigned = signing.TimestampSigner(salt=MEDIA_URL_SALT).unsign(
                sig, max_age=max_age
            )
        except (signing.BadSignature, ValueError):
            return False
        return unsigned == rel

    def _authorized(self, user, rel: str) -> bool:
        if rel.startswith("visit_attachments/"):
            att = (
                VisitAttachment.objects.select_related("appointment")
                .filter(file=rel)
                .first()
            )
            if att is None:
                return False
            return _user_may_access_appointment(user, att.appointment)

        if rel.startswith("payment_slips/"):
            appt = (
                Appointment.objects.filter(payment_slip=rel)
                .select_related("doctor", "patient", "clinic")
                .first()
            )
            if appt is None:
                return False
            return _user_may_access_appointment(user, appt)

        return False
