"""Auto-cancel UPCOMING appointments once their date has passed."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import TestCase

from appointments.models import Appointment
from appointments.services import (
    auto_cancel_expired_appointments,
    pakistan_today,
)
from assistant.tests import factories as f
from notifications.models import PatientNotification
from patients.services.mr_number import create_patient

PK = ZoneInfo("Asia/Karachi")


class AutoCancelExpiredAppointmentsTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Expiry Clinic")
        self.doctor = f.make_doctor(username="expiry_doc", clinic=self.clinic)
        self.patient = f.make_patient("03001230001", name="Expiry Patient")

    def _appt(self, *, day: date, token_number: int, status: str = Appointment.Status.UPCOMING):
        scheduled = datetime.combine(day, time(9, 0)).replace(tzinfo=PK)
        return Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=scheduled,
            token_date=day,
            token_number=token_number,
            status=status,
        )

    def test_cancels_only_past_upcoming_appointments(self):
        today = pakistan_today()
        yesterday = today - timedelta(days=1)
        past_completed = self._appt(
            day=yesterday,
            token_number=10,
            status=Appointment.Status.COMPLETED,
        )
        past_rejected = self._appt(
            day=yesterday - timedelta(days=1),
            token_number=11,
            status=Appointment.Status.REJECTED,
        )
        expired = self._appt(day=yesterday, token_number=1)
        today_upcoming = self._appt(day=today, token_number=2)
        tomorrow_upcoming = self._appt(day=today + timedelta(days=1), token_number=3)

        count = auto_cancel_expired_appointments()

        self.assertEqual(count, 1)
        expired.refresh_from_db()
        self.assertEqual(expired.status, Appointment.Status.CANCELLED)
        self.assertIn("Auto-cancelled", expired.notes)
        for untouched in (past_completed, past_rejected, today_upcoming, tomorrow_upcoming):
            untouched.refresh_from_db()
        self.assertEqual(past_completed.status, Appointment.Status.COMPLETED)
        self.assertEqual(past_rejected.status, Appointment.Status.REJECTED)
        self.assertEqual(today_upcoming.status, Appointment.Status.UPCOMING)
        self.assertEqual(tomorrow_upcoming.status, Appointment.Status.UPCOMING)

    def test_idempotent_second_run_returns_zero(self):
        yesterday = pakistan_today() - timedelta(days=1)
        self._appt(day=yesterday, token_number=1)

        self.assertEqual(auto_cancel_expired_appointments(), 1)
        self.assertEqual(auto_cancel_expired_appointments(), 0)

    def test_management_command_and_dry_run(self):
        yesterday = pakistan_today() - timedelta(days=1)
        appt = self._appt(day=yesterday, token_number=1)

        out = StringIO()
        call_command(
            "auto_cancel_expired_appointments",
            "--dry-run",
            stdout=out,
        )
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.UPCOMING)
        self.assertIn("Would auto-cancel 1", out.getvalue())

        out2 = StringIO()
        call_command("auto_cancel_expired_appointments", stdout=out2)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)
        self.assertIn("Auto-cancelled 1", out2.getvalue())

    def test_celery_task_calls_service(self):
        from appointments.tasks import auto_cancel_expired_appointments_task

        yesterday = pakistan_today() - timedelta(days=1)
        self._appt(day=yesterday, token_number=1)

        self.assertEqual(auto_cancel_expired_appointments_task.run(), 1)

    def test_past_auto_cancel_does_not_create_queue_notification(self):
        user_a = f.make_user("expiry_patient_a", role="patient")
        user_b = f.make_user("expiry_patient_b", role="patient")
        patient_a = create_patient(
            phone="03001230011", name="Patient A", user=user_a
        )
        patient_b = create_patient(
            phone="03001230012", name="Patient B", user=user_b
        )
        yesterday = pakistan_today() - timedelta(days=1)
        for idx, patient in enumerate((patient_a, patient_b), start=1):
            Appointment.objects.create(
                patient=patient,
                doctor=self.doctor,
                clinic=self.clinic,
                scheduled_at=datetime.combine(yesterday, time(9, idx)).replace(
                    tzinfo=PK
                ),
                token_date=yesterday,
                token_number=100 + idx,
                status=Appointment.Status.UPCOMING,
            )
        PatientNotification.objects.all().delete()

        self.assertEqual(auto_cancel_expired_appointments(), 2)
        self.assertEqual(PatientNotification.objects.count(), 0)
