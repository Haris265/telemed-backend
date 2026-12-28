"""Past-time slot bookings for today are rejected server-side."""

from __future__ import annotations

from datetime import datetime, time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase

from appointments.models import Appointment
from appointments.services import book_token
from assistant.tests import factories as f

PK = ZoneInfo("Asia/Karachi")


class PastSlotBookingTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Past Slot Clinic")
        self.doctor = f.make_doctor(
            username="past_slot_doc", clinic=self.clinic, session_time=30
        )
        self.patient = f.make_patient("03001441001", name="Past Slot Patient")

    def test_today_past_slot_rejected_and_future_slot_allowed(self):
        fixed_now = datetime(2026, 12, 24, 21, 3, 0, tzinfo=PK)
        with patch(
            "appointments.services.pakistan_today",
            return_value=fixed_now.date(),
        ), patch(
            "appointments.services.pakistan_now",
            return_value=fixed_now,
        ):
            with self.assertRaises(ValueError) as ctx:
                book_token(
                    self.patient,
                    self.doctor,
                    fixed_now.date(),
                    slot_time=time(20, 30),
                    clinic=self.clinic,
                )
            self.assertIn("already passed", str(ctx.exception))

            appt = book_token(
                self.patient,
                self.doctor,
                fixed_now.date(),
                slot_time=time(21, 30),
                clinic=self.clinic,
            )
            self.assertEqual(appt.status, Appointment.Status.UPCOMING)
            self.assertEqual(appt.token_number, 1)

    def test_future_date_slot_always_allowed(self):
        # No clock patching: a future date must not be blocked.
        from appointments.services import pakistan_today
        from datetime import timedelta

        appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=time(0, 30),
            clinic=self.clinic,
        )
        self.assertEqual(appt.status, Appointment.Status.UPCOMING)
