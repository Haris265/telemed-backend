"""Patient app: clinic -> speciality -> doctors navigation APIs."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from assistant.tests import factories as f
from catalog.models import DoctorClinic, Speciality
from patients.services.mr_number import create_patient

User = get_user_model()


class ClinicSpecialityDoctorsApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="clinic_nav_patient",
            email="clinic_nav_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        create_patient(phone="03001771001", name="Nav Patient", user=self.user)
        self.client.force_authenticate(user=self.user)

        self.clinic_a = f.make_clinic(name="Nav Dental Clinic")
        self.clinic_b = f.make_clinic(name="Nav Skin Clinic")

        self.dentist = f.make_speciality("Dentist")
        self.derm = f.make_speciality("Dermatology")
        self.inactive_spec = Speciality.objects.create(
            name="Old Speciality", is_active=False
        )

        self.doc_dentist = f.make_doctor(
            username="nav_dentist",
            first_name="Hammad",
            last_name="Yousuf",
            clinic=self.clinic_a,
            specialities=[self.dentist],
            fee="2000.00",
            session_time=30,
        )
        self.doc_dentist_2 = f.make_doctor(
            username="nav_dentist_2",
            first_name="Bilal",
            last_name="Ahmed",
            clinic=self.clinic_a,
            specialities=[self.dentist],
            fee="3000.00",
            session_time=15,
        )
        self.doc_vacation = f.make_doctor(
            username="nav_vacation",
            first_name="Sara",
            last_name="Khan",
            clinic=self.clinic_a,
            specialities=[self.dentist],
            fee="1800.00",
            session_time=30,
        )
        link = DoctorClinic.objects.get(
            doctor=self.doc_vacation, clinic=self.clinic_a
        )
        link.on_vacation = True
        link.save(update_fields=["on_vacation"])

        self.doc_derm = f.make_doctor(
            username="nav_derm",
            first_name="Ayesha",
            last_name="Malik",
            clinic=self.clinic_a,
            specialities=[self.derm, self.inactive_spec],
            fee="1500.00",
            session_time=20,
        )
        self.doc_other_clinic = f.make_doctor(
            username="nav_dentist_other",
            first_name="Usman",
            last_name="Tariq",
            clinic=self.clinic_b,
            specialities=[self.dentist],
            fee="2500.00",
            session_time=30,
        )

    def test_clinic_specialities_lists_active_counts(self):
        res = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["clinic"]["id"], self.clinic_a.id)
        self.assertEqual(res.data["clinic"]["name"], "Nav Dental Clinic")
        by_name = {row["name"]: row for row in res.data["specialities"]}
        self.assertEqual(set(by_name), {"Dentist", "Dermatology"})
        # vacation doctor excluded; other-clinic doctor not counted
        self.assertEqual(by_name["Dentist"]["doctor_count"], 2)
        self.assertEqual(by_name["Dermatology"]["doctor_count"], 1)
        self.assertNotIn("Old Speciality", by_name)
        self.assertEqual(res.data["count"], 2)

    def test_clinic_speciality_doctors_filtered(self):
        res = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
            f"{self.dentist.id}/doctors/"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["count"], 2)
        names = {row["full_name"] for row in res.data["results"]}
        self.assertEqual(names, {"Hammad Yousuf", "Bilal Ahmed"})
        self.assertNotIn("Ayesha Malik", names)
        self.assertNotIn("Sara Khan", names)  # on vacation
        self.assertNotIn("Usman Tariq", names)  # other clinic
        first = next(
            row for row in res.data["results"] if row["full_name"] == "Hammad Yousuf"
        )
        self.assertEqual(first["consultation_fee"], "2000.00")
        self.assertTrue(first["clinics"])

    def test_clinic_speciality_doctors_support_query_filters(self):
        base = (
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
            f"{self.dentist.id}/doctors/"
        )
        by_name = self.client.get(base, {"q": "Bilal"})
        self.assertEqual(
            [row["full_name"] for row in by_name.data["results"]],
            ["Bilal Ahmed"],
        )
        cheap = self.client.get(base, {"fee_max": "2200"})
        self.assertEqual(
            [row["full_name"] for row in cheap.data["results"]],
            ["Hammad Yousuf"],
        )
        sorted_fee = self.client.get(base, {"sort": "fee_desc"})
        fees = [row["consultation_fee"] for row in sorted_fee.data["results"]]
        self.assertEqual(fees, ["3000.00", "2000.00"])

    def test_clinic_speciality_doctors_speciality_filter_is_path_scoped(self):
        res = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
            f"{self.derm.id}/doctors/"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [row["full_name"] for row in res.data["results"]],
            ["Ayesha Malik"],
        )

    def test_404_cases(self):
        res = self.client.get("/api/patient/clinics/999999/specialities/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

        res2 = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/999999/doctors/"
        )
        self.assertEqual(res2.status_code, status.HTTP_404_NOT_FOUND)

        res3 = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
            f"{self.inactive_spec.id}/doctors/"
        )
        self.assertEqual(res3.status_code, status.HTTP_404_NOT_FOUND)

        inactive_clinic = f.make_clinic(
            name="Inactive Nav Clinic", is_active=False
        )
        res4 = self.client.get(
            f"/api/patient/clinics/{inactive_clinic.id}/specialities/"
        )
        self.assertEqual(res4.status_code, status.HTTP_404_NOT_FOUND)

    def test_requires_patient_auth(self):
        self.client.force_authenticate(user=None)
        res = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
        )
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        doctor = User.objects.create_user(
            username="nav_doctor_role", password="pw", role="doctor"
        )
        self.client.force_authenticate(user=doctor)
        res2 = self.client.get(
            f"/api/patient/clinics/{self.clinic_a.id}/specialities/"
        )
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)
