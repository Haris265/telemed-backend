"""Celery tasks for appointments (follow-up reminders)."""

from __future__ import annotations

import logging

from celery import shared_task
from django.core.management import call_command

logger = logging.getLogger(__name__)


@shared_task(name="appointments.send_follow_up_reminders")
def send_follow_up_reminders_task() -> str:
    """Daily WhatsApp reminders one day before follow-up visits."""
    logger.info("Running send_follow_up_reminders")
    call_command("send_follow_up_reminders")
    return "ok"


@shared_task(name="appointments.auto_cancel_expired_appointments")
def auto_cancel_expired_appointments_task() -> int:
    """Cancel UPCOMING appointments whose date has passed."""
    from appointments.services import auto_cancel_expired_appointments

    count = auto_cancel_expired_appointments()
    logger.info("auto_cancel_expired_appointments cancelled=%s", count)
    return count
