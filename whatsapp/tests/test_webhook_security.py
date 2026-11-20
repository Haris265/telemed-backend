"""WhatsApp webhook signature + redirect allowlist smoke tests."""

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from whatsapp.views import resolve_whatsapp_redirect_uri


class WhatsAppWebhookSignatureTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    @override_settings(DEBUG=False, META_WA_APP_SECRET="", META_APP_SECRET="")
    def test_post_without_secret_fails_closed_outside_debug(self):
        res = self.client.post(
            "/api/whatsapp/webhook/",
            data={"object": "whatsapp_business_account", "entry": []},
            format="json",
        )
        self.assertEqual(res.status_code, 403)

    @override_settings(DEBUG=True, META_WA_APP_SECRET="", META_APP_SECRET="")
    def test_post_without_secret_allowed_in_debug(self):
        res = self.client.post(
            "/api/whatsapp/webhook/",
            data={"object": "whatsapp_business_account", "entry": []},
            format="json",
        )
        self.assertEqual(res.status_code, 200)


class WhatsAppRedirectAllowlistTests(TestCase):
    @override_settings(
        DOCTOR_WEB_WHATSAPP_REDIRECT_URI="https://doctor.example/wa",
        WHATSAPP_REDIRECT_URI_ALLOWLIST="custom://ok",
    )
    def test_rejects_unlisted_redirect(self):
        resolved = resolve_whatsapp_redirect_uri("https://evil.example/steal")
        self.assertNotEqual(resolved, "https://evil.example/steal")
        self.assertEqual(resolved, "https://doctor.example/wa")

    @override_settings(
        DOCTOR_WEB_WHATSAPP_REDIRECT_URI="https://doctor.example/wa",
        WHATSAPP_REDIRECT_URI_ALLOWLIST="custom://ok",
    )
    def test_accepts_allowlisted_redirect(self):
        self.assertEqual(
            resolve_whatsapp_redirect_uri("custom://ok"),
            "custom://ok",
        )
        self.assertEqual(
            resolve_whatsapp_redirect_uri("opd-doctor://whatsapp-callback"),
            "opd-doctor://whatsapp-callback",
        )
