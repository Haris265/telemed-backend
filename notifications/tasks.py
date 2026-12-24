"""Celery tasks for notifications."""

from __future__ import annotations

import logging

from celery import shared_task
from django.core.management import call_command

logger = logging.getLogger(__name__)


@shared_task(name="notifications.send_doctor_notifications")
def send_doctor_notifications_task() -> str:
    """Daily doctor notifications: today's appointments + subscription due."""
    logger.info("Running send_doctor_notifications")
    call_command("send_doctor_notifications")
    return "ok"
