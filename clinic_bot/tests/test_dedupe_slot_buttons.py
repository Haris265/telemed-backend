"""Slot chips must not repeat the same times across multiple days."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import ClinicAdminProfile
from assistant.tests.factories import make_clinic, make_doctor, seed_week_availability
from billing.tests import unlock_clinic
from clinic_bot.booking_slots import open_slots_for_doctor, slot_buttons_from_days
from clinic_bot.context import build_context
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class DedupeSlotButtonsTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Dedupe Slots Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="dedupe_slot_admin",
            email="dedupe_slot@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="dedupe_slot_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.ctx = build_context(clinic=self.clinic, user=self.admin)

    def test_slot_buttons_from_days_single_day_only(self):
        days = open_slots_for_doctor(self.doctor, self.clinic, days=7)
        self.assertGreaterEqual(len(days), 2)
        first_with_slots = next(d for d in days if d["slots"])
        buttons = slot_buttons_from_days(
            days, doctor_id=self.doctor.id, single_day=True
        )
        self.assertEqual(len(buttons), len(first_with_slots["slots"]))
        self.assertTrue(all(b["date"] == first_with_slots["date"] for b in buttons))
        times = [b["time"] for b in buttons]
        self.assertEqual(len(times), len(set(times)))

    def test_get_open_slots_without_date_does_not_duplicate_chip_times(self):
        days = open_slots_for_doctor(self.doctor, self.clinic, days=7)
        self.assertGreaterEqual(len(days), 2)
        first_with_slots = next(d for d in days if d["slots"])

        session: dict = {}
        tools = {t.name: t for t in build_admin_tools(self.ctx, session)}
        # Multi-day JSON may hit tool-result truncation; chips live on the session.
        tools["get_open_slots"].invoke({"doctor_id": self.doctor.id})
        buttons = session.get("last_slot_buttons") or []
        self.assertEqual(len(buttons), len(first_with_slots["slots"]))
        times = [b["time"] for b in buttons]
        self.assertEqual(len(times), len(set(times)))
        self.assertEqual({b["date"] for b in buttons}, {first_with_slots["date"]})
        self.assertEqual(
            session.get("pending_booking", {}).get("token_date"),
            first_with_slots["date"],
        )
