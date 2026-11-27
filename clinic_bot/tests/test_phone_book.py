"""Phone normalize + book-slot phone errors."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import ClinicAdminProfile
from appointments.models import Appointment
from assistant.tests.factories import make_clinic, make_doctor, seed_week_availability
from billing.tests import unlock_clinic
from clinic_bot.booking_slots import normalize_patient_phone, open_slots_for_doctor
from clinic_bot.session_store import clear_memory_sessions, load_session, save_session
from clinic_bot.tools import build_admin_tools
from clinic_bot.context import build_context

User = get_user_model()


class NormalizePatientPhoneTests(SimpleTestCase):
    def test_dashed_local_mobile(self):
        self.assertEqual(normalize_patient_phone("0306-111-2222"), "03061112222")

    def test_country_code_92(self):
        self.assertEqual(normalize_patient_phone("923061112222"), "03061112222")

    def test_short_invalid(self):
        self.assertIsNone(normalize_patient_phone("123"))
        self.assertIsNone(normalize_patient_phone(""))


class BookSlotPhoneTests(TestCase):
    def setUp(self):
        clear_memory_sessions()
        self.client = APIClient()
        self.clinic = make_clinic(name="Phone Book Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="phone_book_admin",
            email="phone_book@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="phone_book_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.client.force_authenticate(user=self.admin)

    def _open_slot(self):
        days = open_slots_for_doctor(self.doctor, self.clinic, days=14)
        day = next(d for d in days if d["slots"])
        return day["date"], day["slots"][0]

    def test_book_slot_with_dashed_phone_in_pending(self):
        token_date, slot = self._open_slot()
        session = load_session(self.clinic.id, self.admin.pk, "phone-sess-ok")
        session["pending_booking"] = {
            "doctor_id": self.doctor.id,
            "patient_name": "haris",
            "patient_phone": "0306-111-2222",
            "token_date": token_date,
        }
        save_session(session)
        res = self.client.post(
            "/api/clinic-bot/book-slot/",
            {
                "session_id": "phone-sess-ok",
                "date": token_date,
                "time": slot["time"],
                "doctor_id": self.doctor.id,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["outcome"], "ok")
        self.assertTrue(
            Appointment.objects.filter(
                clinic=self.clinic, doctor=self.doctor, token_date=token_date
            ).exists()
        )

    def test_book_slot_short_phone_returns_invalid_phone(self):
        token_date, slot = self._open_slot()
        session = load_session(self.clinic.id, self.admin.pk, "phone-sess-bad")
        session["pending_booking"] = {
            "doctor_id": self.doctor.id,
            "patient_name": "haris",
            "patient_phone": "123",
            "token_date": token_date,
        }
        save_session(session)
        res = self.client.post(
            "/api/clinic-bot/book-slot/",
            {
                "session_id": "phone-sess-bad",
                "date": token_date,
                "time": slot["time"],
                "doctor_id": self.doctor.id,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(res.data["outcome"], "invalid_phone")
        self.assertNotIn("ErrorDetail", res.data["reply"])

    def test_get_open_slots_rejects_bad_phone(self):
        ctx = build_context(clinic=self.clinic, user=self.admin)
        session: dict = {}
        tools = {t.name: t for t in build_admin_tools(ctx, session)}
        raw = tools["get_open_slots"].invoke(
            {
                "doctor_id": self.doctor.id,
                "patient_name": "haris",
                "patient_phone": "99",
            }
        )
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["code"], "invalid_phone")
