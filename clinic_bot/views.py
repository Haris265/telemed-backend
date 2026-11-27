"""Clinic portal bot chat API (clinic-admin JWT)."""

from __future__ import annotations

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsClinicAdmin

from .book_slot import book_slot_from_pending
from .context import build_context
from .engine import run_clinic_admin_turn
from .session_store import delete_session


def _clinic_for(request):
    return request.user.clinic_admin_profile.clinic


class ClinicBotChatView(APIView):
    permission_classes = [IsClinicAdmin]

    def post(self, request):
        data = request.data or {}
        message = str(data.get("message") or "").strip()
        if not message:
            return Response(
                {"detail": "message is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        session_id = data.get("session_id")
        if session_id is not None:
            session_id = str(session_id).strip() or None

        clinic = _clinic_for(request)
        ctx = build_context(clinic=clinic, user=request.user)
        result = run_clinic_admin_turn(
            ctx=ctx,
            message=message,
            session_id=session_id,
        )
        payload = {
            "reply": result.reply,
            "session_id": result.session_id,
            "outcome": result.outcome,
            "tool_calls_made": result.tool_calls_made,
            "slot_buttons": result.slot_buttons or [],
        }
        return Response(payload, status=result.status)


class ClinicBotBookSlotView(APIView):
    """Click-to-book from chat slot chip buttons."""

    permission_classes = [IsClinicAdmin]

    def post(self, request):
        data = request.data or {}
        session_id = str(data.get("session_id") or "").strip() or None
        token_date = str(data.get("date") or "").strip()
        slot_time = str(data.get("time") or "").strip()
        if not token_date or not slot_time:
            return Response(
                {"detail": "date and time are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        doctor_id = data.get("doctor_id")
        try:
            doctor_id_int = int(doctor_id) if doctor_id is not None else None
        except (TypeError, ValueError):
            doctor_id_int = None

        clinic = _clinic_for(request)
        ctx = build_context(clinic=clinic, user=request.user)
        result = book_slot_from_pending(
            ctx=ctx,
            session_id=session_id,
            date=token_date,
            time=slot_time,
            doctor_id=doctor_id_int,
            patient_name=data.get("patient_name"),
            patient_phone=data.get("patient_phone"),
        )
        return Response(
            {
                "reply": result.reply,
                "session_id": result.session_id,
                "outcome": result.outcome,
                "brief": result.brief,
                "slot_buttons": [],
            },
            status=result.status,
        )


class ClinicBotResetView(APIView):
    permission_classes = [IsClinicAdmin]

    def post(self, request):
        data = request.data or {}
        session_id = str(data.get("session_id") or "").strip()
        if not session_id:
            return Response(
                {"detail": "session_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        clinic = _clinic_for(request)
        delete_session(clinic.id, request.user.pk, session_id)
        return Response({"ok": True, "session_id": session_id})
