"""Open slots + book-slot verification for clinic portal bot."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import ClinicAdminProfile
from appointments.models import Appointment
from appointments.services import PAKISTAN_TZ, pakistan_today
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
    seed_week_availability,
)
from billing.tests import unlock_clinic
from clinic_bot.booking_slots import normalize_slot_key, open_slots_for_doctor, verify_slot_open
from clinic_bot.context import build_context
from clinic_bot.session_store import clear_memory_sessions, load_session, save_session
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class SlotBookingToolsTests(TestCase):
    def setUp(self):
        clear_memory_sessions()
        self.clinic = make_clinic(name="Slot Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="slot_admin",
            email="slot_admin@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="slot_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.patient = make_patient("03061112222", "haris")
        self.ctx = build_context(clinic=self.clinic, user=self.admin)
        self.session: dict = {}
        self.tools = {t.name: t for t in build_admin_tools(self.ctx, self.session)}

    def test_get_open_slots_returns_pk_labels_and_pending(self):
        today = pakistan_today().isoformat()
        raw = self.tools["get_open_slots"].invoke(
            {
                "doctor_id": self.doctor.id,
                "date": today,
                "patient_name": "haris",
                "patient_phone": "03061112222",
            }
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        days = data["data"]["days"]
        self.assertTrue(len(days) >= 1)
        slots = days[0]["slots"]
        # Past slots for today may be filtered; still assert structure if any remain
        for s in slots:
            self.assertIn("time", s)
            self.assertTrue("AM" in s["label"] or "PM" in s["label"])
        self.assertEqual(self.session["pending_booking"]["patient_name"], "haris")
        self.assertTrue(isinstance(self.session.get("last_slot_buttons"), list))

    def test_create_rejects_unavailable_slot(self):
        today = pakistan_today().isoformat()
        # Book an open slot first so a specific time may be taken
        days = open_slots_for_doctor(self.doctor, self.clinic, on_date=today, days=1)
        if not days or not days[0]["slots"]:
            # Pick a far-future weekday with availability instead
            tomorrow = (pakistan_today() + timedelta(days=1)).isoformat()
            days = open_slots_for_doctor(
                self.doctor, self.clinic, on_date=tomorrow, days=1
            )
            token_date = tomorrow
        else:
            token_date = today
        self.assertTrue(days and days[0]["slots"], "expected open slots in fixture")
        bad = "03:33:00"
        raw = self.tools["create_appointment"].invoke(
            {
                "patient_name": "haris",
                "patient_phone": "03061112222",
                "doctor_id": self.doctor.id,
                "token_date": token_date,
                "slot_time": bad,
            }
        )
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["code"], "slot_unavailable")

    def test_verify_open_slot_true_for_listed_slot(self):
        # Find any upcoming day with slots
        days = open_slots_for_doctor(self.doctor, self.clinic, days=14)
        self.assertTrue(days)
        day = next(d for d in days if d["slots"])
        slot = day["slots"][0]["time"]
        ok, _ = verify_slot_open(self.doctor, self.clinic, day["date"], slot)
        self.assertTrue(ok)
        self.assertEqual(normalize_slot_key("9:15 AM"), "09:15:00")


class BookSlotApiTests(TestCase):
    def setUp(self):
        clear_memory_sessions()
        self.client = APIClient()
        self.clinic = make_clinic(name="Book API Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="book_api_admin",
            email="book_api@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="book_api_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.client.force_authenticate(user=self.admin)

    def test_book_slot_from_pending(self):
        days = open_slots_for_doctor(self.doctor, self.clinic, days=14)
        day = next(d for d in days if d["slots"])
        slot = day["slots"][0]
        session = load_session(self.clinic.id, self.admin.pk, "book-sess-1")
        session["pending_booking"] = {
            "doctor_id": self.doctor.id,
            "patient_name": "haris",
            "patient_phone": "03063334444",
            "token_date": day["date"],
        }
        save_session(session)

        res = self.client.post(
            "/api/clinic-bot/book-slot/",
            {
                "session_id": "book-sess-1",
                "date": day["date"],
                "time": slot["time"],
                "doctor_id": self.doctor.id,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["outcome"], "ok")
        self.assertTrue(
            Appointment.objects.filter(
                clinic=self.clinic, doctor=self.doctor, token_date=day["date"]
            ).exists()
        )
        refreshed = load_session(self.clinic.id, self.admin.pk, "book-sess-1")
        self.assertFalse(refreshed.get("pending_booking"))
