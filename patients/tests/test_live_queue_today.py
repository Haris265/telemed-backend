"""Live queue endpoints only return today's appointments."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from appointments.models import Appointment
from appointments.services import pakistan_today
from assistant.tests.factories import make_clinic, make_doctor
from patients.services.mr_number import create_patient

User = get_user_model()


class PatientLiveQueueTodayOnlyTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="Queue Clinic")
        self.doctor = make_doctor(
            username="queue_doc",
            first_name="Queue",
            last_name="Doctor",
            clinic=self.clinic,
        )
        self.user = User.objects.create_user(
            username="queue_patient",
            email="queue_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03069998877",
            name="Queue Patient",
            user=self.user,
        )
        self.client.force_authenticate(user=self.user)

    def _make_appointment(self, *, day, token_number: int) -> Appointment:
        return Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=timezone.now(),
            token_date=day,
            token_number=token_number,
            status=Appointment.Status.UPCOMING,
            notes="",
        )

    def test_lookup_returns_todays_appointment(self):
        self._make_appointment(day=pakistan_today(), token_number=7)

        res = self.client.get("/api/patient/queue/lookup/?token=7")

        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["token_number"], 7)
        self.assertTrue(res.data["is_today"])

    def test_lookup_does_not_fall_back_to_previous_day(self):
        self._make_appointment(
            day=pakistan_today() - timedelta(days=1), token_number=7
        )

        res = self.client.get("/api/patient/queue/lookup/?token=7")

        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_lookup_ignores_today_flag_and_stays_on_today(self):
        self._make_appointment(
            day=pakistan_today() + timedelta(days=1), token_number=8
        )

        res = self.client.get("/api/patient/queue/lookup/?token=8&today=0")

        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_appointment_queue_rejects_future_appointment(self):
        appt = self._make_appointment(
            day=pakistan_today() + timedelta(days=1), token_number=9
        )

        res = self.client.get(f"/api/patient/appointments/{appt.pk}/queue/")

        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("today", res.data["detail"].lower())

    def test_appointment_queue_allows_todays_appointment(self):
        appt = self._make_appointment(day=pakistan_today(), token_number=9)

        res = self.client.get(f"/api/patient/appointments/{appt.pk}/queue/")

        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["token_number"], 9)
