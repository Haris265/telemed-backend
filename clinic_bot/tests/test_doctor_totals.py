"""Exact doctor totals (total vs page returned)."""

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


class ClinicBotDoctorTotalsTests(TestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Totals Clinic")
        unlock_clinic(self.clinic)
        self.admin = User.objects.create_user(
            username="totals_admin",
            email="totals_admin@example.com",
            password="pass12345",
            role=User.Role.CLINIC_ADMIN,
        )
        ClinicAdminProfile.objects.create(user=self.admin, clinic=self.clinic)
        make_doctor(
            username="totals_doc_a",
            first_name="Ada",
            last_name="One",
            clinic=self.clinic,
        )
        make_doctor(
            username="totals_doc_b",
            first_name="Bob",
            last_name="Two",
            clinic=self.clinic,
        )
        self.ctx = build_context(clinic=self.clinic, user=self.admin)
        self.tools = {t.name: t for t in build_admin_tools(self.ctx)}

    def test_list_doctors_total_exceeds_limit(self):
        raw = self.tools["list_doctors"].invoke({"limit": 1})
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["data"]["total"], 2)
        self.assertEqual(data["data"]["returned"], 1)
        self.assertEqual(len(data["data"]["results"]), 1)

    def test_count_doctors_exact_total(self):
        raw = self.tools["count_doctors"].invoke({})
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["data"]["total"], 2)
        self.assertEqual(data["data"]["active"], 2)
        self.assertEqual(data["data"]["on_vacation"], 0)
