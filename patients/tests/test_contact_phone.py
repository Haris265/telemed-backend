"""Public patient contact-phone endpoint."""

from __future__ import annotations

from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient


class PatientContactPhoneTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    @override_settings(
        PATIENT_CONTACT_PHONE="+923555343171",
        PATIENT_CONTACT_PHONE_DISPLAY="+92 355 5343171",
    )
    def test_contact_phone_public_get(self):
        res = self.client.get("/api/patient/contact-phone/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["phone"], "+923555343171")
        self.assertEqual(res.data["display"], "+92 355 5343171")
        self.assertEqual(res.data["digits"], "923555343171")
        self.assertEqual(res.data["whatsapp_link"], "https://wa.me/923555343171")
