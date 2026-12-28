"""Patient login OTP: dynamic generation + vendor outbound send."""

from __future__ import annotations

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from assistant.vendor.outbound import VendorOutboundError
from patients.serializers import generate_otp


class GenerateOtpTests(TestCase):
    def test_six_digits(self):
        otp = generate_otp()
        self.assertEqual(len(otp), 6)
        self.assertTrue(otp.isdigit())

    def test_not_constant(self):
        values = {generate_otp() for _ in range(40)}
        self.assertGreater(len(values), 1)


@override_settings(
    DEBUG=True,
    OTP_VENDOR_CHANNEL="parent",
    OTP_TEST_PHONES="923355562123",
    OTP_TEST_CODE="123456",
    OTP_RESEND_COOLDOWN_SECONDS=60,
    VENDOR_GATEWAY_BASE_URL="https://vendor.test.example",
    VENDOR_PARENT_API_KEY="wab_test_parent",
    VENDOR_CLINIC_API_KEY="wab_test_clinic",
)
class RequestOtpViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.phone = "03001112233"
        cache.clear()

    @patch("patients.views.send_vendor_message")
    def test_success_queues_otp_and_caches(self, mock_send):
        mock_send.return_value = {
            "success": True,
            "jobId": "job_1",
            "status": "queued",
        }
        res = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": self.phone},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["detail"], "OTP sent.")
        self.assertEqual(res.data["resend_cooldown_seconds"], 60)
        self.assertIn("otp", res.data)
        otp = res.data["otp"]
        self.assertEqual(len(otp), 6)
        self.assertTrue(otp.isdigit())
        self.assertEqual(cache.get(f"otp:{self.phone}"), otp)

        mock_send.assert_called_once()
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["channel"], "parent")
        self.assertEqual(kwargs["number"], "03001112233")
        self.assertEqual(kwargs["type"], "otp")
        self.assertEqual(kwargs["ttl_seconds"], 300)
        self.assertTrue(str(kwargs["idempotency_key"]).startswith("otp-03001112233-"))
        self.assertIn(otp, kwargs["message"])
        self.assertIn("verification code", kwargs["message"].lower())
        self.assertIn("Do not share it with anyone.", kwargs["message"])

    @patch("patients.views.send_vendor_message")
    def test_test_phone_always_gets_fixed_otp(self, mock_send):
        mock_send.return_value = {"success": True, "jobId": "job_t", "status": "queued"}
        res = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": "03355562123"},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["otp"], "123456")
        self.assertEqual(cache.get("otp:03355562123"), "123456")
        self.assertEqual(mock_send.call_args.kwargs["channel"], "parent")
        self.assertIn("123456", mock_send.call_args.kwargs["message"])

    @patch("patients.views.send_vendor_message")
    def test_resend_within_cooldown_returns_429(self, mock_send):
        mock_send.return_value = {
            "success": True,
            "jobId": "job_1",
            "status": "queued",
        }
        first = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": self.phone},
            format="json",
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": self.phone},
            format="json",
        )
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.data["resend_cooldown_seconds"], 60)
        self.assertGreaterEqual(second.data["retry_after"], 1)
        self.assertIn("Retry-After", second.headers)
        mock_send.assert_called_once()

        cache.delete("otp_cooldown:923001112233")
        third = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": self.phone},
            format="json",
        )
        self.assertEqual(third.status_code, 200)

    @patch("patients.views.send_vendor_message")
    def test_vendor_failure_returns_502_and_no_cache(self, mock_send):
        mock_send.side_effect = VendorOutboundError(
            "vendor returned HTTP 401",
            status_code=401,
        )
        res = self.client.post(
            "/api/patient/auth/request-otp/",
            {"phone": self.phone},
            format="json",
        )
        self.assertEqual(res.status_code, 502)
        self.assertIn("Unable to send", res.data["detail"])
        self.assertIsNone(cache.get(f"otp:{self.phone}"))
