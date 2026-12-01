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
