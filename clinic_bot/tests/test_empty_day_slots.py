"""get_open_slots must clearly report days with no open slots."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from accounts.models import ClinicAdminProfile
from appointments.services import PAKISTAN_TZ, pakistan_today
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
    seed_week_availability,
)
from billing.tests import unlock_clinic
from catalog.models import DoctorAvailability
from clinic_bot.context import build_context
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class EmptyDayOpenSlotsTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Empty Day Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="empty_day_admin",
            email="empty_day@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        self.doctor = make_doctor(
            username="empty_day_doc",
            first_name="Pyar",
            last_name="Ali",
            clinic=self.clinic,
            session_time=15,
        )
        seed_week_availability(self.doctor, self.clinic)
        self.ctx = build_context(clinic=self.clinic, user=self.admin)
        self.session: dict = {}
        self.tools = {t.name: t for t in build_admin_tools(self.ctx, self.session)}

    def _next_weekday(self, weekday: int):
        day = pakistan_today() + timedelta(days=1)
        while day.weekday() != weekday:
            day += timedelta(days=1)
        return day

    def test_not_working_day_returns_clear_empty(self):
        # Doctor does not work Sundays
        DoctorAvailability.objects.filter(
            doctor=self.doctor, clinic=self.clinic, weekday=6, specific_date=None
        ).update(is_active=False)

        sunday = self._next_weekday(6)
        raw = self.tools["get_open_slots"].invoke(
            {"doctor_id": self.doctor.id, "date": sunday.isoformat()}
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        payload = data["data"]
        self.assertFalse(payload["has_open_slots"])
        self.assertEqual(payload["empty_reason"], "not_working")
        self.assertIn("no open slots", payload["message"].lower())
        self.assertEqual(payload["slot_buttons"], [])
        self.assertEqual(self.session.get("last_slot_buttons"), [])
        self.assertTrue(payload["next_open_days"])
        self.assertTrue(all(d["slot_count"] > 0 for d in payload["next_open_days"]))

    def test_fully_booked_day_returns_no_bookable(self):
        # One 15-minute window → one slot; book it so the day is empty.
        DoctorAvailability.objects.filter(
            doctor=self.doctor, clinic=self.clinic, specific_date=None
        ).delete()
        target = self._next_weekday(0)  # Monday
        DoctorAvailability.objects.create(
            doctor=self.doctor,
            clinic=self.clinic,
            weekday=target.weekday(),
            specific_date=None,
            start_time=time(9, 0),
            end_time=time(9, 15),
            is_active=True,
        )
        patient = make_patient("03069998877", "booked patient")
        scheduled = timezone.make_aware(
            datetime.combine(target, time(9, 0)), PAKISTAN_TZ
        )
        make_appointment(
            patient=patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=scheduled,
        )

        raw = self.tools["get_open_slots"].invoke(
            {"doctor_id": self.doctor.id, "date": target.isoformat()}
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        payload = data["data"]
        self.assertFalse(payload["has_open_slots"])
        self.assertEqual(payload["empty_reason"], "no_bookable")
        self.assertEqual(len(payload["days"]), 1)
        self.assertEqual(payload["days"][0]["slots"], [])
        self.assertEqual(payload["slot_buttons"], [])
        self.assertIn(target.isoformat(), payload["message"])
