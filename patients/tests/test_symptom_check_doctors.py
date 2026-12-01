"""Symptom check returns doctors matching the free-text description."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from assistant.tests.factories import make_clinic, make_doctor, make_speciality
from patients.services.mr_number import create_patient

User = get_user_model()


class SymptomCheckDoctorsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="Symptom Clinic")
        self.derm = make_speciality("Dermatology")
        self.cardio = make_speciality("Cardiology")
        self.derm_doc = make_doctor(
            username="symptom_derm_doc",
            first_name="Skin",
            last_name="Doc",
            clinic=self.clinic,
            specialities=[self.derm],
        )
        self.cardio_doc = make_doctor(
            username="symptom_cardio_doc",
            first_name="Heart",
            last_name="Doc",
            clinic=self.clinic,
            specialities=[self.cardio],
        )
        self.user = User.objects.create_user(
            username="symptom_patient",
            email="symptom_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03061112233",
            name="Symptom Patient",
            user=self.user,
        )
        self.client.force_authenticate(user=self.user)

    def test_skin_rash_returns_dermatology_doctor(self):
        res = self.client.post(
            "/api/patient/symptoms/check/",
            {"symptoms": "I have a bad skin rash and itch"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        doctor_ids = {d["id"] for d in res.data["recommended_doctors"]}
        self.assertIn(self.derm_doc.id, doctor_ids)
        self.assertNotIn(self.cardio_doc.id, doctor_ids)
        spec_names = {s["name"] for s in res.data["recommended_specialities"]}
        self.assertTrue(any("Dermat" in n for n in spec_names))
