"""Notification creation + FCM push triggers."""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from appointments.models import Appointment
from appointments.services import format_clock, pakistan_localtime, pakistan_today

from .fcm import push_to_user
from .models import PatientNotification

logger = logging.getLogger(__name__)


def notify_user(
    *,
    user,
    kind: str,
    title: str,
    body: str,
    data: dict | None = None,
    appointment: Appointment | None = None,
) -> PatientNotification | None:
    """Persist an in-app notification and push it to user devices on commit."""
    if user is None:
        return None
    notification = PatientNotification.objects.create(
        user=user,
        kind=kind,
        title=title[:150],
        body=body,
        data=data or {},
        appointment=appointment,
    )
    push_data = {
        "type": str(kind),
        "notification_id": notification.id,
        **(data or {}),
    }

    def _push() -> None:
        try:
            push_to_user(user, notification.title, notification.body, push_data)
        except Exception:
            logger.exception("Push failed for notification %s", notification.id)

    transaction.on_commit(_push)
    return notification


def _reporting_label(appointment: Appointment) -> str:
    reporting = appointment.reporting_time or appointment.scheduled_at
    return format_clock(pakistan_localtime(reporting).time())


def notify_appointment_booked(appointment: Appointment) -> PatientNotification | None:
    user = getattr(appointment.patient, "user", None)
    if user is None:
        return None
    try:
        clinic_name = appointment.clinic.name if appointment.clinic_id else ""
        clinic_part = f" at {clinic_name}" if clinic_name else ""
        title = "Appointment booked"
        body = (
            f"Token {appointment.token_code} with Dr. {appointment.doctor.full_name}"
            f"{clinic_part} on {appointment.token_date.strftime('%d %b %Y')}. "
            f"Reporting time: {_reporting_label(appointment)}."
        )
        return notify_user(
            user=user,
            kind=PatientNotification.Kind.APPOINTMENT_BOOKED,
            title=title,
            body=body,
            data={
                "appointment_id": appointment.id,
                "token_code": appointment.token_code,
                "token_number": appointment.token_number,
                "token_date": appointment.token_date.isoformat(),
            },
            appointment=appointment,
        )
    except Exception:
        logger.exception("Booking notification failed for appointment %s", appointment.pk)
        return None


def notify_queue_turn(completed: Appointment) -> PatientNotification | None:
    """Notify the next upcoming token when one is completed/cancelled."""
    if completed.token_date != pakistan_today():
        return None
    if completed.status not in (
        Appointment.Status.COMPLETED,
        Appointment.Status.CANCELLED,
        Appointment.Status.REJECTED,
    ):
        return None
    next_appt = (
        Appointment.objects.filter(
            doctor=completed.doctor,
            token_date=completed.token_date,
            status=Appointment.Status.UPCOMING,
        )
        .select_related("patient", "doctor", "clinic")
        .order_by("token_number")
        .first()
    )
    if next_appt is None:
        return None
    user = getattr(next_appt.patient, "user", None)
    if user is None:
        return None
    try:
        already = PatientNotification.objects.filter(
            user=user,
            kind=PatientNotification.Kind.QUEUE_TURN,
            appointment=next_appt,
            created_at__date=timezone.localdate(),
        ).exists()
        if already:
            return None
        title = "Your turn is coming up"
        body = (
            f"Token {next_appt.token_code} — Dr. {next_appt.doctor.full_name}. "
            f"Please reach the clinic. Reporting time: {_reporting_label(next_appt)}."
        )
        return notify_user(
            user=user,
            kind=PatientNotification.Kind.QUEUE_TURN,
            title=title,
            body=body,
            data={
                "appointment_id": next_appt.id,
                "token_code": next_appt.token_code,
                "token_number": next_appt.token_number,
                "token_date": next_appt.token_date.isoformat(),
            },
            appointment=next_appt,
        )
    except Exception:
        logger.exception("Queue notification failed for appointment %s", completed.pk)
        return None
