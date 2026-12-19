"""Booking honesty: affirm detection, fake-success block, backup prepare/confirm."""

from __future__ import annotations

import json
from datetime import date
from django.test import SimpleTestCase, TestCase

from assistant.booking_honesty import (
    apply_booking_honesty,
    claims_booking_success,
    is_affirmative,
    maybe_prepare_from_date_number,
)
from assistant.context import ClinicContext
from assistant.services import slots as slot_svc
from assistant.tests import factories as f
from assistant.tools import build_tools
from appointments.services import pakistan_today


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

    def _future_date(self):
        dates = slot_svc.next_available_dates(self.doctor, self.clinic, limit=5)
        today = pakistan_today()
        chosen = next(d for d in dates if date.fromisoformat(d["date"]) > today)
        return chosen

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

    def test_date_number_prepares_draft_with_tentative_time(self):
        chosen = self._future_date()
        self.session["last_offered_dates"] = {
            "doctor_id": self.doctor.id,
            "items": [
                {"date": chosen["date"], "date_label": chosen["date_label"]}
            ],
        }
        tool_results: list = []
        reply = apply_booking_honesty(
            reply="I will book it now, confirmed Token ZZ-999",
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=tool_results,
        )
        self.assertTrue(self.session.get("pending"))
        pending = self.session["pending"]
        self.assertEqual(pending["token_date"], chosen["date"])
        self.assertNotIn("slot_time", pending)
        self.assertIn("Draft ready", reply)
        self.assertIn("Reporting time", reply)
        self.assertNotIn("ZZ-999", reply)
        self.assertTrue(
            any(r["name"] == "prepare_booking" and r["ok"] for r in tool_results)
        )

    def test_yes_with_pending_confirms_in_db(self):
        chosen = self._future_date()
        self.session["turn_no"] = 1
        prep = json.loads(
            self.tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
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
        self.assertIn("Reporting time:", reply)
        self.assertNotIn("FAKE-001", reply)
        self.assertTrue(
            any(r["name"] == "confirm_booking" and r["ok"] for r in tool_results)
        )
        from appointments.models import Appointment

        self.assertTrue(
            Appointment.objects.filter(
                patient__phone="923009990001",
                status=Appointment.Status.UPCOMING,
            ).exists()
        )

    def test_maybe_prepare_from_date_number_ignores_without_date_offer(self):
        self.session["last_offered_dates"] = None
        out = maybe_prepare_from_date_number(
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=[],
        )
        self.assertIsNone(out)

    def test_date_number_prepares_once_per_date_offer(self):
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
        tool_results: list = []
        reply = apply_booking_honesty(
            reply="whatever",
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=tool_results,
        )
        self.assertIn("Draft ready", reply)
        self.assertIn("Reporting time", reply)
        self.assertIsNotNone(self.session.get("pending"))
        self.assertNotIn("times list", reply.lower())
        # A second call in the same turn should not re-prepare.
        out = maybe_prepare_from_date_number(
            user_text="1",
            session=self.session,
            tools_by_name=self.tools,
            tool_results=tool_results,
        )
        self.assertIsNone(out)
