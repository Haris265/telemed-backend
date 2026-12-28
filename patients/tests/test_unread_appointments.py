"""Unread appointments badge API for the patient Live Queue tab."""

from __future__ import annotations

from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from appointments.services import book_token, pakistan_today
from assistant.tests import factories as f
from patients.services.mr_number import create_patient

User = get_user_model()


class UnreadAppointmentsApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = f.make_clinic(name="Unread Clinic")
        self.doctor = f.make_doctor(
            username="unread_doc", clinic=self.clinic, session_time=30
        )
        self.user = User.objects.create_user(
            username="unread_patient",
            email="unread_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03001331001", name="Unread Patient", user=self.user
        )
        self.client.force_authenticate(user=self.user)

    def test_unread_count_marks_seen_and_new_booking_counts(self):
        res = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, {"count": 0})

        book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        res2 = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res2.data, {"count": 1})

        seen = self.client.post("/api/patient/appointments/mark-seen/")
        self.assertEqual(seen.status_code, status.HTTP_200_OK)
        self.assertIn("appointments_seen_at", seen.data)
        res3 = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res3.data, {"count": 0})

        book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=3),
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        res4 = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res4.data, {"count": 1})

    def test_cancelled_or_completed_not_counted_as_unread(self):
        from appointments.models import Appointment

        appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=time(11, 0),
            clinic=self.clinic,
        )
        appt.status = Appointment.Status.CANCELLED
        appt.save(update_fields=["status"])
        res = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res.data, {"count": 0})

    def test_requires_patient_auth(self):
        self.client.force_authenticate(user=None)
        res = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        doctor = User.objects.create_user(
            username="unread_doctor_role", password="pw", role="doctor"
        )
        self.client.force_authenticate(user=doctor)
        res2 = self.client.get("/api/patient/appointments/unread-count/")
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)
