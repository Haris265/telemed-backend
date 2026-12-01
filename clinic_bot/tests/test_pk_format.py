"""Pakistan date/time formatting and appointment brief payloads."""

from __future__ import annotations

import json
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from accounts.models import ClinicAdminProfile
from appointments.models import Appointment
from appointments.services import PAKISTAN_TZ
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
)
from billing.tests import unlock_clinic
from clinic_bot.context import build_context
from clinic_bot.formatting import appointment_brief, format_pk_date, format_pk_time
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class FormatPkHelpersTests(SimpleTestCase):
    def test_format_pk_date(self):
        self.assertEqual(format_pk_date(date(2026, 11, 27)), "27 Nov 2026")
        self.assertEqual(format_pk_date("2026-11-27"), "27 Nov 2026")

    def test_format_pk_time_afternoon(self):
        self.assertEqual(format_pk_time(time(13, 45)), "1:45 PM")
        self.assertEqual(format_pk_time(time(9, 5)), "9:05 AM")

    def test_format_pk_time_from_utc_datetime(self):
        # 08:45 UTC → 13:45 Asia/Karachi (PKT UTC+5)
        dt = datetime(2026, 11, 27, 8, 45, tzinfo=ZoneInfo("UTC"))
        self.assertEqual(format_pk_time(dt), "1:45 PM")


class AppointmentBriefListTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="PK Format Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="pk_fmt_admin",
            email="pk_fmt_admin@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="pk_fmt_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
        )
        self.patient = make_patient("03062249967", "haris ahmed")
        scheduled = timezone.make_aware(
            datetime(2026, 11, 27, 13, 45),
            PAKISTAN_TZ,
        )
        self.appt = make_appointment(
            patient=self.patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=scheduled,
            token_number=1,
            status=Appointment.Status.CANCELLED,
        )
        self.ctx = build_context(clinic=self.clinic, user=self.admin)
        self.tools = {t.name: t for t in build_admin_tools(self.ctx)}

    def test_appointment_brief_pk_time(self):
        brief = appointment_brief(self.appt)
        self.assertEqual(brief["date"], "27 Nov 2026")
        self.assertEqual(brief["time"], "1:45 PM")
        self.assertEqual(brief["status"], Appointment.Status.CANCELLED)
        self.assertIn("Pyar", brief["doctor"])

    def test_list_appointments_items_use_pk_time(self):
        raw = self.tools["list_appointments"].invoke({"today": False, "limit": 10})
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["data"]["total"], 1)
        item = data["data"]["items"][0]
        self.assertEqual(item["time"], "1:45 PM")
        self.assertIn("PM", item["time"])
        self.assertEqual(item["date"], "27 Nov 2026")
        self.assertNotIn("results", data["data"])
