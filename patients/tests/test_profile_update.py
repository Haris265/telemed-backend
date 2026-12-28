"""Patient edit-profile backend (PATCH /api/patient/me/)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from patients.services.mr_number import create_patient

User = get_user_model()


class PatientProfileUpdateTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="profile_update_patient",
            email="profile_update_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03001551001", name="Old Name", user=self.user
        )
        self.client.force_authenticate(user=self.user)

    def test_patch_name_updates_and_trims(self):
        res = self.client.patch(
            "/api/patient/me/",
            {"name": "  Ayesha Malik  "},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["name"], "Ayesha Malik")
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.name, "Ayesha Malik")

    def test_invalid_name_rejected(self):
        for bad in ("12345", "a", "   "):
            res = self.client.patch(
                "/api/patient/me/", {"name": bad}, format="json"
            )
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"expected 400 for {bad!r}: {res.data}",
            )
            self.assertIn("name", res.data)

    def test_verified_fields_are_read_only(self):
        original_phone = self.patient.phone
        original_mr = self.patient.mr_number
        original_verified = self.patient.is_verified
        res = self.client.patch(
            "/api/patient/me/",
            {
                "name": "New Name",
                "phone": "03009999999",
                "mr_number": "MR-999999",
                "is_verified": False,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.name, "New Name")
        self.assertEqual(self.patient.phone, original_phone)
        self.assertEqual(self.patient.mr_number, original_mr)
        self.assertEqual(self.patient.is_verified, original_verified)

    def test_requires_patient_auth(self):
        self.client.force_authenticate(user=None)
        res = self.client.patch(
            "/api/patient/me/", {"name": "New Name"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        doctor = User.objects.create_user(
            username="profile_update_doctor", password="pw", role="doctor"
        )
        self.client.force_authenticate(user=doctor)
        res2 = self.client.patch(
            "/api/patient/me/", {"name": "New Name"}, format="json"
        )
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)
