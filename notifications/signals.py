"""Appointment signals → patient notifications."""

from __future__ import annotations

import logging

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from appointments.models import Appointment
from catalog.models import DoctorClinic

from .services import (
    notify_appointment_booked,
    notify_appointment_cancelled,
    notify_doctor_vacation,
    notify_queue_turn,
)

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Appointment)
def _capture_previous_status(sender, instance, update_fields=None, **kwargs):
    if not instance.pk:
        return
    if update_fields is not None and "status" not in update_fields:
        instance._previous_status = instance.status
        return
    instance._previous_status = (
        Appointment.objects.filter(pk=instance.pk)
        .values_list("status", flat=True)
        .first()
    )


@receiver(post_save, sender=Appointment)
def _appointment_notifications(sender, instance, created, **kwargs):
    try:
        if created:
            notify_appointment_booked(instance)
            return
        previous = getattr(instance, "_previous_status", None)
        if previous is None or previous == instance.status:
            return
        if instance.status in (
            Appointment.Status.CANCELLED,
            Appointment.Status.REJECTED,
        ):
            notify_appointment_cancelled(instance)
        if instance.status in (
            Appointment.Status.COMPLETED,
            Appointment.Status.CANCELLED,
            Appointment.Status.REJECTED,
        ):
            notify_queue_turn(instance)
    except Exception:
        logger.exception("Appointment notification signal failed for %s", instance.pk)


@receiver(post_save, sender=DoctorClinic)
def _doctor_vacation_notifications(sender, instance, **kwargs):
    if not instance.on_vacation:
        return
    try:
        notify_doctor_vacation(instance)
    except Exception:
        logger.exception(
            "Doctor vacation notification signal failed for link %s", instance.pk
        )
