"""One active appointment per patient per day rule + duplicate cleanup."""

from __future__ import annotations

from datetime import time, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from appointments.models import Appointment
from appointments.services import (
    SameDayAppointmentExists,
    book_token,
    pakistan_today,
)
from assistant.tests import factories as f
from patients.services.mr_number import create_patient

User = get_user_model()


class SameDayBookingRuleTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Same Day Clinic")
        self.doctor = f.make_doctor(
            username="same_day_doc", clinic=self.clinic, session_time=30
        )
        self.other_doctor = f.make_doctor(
            username="same_day_doc_2", clinic=self.clinic, session_time=30
        )
        self.patient = f.make_patient("03001231001", name="Same Day Patient")
        self.day = pakistan_today() + timedelta(days=2)

    def test_second_same_day_booking_is_blocked(self):
        first = book_token(
            self.patient,
            self.doctor,
            self.day,
            slot_time=time(10, 0),
            clinic=self.clinic,
        )

        with self.assertRaises(SameDayAppointmentExists) as ctx:
            book_token(
                self.patient,
                self.doctor,
                self.day,
                slot_time=time(10, 30),
                clinic=self.clinic,
            )
        self.assertEqual(ctx.exception.appointment.id, first.id)
        self.assertIn("Only one appointment per day", str(ctx.exception))
        self.assertEqual(
            Appointment.objects.filter(
                patient=self.patient,
                token_date=self.day,
                status=Appointment.Status.UPCOMING,
            ).count(),
            1,
        )

    def test_second_same_day_booking_different_doctor_is_blocked(self):
        book_token(
            self.patient,
            self.doctor,
            self.day,
            slot_time=time(11, 0),
            clinic=self.clinic,
        )
        with self.assertRaises(SameDayAppointmentExists):
            book_token(
                self.patient,
                self.other_doctor,
                self.day,
                slot_time=time(11, 0),
                clinic=self.clinic,
            )

    def test_different_date_is_allowed(self):
        first = book_token(
            self.patient,
            self.doctor,
            self.day,
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        second = book_token(
            self.patient,
            self.doctor,
            self.day + timedelta(days=1),
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        self.assertNotEqual(first.id, second.id)

    def test_rebook_same_day_after_cancel_allowed(self):
        first = book_token(
            self.patient,
            self.doctor,
            self.day,
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        first.status = Appointment.Status.CANCELLED
        first.save(update_fields=["status"])

        again = book_token(
            self.patient,
            self.doctor,
            self.day,
            slot_time=time(10, 30),
            clinic=self.clinic,
        )
        self.assertEqual(again.status, Appointment.Status.UPCOMING)


class SameDayBookingApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = f.make_clinic(name="Same Day API Clinic")
        self.doctor = f.make_doctor(
            username="same_day_api_doc", clinic=self.clinic, session_time=30
        )
        f.seed_week_availability(self.doctor, self.clinic)
        self.user = User.objects.create_user(
            username="same_day_api_patient",
            email="same_day_api_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03001231002", name="API Patient", user=self.user
        )
        self.client.force_authenticate(user=self.user)

        from appointments.services import (
            generate_slots_for_windows,
            upcoming_available_dates,
        )

        today = pakistan_today()
        options = upcoming_available_dates(self.doctor, clinic=self.clinic)
        chosen = next(
            o for o in options if o["date"] > today.isoformat()
        )
        self.day = chosen["date"]
        windows = chosen.get("windows") or [
            {"start": chosen["start"], "end": chosen["end"]}
        ]
        slots = generate_slots_for_windows(windows, self.doctor.session_time)
        self.slot1 = slots[0].strftime("%H:%M:%S")
        self.slot2 = slots[1].strftime("%H:%M:%S")

    def _payload(self, slot_time: str):
        return {
            "doctor_uuid": str(self.doctor.uuid),
            "clinic_id": self.clinic.id,
            "token_date": self.day,
            "slot_time": slot_time,
        }

    def test_api_blocks_second_same_day_booking(self):
        res1 = self.client.post(
            "/api/patient/appointments/", self._payload(self.slot1), format="json"
        )
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED, res1.data)

        res2 = self.client.post(
            "/api/patient/appointments/", self._payload(self.slot2), format="json"
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST, res2.data)
        self.assertIn("Only one appointment per day", res2.data["detail"])


class DuplicateSameDayCleanupCommandTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Cleanup Clinic")
        self.doctor = f.make_doctor(username="cleanup_doc", clinic=self.clinic)
        self.patient = f.make_patient("03001231003", name="Cleanup Patient")
        self.day = pakistan_today() + timedelta(days=1)

    def _make(self, token_number: int, day=None):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        day = day or self.day
        scheduled = datetime.combine(day, time(9, 0)).replace(
            tzinfo=ZoneInfo("Asia/Karachi")
        )
        return Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=scheduled,
            token_date=day,
            token_number=token_number,
            status=Appointment.Status.UPCOMING,
        )

    def test_cleanup_keeps_earliest_and_cancels_duplicates(self):
        first = self._make(1)
        dup1 = self._make(2)
        dup2 = self._make(3)
        other_day = self._make(1, day=self.day + timedelta(days=1))

        out = StringIO()
        call_command("cleanup_duplicate_same_day_bookings", "--dry-run", stdout=out)
        self.assertIn("Would cancel 2", out.getvalue())
        dup1.refresh_from_db()
        self.assertEqual(dup1.status, Appointment.Status.UPCOMING)

        out2 = StringIO()
        call_command("cleanup_duplicate_same_day_bookings", stdout=out2)
        self.assertIn("Cancelled 2", out2.getvalue())
        for appt, expected in (
            (first, Appointment.Status.UPCOMING),
            (dup1, Appointment.Status.CANCELLED),
            (dup2, Appointment.Status.CANCELLED),
            (other_day, Appointment.Status.UPCOMING),
        ):
            appt.refresh_from_db()
            self.assertEqual(appt.status, expected)
        self.assertIn("duplicate same-day booking", dup1.notes)

        # Second run is a no-op.
        out3 = StringIO()
        call_command("cleanup_duplicate_same_day_bookings", stdout=out3)
        self.assertIn("Cancelled 0", out3.getvalue())
