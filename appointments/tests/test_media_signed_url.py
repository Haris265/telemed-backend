"""Signed URLs for protected visit media (preview without auth headers)."""

from __future__ import annotations

import tempfile
import time
from datetime import time as dtime, timedelta
from unittest.mock import patch

from django.core import signing
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from appointments.models import VisitAttachment
from appointments.services import book_token, pakistan_today
from assistant.tests import factories as f
from config.media_views import MEDIA_URL_SALT, protected_media_url
from patients.services.mr_number import create_patient


class ProtectedMediaSignedUrlTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._override = override_settings(MEDIA_ROOT=cls._tmpdir.name)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        cls._tmpdir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.client = APIClient()
        self.clinic = f.make_clinic(name="Media Signed Clinic")
        self.doctor = f.make_doctor(
            username="media_doc", clinic=self.clinic, session_time=30
        )
        self.patient = create_patient(phone="03001441003", name="Media Patient")
        appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=dtime(10, 0),
            clinic=self.clinic,
        )
        self.attachment = VisitAttachment.objects.create(
            appointment=appt,
            kind=VisitAttachment.Kind.IMAGE,
            file=ContentFile(b"fake-image-bytes", name="preview-test.jpg"),
            original_name="preview-test.jpg",
            mime_type="image/jpeg",
        )
        self.rel = self.attachment.file.name

    def _path_and_query(self, url: str) -> str:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        return f"{parsed.path}?{parsed.query}"

    def test_signed_url_loads_without_auth_and_rejects_tampering(self):
        url = protected_media_url(self.rel)
        self.assertIn("sig=", url)

        res = self.client.get(self._path_and_query(url))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(b"".join(res.streaming_content if res.streaming else [res.content]), b"fake-image-bytes")

        tampered = url[:-2] + ("AA" if not url.endswith("AA") else "BB")
        bad = self.client.get(self._path_and_query(tampered))
        self.assertIn(bad.status_code, (401, 403))

        no_sig = self.client.get(f"/api/media/protected/{self.rel}")
        self.assertEqual(no_sig.status_code, 401)

    def test_authenticated_doctor_can_load_without_sig(self):
        self.client.force_authenticate(user=self.doctor.user)
        res = self.client.get(f"/api/media/protected/{self.rel}")
        self.assertEqual(res.status_code, 200)

    @override_settings(PROTECTED_MEDIA_URL_MAX_AGE_SECONDS=60)
    def test_expired_signature_rejected(self):
        with patch.object(
            signing.TimestampSigner,
            "timestamp",
            return_value=time.time() - 3600,
        ):
            old_url = protected_media_url(self.rel)
        res = self.client.get(self._path_and_query(old_url))
        self.assertIn(res.status_code, (401, 403))
