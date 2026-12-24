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


def _already_sent(
    *,
    user,
    kind: str,
    appointment: Appointment | None = None,
    extra_key: str | None = None,
    extra_value=None,
) -> bool:
    """True if the same notification kind was already created for this user today."""
    qs = PatientNotification.objects.filter(
        user=user,
        kind=kind,
        created_at__date=timezone.localdate(),
    )
    if appointment is not None:
        qs = qs.filter(appointment=appointment)
    if extra_key is None:
        return qs.exists()
    for row in qs.only("data"):
        if (row.data or {}).get(extra_key) == extra_value:
            return True
    return False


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


def notify_appointment_cancelled(appointment: Appointment) -> PatientNotification | None:
    """Notify the patient when their upcoming appointment is cancelled/rejected."""
    if appointment.status not in (
        Appointment.Status.CANCELLED,
        Appointment.Status.REJECTED,
    ):
        return None
    if appointment.token_date < pakistan_today():
        return None
    user = getattr(appointment.patient, "user", None)
    if user is None:
        return None
    rejected = appointment.status == Appointment.Status.REJECTED
    try:
        title = "Appointment rejected" if rejected else "Appointment cancelled"
        body = (
            f"Token {appointment.token_code} with Dr. {appointment.doctor.full_name} "
            f"on {appointment.token_date.strftime('%d %b %Y')} was "
            f"{'rejected' if rejected else 'cancelled'}."
        )
        return notify_user(
            user=user,
            kind=PatientNotification.Kind.APPOINTMENT_CANCELLED,
            title=title,
            body=body,
            data={
                "type": "appointment_cancelled",
                "appointment_id": appointment.id,
                "token_code": appointment.token_code,
                "token_number": appointment.token_number,
                "status": str(appointment.status),
            },
            appointment=appointment,
        )
    except Exception:
        logger.exception(
            "Cancellation notification failed for appointment %s", appointment.pk
        )
        return None


def notify_doctor_vacation(link) -> int:
    """Notify patients with upcoming appointments affected by a doctor vacation."""
    if not getattr(link, "on_vacation", False):
        return 0
    today = pakistan_today()
    qs = (
        Appointment.objects.filter(
            doctor_id=link.doctor_id,
            clinic_id=link.clinic_id,
            status=Appointment.Status.UPCOMING,
            token_date__gte=today,
        )
        .select_related("patient", "doctor", "clinic")
    )
    if link.vacation_from:
        qs = qs.filter(token_date__gte=link.vacation_from)
    if link.vacation_until:
        qs = qs.filter(token_date__lte=link.vacation_until)

    period = ""
    if link.vacation_from and link.vacation_until:
        period = (
            f" from {link.vacation_from.strftime('%d %b %Y')} "
            f"to {link.vacation_until.strftime('%d %b %Y')}"
        )
    elif link.vacation_from:
        period = f" from {link.vacation_from.strftime('%d %b %Y')}"
    elif link.vacation_until:
        period = f" until {link.vacation_until.strftime('%d %b %Y')}"

    sent = 0
    for appt in qs:
        user = getattr(appt.patient, "user", None)
        if user is None:
            continue
        try:
            if _already_sent(
                user=user,
                kind=PatientNotification.Kind.DOCTOR_VACATION,
                appointment=appt,
            ):
                continue
            body = (
                f"Dr. {appt.doctor.full_name} is on vacation{period}. "
                f"Your appointment Token {appt.token_code} on "
                f"{appt.token_date.strftime('%d %b %Y')} may be affected — "
                "please contact the clinic."
            )
            notify_user(
                user=user,
                kind=PatientNotification.Kind.DOCTOR_VACATION,
                title="Doctor on vacation",
                body=body,
                data={
                    "type": "doctor_vacation",
                    "appointment_id": appt.id,
                    "token_code": appt.token_code,
                    "token_date": appt.token_date.isoformat(),
                },
                appointment=appt,
            )
            sent += 1
        except Exception:
            logger.exception(
                "Vacation notification failed for appointment %s", appt.pk
            )
    return sent


def notify_follow_up_reminder(attachment) -> int:
    """Notify patient and doctor about tomorrow's follow-up visit."""
    appt = attachment.appointment
    follow_up = attachment.follow_up_at
    if follow_up is None:
        return 0
    when = pakistan_localtime(follow_up).strftime("%d %b %Y, %I:%M %p")
    sent = 0

    patient_user = getattr(appt.patient, "user", None)
    if patient_user is not None:
        try:
            if not _already_sent(
                user=patient_user,
                kind=PatientNotification.Kind.FOLLOW_UP,
                extra_key="attachment_id",
                extra_value=attachment.id,
            ):
                notify_user(
                    user=patient_user,
                    kind=PatientNotification.Kind.FOLLOW_UP,
                    title="Follow-up visit reminder",
                    body=(
                        f"Your follow-up with Dr. {appt.doctor.full_name} is "
                        f"scheduled on {when}."
                    ),
                    data={
                        "type": "follow_up",
                        "appointment_id": appt.id,
                        "attachment_id": attachment.id,
                        "follow_up_at": follow_up.isoformat(),
                    },
                    appointment=appt,
                )
                sent += 1
        except Exception:
            logger.exception(
                "Patient follow-up notification failed for attachment %s",
                attachment.pk,
            )

    doctor_user = getattr(appt.doctor, "user", None)
    if doctor_user is not None:
        try:
            if not _already_sent(
                user=doctor_user,
                kind=PatientNotification.Kind.FOLLOW_UP_VISIT,
                extra_key="attachment_id",
                extra_value=attachment.id,
            ):
                notify_user(
                    user=doctor_user,
                    kind=PatientNotification.Kind.FOLLOW_UP_VISIT,
                    title="Follow-up visit tomorrow",
                    body=f"Follow-up visit: {appt.patient.name} on {when}.",
                    data={
                        "type": "follow_up_visit",
                        "appointment_id": appt.id,
                        "attachment_id": attachment.id,
                        "follow_up_at": follow_up.isoformat(),
                    },
                    appointment=appt,
                )
                sent += 1
        except Exception:
            logger.exception(
                "Doctor follow-up notification failed for attachment %s",
                attachment.pk,
            )
    return sent


def notify_today_appointments(doctor, appointments) -> PatientNotification | None:
    """Morning summary of today's appointments for the doctor."""
    user = getattr(doctor, "user", None)
    if user is None:
        return None
    appts = list(appointments)
    if not appts:
        return None
    if _already_sent(
        user=user, kind=PatientNotification.Kind.TODAY_APPOINTMENT
    ):
        return None
    first = appts[0]
    try:
        body = (
            f"You have {len(appts)} appointment(s) today. "
            f"First: Token {first.token_code} at {_reporting_label(first)}."
        )
        return notify_user(
            user=user,
            kind=PatientNotification.Kind.TODAY_APPOINTMENT,
            title="Today's appointments",
            body=body,
            data={
                "type": "today_appointment",
                "date": pakistan_today().isoformat(),
                "count": len(appts),
                "first_appointment_id": first.id,
                "first_token_code": first.token_code,
            },
        )
    except Exception:
        logger.exception("Today's appointments notification failed for %s", doctor.pk)
        return None


def notify_subscription_due(doctor, subscription) -> PatientNotification | None:
    """Notify a doctor when their subscription is expiring or has expired."""
    user = getattr(doctor, "user", None)
    if user is None:
        return None
    if _already_sent(
        user=user,
        kind=PatientNotification.Kind.SUBSCRIPTION_DUE,
        extra_key="subscription_id",
        extra_value=subscription.id,
    ):
        return None
    today = pakistan_today()
    try:
        if subscription.end_date < today:
            body = (
                f"Your subscription expired on "
                f"{subscription.end_date.strftime('%d %b %Y')}. "
                "Please renew to keep your profile active."
            )
        else:
            body = (
                f"Your subscription is due on "
                f"{subscription.end_date.strftime('%d %b %Y')}. Please renew it."
            )
        return notify_user(
            user=user,
            kind=PatientNotification.Kind.SUBSCRIPTION_DUE,
            title="Subscription due",
            body=body,
            data={
                "type": "subscription_due",
                "subscription_id": subscription.id,
                "end_date": subscription.end_date.isoformat(),
            },
        )
    except Exception:
        logger.exception(
            "Subscription notification failed for subscription %s", subscription.pk
        )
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
