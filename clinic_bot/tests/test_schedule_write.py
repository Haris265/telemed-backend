"""Clinic bot can update doctor weekly hours and date overrides."""

from __future__ import annotations

import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import ClinicAdminProfile
from appointments.services import pakistan_today
from assistant.tests.factories import make_clinic, make_doctor, seed_week_availability
from billing.tests import unlock_clinic
from catalog.models import DoctorAvailability
from clinic_bot.booking_slots import open_slots_for_doctor
from clinic_bot.context import build_context
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class ScheduleWriteToolsTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Schedule Write Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="sched_write_admin",
            email="sched_write@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="sched_write_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.ctx = build_context(clinic=self.clinic, user=self.admin)
        self.tools = {t.name: t for t in build_admin_tools(self.ctx, {})}

    def test_replace_weekly_schedule_mon_fri_only(self):
        slots = [
            {"weekday": d, "start_time": "12:00", "end_time": "14:00"}
            for d in range(5)
        ]
        raw = self.tools["replace_doctor_weekly_schedule"].invoke(
            {"doctor_id": self.doctor.id, "slots": slots}
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        weekly = data["data"]["weekly"]
        weekdays = sorted({row["weekday"] for row in weekly})
        self.assertEqual(weekdays, [0, 1, 2, 3, 4])
        for row in weekly:
            self.assertEqual(row["start_raw"], "12:00:00")
            self.assertEqual(row["end_raw"], "14:00:00")
        self.assertFalse(
            DoctorAvailability.objects.filter(
                doctor=self.doctor,
                clinic=self.clinic,
                specific_date__isnull=True,
                weekday=6,
            ).exists()
        )

    def test_set_date_closed(self):
        day = pakistan_today() + timedelta(days=1)
        while day.weekday() > 4:
            day += timedelta(days=1)
        raw = self.tools["set_doctor_date_hours"].invoke(
            {
                "doctor_id": self.doctor.id,
                "date": day.isoformat(),
                "closed": True,
            }
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        self.assertTrue(data["data"]["closed"])
        open_days = open_slots_for_doctor(
            self.doctor, self.clinic, on_date=day.isoformat(), days=1
        )
        self.assertEqual(open_days, [])

    def test_locked_clinic_blocks_replace(self):
        locked_clinic = make_clinic(name="Locked Sched Clinic")
        admin = User.objects.create_user(
            username="sched_locked_admin",
            email="sched_locked@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=admin, clinic=locked_clinic)
        doctor = make_doctor(
            username="sched_locked_doc",
            first_name="Lock",
            last_name="Doc",
            clinic=locked_clinic,
        )
        ctx = build_context(clinic=locked_clinic, user=admin)
        self.assertTrue(ctx.access_locked)
        tools = {t.name: t for t in build_admin_tools(ctx, {})}
        raw = tools["replace_doctor_weekly_schedule"].invoke(
            {
                "doctor_id": doctor.id,
                "slots": [{"weekday": 0, "start_time": "09:00", "end_time": "17:00"}],
            }
        )
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["code"], "package_locked")

    def test_doctor_not_in_clinic(self):
        other = make_clinic(name="Other Sched Clinic")
        unlock_clinic(other)
        stranger = make_doctor(
            username="sched_stranger",
            first_name="Other",
            last_name="Doc",
            clinic=other,
        )
        raw = self.tools["replace_doctor_weekly_schedule"].invoke(
            {
                "doctor_id": stranger.id,
                "slots": [{"weekday": 0, "start_time": "09:00", "end_time": "17:00"}],
            }
        )
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["code"], "not_found")
