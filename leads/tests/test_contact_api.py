"""Public contact-form API and superadmin lead queue."""

from __future__ import annotations

from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from leads.models import ContactLead

VALID_PAYLOAD = {
    "full_name": "Dr. Ayesha Malik",
    "email": "Ayesha@CityCare.com",
    "phone": "+1 (555) 000-0000",
    "clinic_name": "City Care Clinic",
    "doctor_count": "3-5",
    "message": "Interested in a demo",
}


class ContactLeadCreateTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        cache.clear()  # keep the public throttle from leaking across tests

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        CONTACT_NOTIFY_EMAILS=["sales@test.local"],
    )
    def test_valid_submission_creates_lead_and_sends_emails(self):
        res = self.client.post("/api/public/contact/", VALID_PAYLOAD, format="json")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        lead = ContactLead.objects.get()
        self.assertEqual(lead.email, "ayesha@citycare.com")
        self.assertEqual(lead.clinic_name, "City Care Clinic")
        self.assertEqual(lead.doctor_count, "3-5")
        self.assertEqual(lead.status, ContactLead.Status.NEW)
        self.assertEqual(lead.source, "landing_contact_form")
        self.assertEqual(str(lead.uuid), res.data["reference"])
        self.assertIsNotNone(lead.auto_reply_sent_at)
        self.assertIsNotNone(lead.notified_at)

        self.assertEqual(len(mail.outbox), 2)
        recipients = {addr for msg in mail.outbox for addr in msg.to}
        self.assertIn("ayesha@citycare.com", recipients)
        self.assertIn("sales@test.local", recipients)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        CONTACT_NOTIFY_EMAILS=[],
        EMAIL_HOST_USER="clinic-inbox@test.local",
    )
    def test_notification_falls_back_to_sending_mailbox(self):
        res = self.client.post("/api/public/contact/", VALID_PAYLOAD, format="json")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 2)
        recipients = {addr for msg in mail.outbox for addr in msg.to}
        self.assertIn("ayesha@citycare.com", recipients)
        self.assertIn("clinic-inbox@test.local", recipients)

    def test_invalid_email_is_rejected(self):
        payload = {**VALID_PAYLOAD, "email": "not-an-email"}
        res = self.client.post("/api/public/contact/", payload, format="json")

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ContactLead.objects.count(), 0)

    def test_missing_required_fields_are_rejected(self):
        res = self.client.post(
            "/api/public/contact/", {"clinic_name": "No Name Clinic"}, format="json"
        )

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("full_name", res.data)
        self.assertIn("email", res.data)
        self.assertIn("phone", res.data)

    def test_short_phone_is_rejected(self):
        payload = {**VALID_PAYLOAD, "phone": "123"}
        res = self.client.post("/api/public/contact/", payload, format="json")

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("phone", res.data)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_stale_authorization_header_does_not_block_public_post(self):
        res = self.client.post(
            "/api/public/contact/",
            VALID_PAYLOAD,
            format="json",
            HTTP_AUTHORIZATION="Bearer garbage",
        )

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ContactLead.objects.count(), 1)

    def test_honeypot_submission_is_silently_dropped(self):
        payload = {**VALID_PAYLOAD, "website": "https://spam.example"}
        res = self.client.post("/api/public/contact/", payload, format="json")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ContactLead.objects.count(), 0)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_email_failure_still_captures_lead(self):
        with patch(
            "leads.services.EmailMessage.send",
            side_effect=RuntimeError("smtp down"),
        ):
            res = self.client.post(
                "/api/public/contact/", VALID_PAYLOAD, format="json"
            )

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ContactLead.objects.count(), 1)
        lead = ContactLead.objects.get()
        self.assertIsNone(lead.auto_reply_sent_at)


class SuperadminLeadQueueTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.lead = ContactLead.objects.create(**VALID_PAYLOAD)

    def test_requires_authentication(self):
        res = self.client.get("/api/superadmin/leads/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_superadmin_is_forbidden(self):
        doctor = User.objects.create_user(
            username="doctor@test.local", password="pw", role="doctor"
        )
        self.client.force_authenticate(user=doctor)
        res = self.client.get("/api/superadmin/leads/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_superadmin_can_list_and_filter(self):
        superadmin = User.objects.create_user(
            username="super@test.local", password="pw", role="superadmin"
        )
        self.client.force_authenticate(user=superadmin)

        res = self.client.get("/api/superadmin/leads/?status=new&q=citycare")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["uuid"], str(self.lead.uuid))

        res = self.client.get("/api/superadmin/leads/?status=closed")
        self.assertEqual(res.data["count"], 0)

    def test_superadmin_can_update_status_and_notes(self):
        superadmin = User.objects.create_user(
            username="super@test.local", password="pw", role="superadmin"
        )
        self.client.force_authenticate(user=superadmin)

        res = self.client.patch(
            f"/api/superadmin/leads/{self.lead.pk}/",
            {"status": "contacted", "notes": "Called, demo booked."},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, ContactLead.Status.CONTACTED)
        self.assertEqual(self.lead.notes, "Called, demo booked.")
