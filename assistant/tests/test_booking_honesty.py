"""Booking honesty: affirm detection, fake-success block, backup prepare/confirm."""

from __future__ import annotations

import json
from django.test import SimpleTestCase, TestCase

from assistant.booking_honesty import (
    apply_booking_honesty,
    claims_booking_success,
    is_affirmative,
    maybe_prepare_from_slot_number,
)
from assistant.context import ClinicContext
from assistant.services import slots as slot_svc
from assistant.tests import factories as f
from assistant.tools import build_tools
from appointments.services import pakistan_today
from datetime import date


class AffirmAndClaimTests(SimpleTestCase):
    def test_affirmative_multilingual(self):
        self.assertTrue(is_affirmative("haan"))
        self.assertTrue(is_affirmative("yes"))
        self.assertTrue(is_affirmative("haan confirm karo"))
        self.assertTrue(is_affirmative("ok book"))
        self.assertFalse(is_affirmative("ok"))  # bare ok is too ambiguous
        self.assertFalse(is_affirmative("2"))
        self.assertFalse(is_affirmative("1"))
        self.assertFalse(is_affirmative("slots batao"))

    def test_claims_success(self):
        self.assertTrue(claims_booking_success("Booking confirm ho gayi! Token: AH-001"))
        self.assertTrue(claims_booking_success("Your booking is confirmed. Token HY-003"))
        self.assertFalse(claims_booking_success("Konsa time chahiye? Number bata dein."))


class HonestyBackupTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Honesty Clinic")
        self.spec = f.make_speciality("Dentist")
        self.doctor = f.make_doctor(
            username="honesty_doc",
            first_name="Hammad",
            last_name="Yousuf",
            clinic=self.clinic,
            specialities=[self.spec],
        )
        f.seed_week_availability(self.doctor, self.clinic)
        self.config = f.enable_assistant(self.clinic, plan_code="C")
        self.session = {
            "turn_no": 1,
            "patient_name": "",
            "pending": None,
            "refs": [],
            "messages": [],
            "summary": "",
        }
        self.ctx = ClinicContext(
            clinic=self.clinic,
            config=self.config,
            plan=self.config.plan,
            phone="923009990001",
        )
        self.tools = {t.name: t for t in build_tools(self.ctx, self.session)}

    def _future_slot(self):
        dates = slot_svc.next_available_dates(self.doctor, self.clinic, limit=5)
        today = pakistan_today()
        chosen = next(d for d in dates if date.fromisoformat(d["date"]) > today)
        times = slot_svc.open_times_for_date(
            self.doctor, self.clinic, date.fromisoformat(chosen["date"])
        )
        self.assertGreaterEqual(len(times), 2)
        return chosen, times

    def test_blocks_fake_success_without_confirm_tool(self):
        reply = apply_booking_honesty(
            reply="Booking confirm ho gayi! Token: AH-001",
            user_text="haan",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=[],
        )
        self.assertNotIn("AH-001", reply)
        self.assertIn("confirm nahi", reply.lower())

    def test_number_prepares_from_last_offered_slots(self):
        chosen, times = self._future_slot()
        self.session["last_offered_slots"] = {
            "doctor_id": self.doctor.id,
            "date": chosen["date"],
            "times": [t["time"] for t in times],
            "labels": [t["label"] for t in times],
        }
        tool_results: list = []
        reply = apply_booking_honesty(
            reply="I will book it now, confirmed Token ZZ-999",
            user_text="2",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=tool_results,
        )
        self.assertTrue(self.session.get("pending"))
        self.assertEqual(self.session["pending"]["slot_time"], times[1]["time"])
        self.assertIn("Draft ready", reply)
        self.assertNotIn("ZZ-999", reply)
        self.assertTrue(any(r["name"] == "prepare_booking" and r["ok"] for r in tool_results))

    def test_yes_with_pending_confirms_in_db(self):
        chosen, times = self._future_slot()
        self.session["turn_no"] = 1
        prep = json.loads(
            self.tools["prepare_booking"].invoke(
                {
                    "doctor_id": self.doctor.id,
                    "token_date": chosen["date"],
                    "slot_time": times[1]["time"],
                }
            )
        )
        self.assertTrue(prep["ok"], prep)
        self.session["patient_name"] = "Honesty Patient"
        self.session["turn_no"] = 2
        tool_results: list = []
        reply = apply_booking_honesty(
            reply="Booking confirm ho gayi! Token: FAKE-001",
            user_text="haan",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=tool_results,
        )
        self.assertIn("Token:", reply)
        self.assertNotIn("FAKE-001", reply)
        self.assertTrue(any(r["name"] == "confirm_booking" and r["ok"] for r in tool_results))
        from appointments.models import Appointment

        self.assertTrue(
            Appointment.objects.filter(
                patient__phone="923009990001",
                status=Appointment.Status.UPCOMING,
            ).exists()
        )

    def test_maybe_prepare_ignores_when_only_dates_offered(self):
        self.session["last_offered_slots"] = None
        self.session["last_offered_dates"] = {
            "doctor_id": self.doctor.id,
            "items": [{"date": "2026-12-05", "date_label": "Sat"}],
        }
        out = maybe_prepare_from_slot_number(
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=[],
        )
        self.assertIsNone(out)

    def test_date_number_fetches_times_then_slot_prepares(self):
        # Seed last_offered_dates as availability tool would.
        dates = slot_svc.next_available_dates(self.doctor, self.clinic, limit=3)
        today = pakistan_today()
        future = [d for d in dates if date.fromisoformat(d["date"]) > today]
        self.assertTrue(future)
        self.session["last_offered_dates"] = {
            "doctor_id": self.doctor.id,
            "items": [
                {"date": d["date"], "date_label": d["date_label"]} for d in future
            ],
        }
        self.session["last_offered_slots"] = None
        reply = apply_booking_honesty(
            reply="whatever",
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=[],
        )
        self.assertIn("1.", reply)
        self.assertIsNotNone(self.session.get("last_offered_slots"))
        reply2 = apply_booking_honesty(
            reply="whatever",
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=[],
        )
        self.assertIn("Draft ready", reply2)
        self.assertTrue(self.session.get("pending"))
