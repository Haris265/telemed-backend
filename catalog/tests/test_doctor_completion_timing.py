"""Completed visits always carry visit start/end timing."""

from __future__ import annotations

from datetime import time, timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from appointments.services import book_token, pakistan_today
from assistant.tests import factories as f
from patients.services.mr_number import create_patient


class DoctorCompletionTimingTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = f.make_clinic(name="Completion Timing Clinic")
        self.doctor = f.make_doctor(
            username="completion_doc", clinic=self.clinic, session_time=30
        )
        self.patient = create_patient(
            phone="03001441002", name="Completion Patient"
        )
        self.client.force_authenticate(user=self.doctor.user)

    def _book(self):
        return book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=time(10, 0),
            clinic=self.clinic,
        )

    def test_completing_without_timer_sets_start_and_end(self):
        appt = self._book()
        res = self.client.patch(
            f"/api/doctor/appointments/{appt.id}/",
            {"status": "completed"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        appt.refresh_from_db()
        self.assertEqual(appt.status, "completed")
        self.assertIsNotNone(appt.visit_started_at)
        self.assertIsNotNone(appt.visit_ended_at)

    def test_completing_with_start_keeps_start_and_sets_end(self):
        appt = self._book()
        started = timezone.now() - timedelta(minutes=20)
        appt.visit_started_at = started
        appt.save(update_fields=["visit_started_at"])

        res = self.client.patch(
            f"/api/doctor/appointments/{appt.id}/",
            {"status": "completed"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        appt.refresh_from_db()
        self.assertEqual(appt.visit_started_at, started)
        self.assertIsNotNone(appt.visit_ended_at)
