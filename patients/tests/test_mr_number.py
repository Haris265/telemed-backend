"""Patient MR number allocation tests."""

import re
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from patients.models import PatientProfile
from patients.services.mr_number import (
    allocate_mr_number,
    create_patient,
    ensure_mr_number,
    format_mr_number,
)

_MR_RE = re.compile(r"^MR-\d{6,}$")


class MrNumberFormatTests(TestCase):
    def test_format_zero_pads_to_six(self):
        self.assertEqual(format_mr_number(1), "MR-000001")
        self.assertEqual(format_mr_number(42), "MR-000042")

    def test_format_grows_beyond_six(self):
        self.assertEqual(format_mr_number(1_000_000), "MR-1000000")


class MrNumberCreateTests(TestCase):
    def test_create_patient_assigns_mr(self):
        p = create_patient(phone="03001110001", name="Ali Khan")
        self.assertRegex(p.mr_number, _MR_RE)
        self.assertEqual(p.mr_number, "MR-000001")

    def test_sequential_unique(self):
        a = create_patient(phone="03001110002", name="A")
        b = create_patient(phone="03001110003", name="B")
        self.assertEqual(a.mr_number, "MR-000001")
        self.assertEqual(b.mr_number, "MR-000002")
        self.assertNotEqual(a.mr_number, b.mr_number)

    def test_objects_create_safety_net(self):
        p = PatientProfile.objects.create(phone="03001110004", name="Safety")
        self.assertRegex(p.mr_number, _MR_RE)

    def test_ensure_mr_number_idempotent(self):
        p = create_patient(phone="03001110005", name="Idem")
        first = p.mr_number
        ensure_mr_number(p)
        p.refresh_from_db()
        self.assertEqual(p.mr_number, first)

    @override_settings(DEBUG=True)
    @patch("patients.views.send_vendor_message")
    def test_otp_verify_returns_mr_number(self, mock_send):
        mock_send.return_value = {"success": True, "jobId": "job_mr", "status": "queued"}
        client = APIClient()
        phone = "03009998887"
        req = client.post(
            "/api/patient/auth/request-otp/", {"phone": phone}, format="json"
        )
        self.assertEqual(req.status_code, 200)
        otp = req.data["otp"]
        res = client.post(
            "/api/patient/auth/verify-otp/",
            {"phone": phone, "otp": otp, "name": "OTP Patient"},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("mr_number", res.data["patient"])
        self.assertRegex(res.data["patient"]["mr_number"], _MR_RE)


class MrNumberConcurrencyTests(TransactionTestCase):
    def test_allocate_under_serial_calls_unique(self):
        # Simulate contended allocates in separate atomic blocks
        nums = []
        for i in range(5):
            with transaction.atomic():
                nums.append(allocate_mr_number())
                PatientProfile.objects.create(
                    phone=f"0300222{i:04d}",
                    name=f"C{i}",
                    mr_number=nums[-1],
                )
        self.assertEqual(len(nums), len(set(nums)))
        self.assertTrue(all(_MR_RE.match(n) for n in nums))
