from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand

from appointments.models import Appointment
from appointments.services import pakistan_today
from catalog.models import DoctorSubscription


class Command(BaseCommand):
    help = "Daily doctor notifications: today's appointments + subscription due."

    def handle(self, *args, **options):
        from notifications.services import (
            notify_subscription_due,
            notify_today_appointments,
        )

        today = pakistan_today()

        appts = (
            Appointment.objects.filter(
                status=Appointment.Status.UPCOMING,
                token_date=today,
                doctor__is_active=True,
            )
            .select_related("doctor", "doctor__user", "patient", "clinic")
            .order_by("doctor_id", "token_number", "id")
        )
        grouped: dict[int, tuple] = {}
        for appt in appts:
            if appt.doctor_id not in grouped:
                grouped[appt.doctor_id] = (appt.doctor, [])
            grouped[appt.doctor_id][1].append(appt)

        sent_appointments = 0
        for doctor, rows in grouped.values():
            if notify_today_appointments(doctor, rows):
                sent_appointments += 1

        horizon = today + timedelta(days=3)
        subscriptions = (
            DoctorSubscription.objects.filter(
                is_active=True,
                end_date__lte=horizon,
            )
            .select_related("doctor", "doctor__user")
            .order_by("end_date", "id")
        )
        sent_subscriptions = 0
        for subscription in subscriptions:
            if notify_subscription_due(subscription.doctor, subscription):
                sent_subscriptions += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Doctor notifications: today_appointments={sent_appointments} "
                f"subscription_due={sent_subscriptions}"
            )
        )
