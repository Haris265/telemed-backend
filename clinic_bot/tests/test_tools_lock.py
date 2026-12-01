"""Package lock enforcement on clinic portal bot tools."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import ClinicAdminProfile
from assistant.tests.factories import make_clinic, make_doctor
from billing.tests import unlock_clinic
from clinic_bot.context import build_context
from clinic_bot.tools import build_admin_tools

User = get_user_model()


class ClinicBotToolsLockTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Lock Clinic")
        self.admin = User.objects.create_user(
            username="lock_admin",
            email="lock_admin@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        make_doctor(
            username="lock_doc",
            first_name="Lock",
            last_name="Doc",
            clinic=self.clinic,
        )

    def _tool(self, ctx, name: str):
        tools = {t.name: t for t in build_admin_tools(ctx)}
        return tools[name]

    def test_locked_clinic_blocks_create_appointment(self):
        ctx = build_context(clinic=self.clinic, user=self.admin)
        self.assertTrue(ctx.access_locked)
        tool = self._tool(ctx, "create_appointment")
        raw = tool.invoke(
            {
                "patient_name": "Ali",
                "patient_phone": "03001234567",
                "doctor_id": 1,
                "token_date": "2026-01-15",
                "slot_time": "09:15:00",
            }
        )
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["code"], "package_locked")

    def test_locked_clinic_allows_dashboard(self):
        ctx = build_context(clinic=self.clinic, user=self.admin)
        tool = self._tool(ctx, "get_dashboard_analytics")
        raw = tool.invoke({})
        data = json.loads(raw)
        self.assertTrue(data["ok"])

    def test_unlocked_clinic_lists_doctors(self):
        unlock_clinic(self.clinic)
        ctx = build_context(clinic=self.clinic, user=self.admin)
        self.assertFalse(ctx.access_locked)
        tool = self._tool(ctx, "list_doctors")
        raw = tool.invoke({"limit": 10})
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["data"]["total"], 1)
        self.assertGreaterEqual(data["data"]["returned"], 1)
