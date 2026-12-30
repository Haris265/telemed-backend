"""Patient app filter APIs: doctors, specialities, clinics."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from appointments.services import pakistan_today
from assistant.tests import factories as f
from catalog.models import DoctorAvailability
from patients.services.mr_number import create_patient

User = get_user_model()


class PatientFilterApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="filter_patient",
            email="filter_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03001661001", name="Filter Patient", user=self.user
        )
        self.client.force_authenticate(user=self.user)

        self.clinic_city = f.make_clinic(
            name="Filter City Care Clinic",
            city="Karachi",
            area="Gulshan",
            latitude=Decimal("24.860700"),
            longitude=Decimal("67.001100"),
        )
        self.clinic_dental = f.make_clinic(
            name="Filter Tawakkal Dental Clinic",
            city="Lahore",
            area="DHA",
            latitude=Decimal("31.520400"),
            longitude=Decimal("74.358700"),
        )
        self.clinic_skin = f.make_clinic(
            name="Filter Clifton Skin Center",
            city="Karachi",
            area="Clifton",
            latitude=Decimal("24.813800"),
            longitude=Decimal("67.029900"),
        )

        self.dentist = f.make_speciality("Dentist")
        self.derm = f.make_speciality("Dermatology")

        self.doc_dentist = f.make_doctor(
            username="filter_dentist",
            first_name="Hammad",
            last_name="Yousuf",
            clinic=self.clinic_city,
            specialities=[self.dentist],
            fee="2000.00",
            session_time=30,
        )
        self.doc_derm = f.make_doctor(
            username="filter_derm",
            first_name="Ayesha",
            last_name="Malik",
            clinic=self.clinic_skin,
            specialities=[self.derm],
            fee="1500.00",
            session_time=20,
        )
        self.doc_dentist_lhr = f.make_doctor(
            username="filter_dentist_lhr",
            first_name="Bilal",
            last_name="Ahmed",
            clinic=self.clinic_dental,
            specialities=[self.dentist],
            fee="3000.00",
            session_time=15,
        )
        for doctor, clinic in (
            (self.doc_dentist, self.clinic_city),
            (self.doc_derm, self.clinic_skin),
            (self.doc_dentist_lhr, self.clinic_dental),
        ):
            f.seed_week_availability(doctor, clinic)

    def _doctor_uuids(self, params=None):
        res = self.client.get("/api/patient/doctors/", params or {})
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        return {row["uuid"] for row in res.data["results"]}

    def test_doctor_filters_by_speciality_and_clinic(self):
        dent = self._doctor_uuids({"speciality": self.dentist.id})
        self.assertEqual(
            dent, {str(self.doc_dentist.uuid), str(self.doc_dentist_lhr.uuid)}
        )

        both = self._doctor_uuids(
            {"speciality": f"{self.dentist.id},{self.derm.id}"}
        )
        self.assertEqual(len(both), 3)

        clinic_only = self._doctor_uuids({"clinic": self.clinic_city.id})
        self.assertEqual(clinic_only, {str(self.doc_dentist.uuid)})

        none = self._doctor_uuids(
            {"clinic": self.clinic_city.id, "speciality": self.derm.id}
        )
        self.assertEqual(none, set())

    def test_doctor_response_contains_fee_and_clinics(self):
        res = self.client.get(
            "/api/patient/doctors/", {"clinic": self.clinic_city.id}
        )
        row = res.data["results"][0]
        self.assertEqual(row["consultation_fee"], "2000.00")
        self.assertEqual(len(row["clinics"]), 1)
        self.assertEqual(row["clinics"][0]["name"], "Filter City Care Clinic")
        self.assertEqual(row["clinics"][0]["city"], "Karachi")
        self.assertEqual(row["clinics"][0]["area"], "Gulshan")

    def test_doctor_search_city_area_filters(self):
        self.assertEqual(
            self._doctor_uuids({"q": "Hammad"}),
            {str(self.doc_dentist.uuid)},
        )
        self.assertEqual(
            self._doctor_uuids({"q": "ayesha malik"}),
            {str(self.doc_derm.uuid)},
        )
        karachi = self._doctor_uuids({"city": "Karachi"})
        self.assertEqual(
            karachi, {str(self.doc_dentist.uuid), str(self.doc_derm.uuid)}
        )
        self.assertEqual(
            self._doctor_uuids({"area": "Clifton"}),
            {str(self.doc_derm.uuid)},
        )

    def test_doctor_fee_range_and_sort(self):
        cheap = self._doctor_uuids({"fee_min": "1600"})
        self.assertEqual(
            cheap, {str(self.doc_dentist.uuid), str(self.doc_dentist_lhr.uuid)}
        )
        below = self._doctor_uuids({"fee_max": "1600"})
        self.assertEqual(below, {str(self.doc_derm.uuid)})

        res_low = self.client.get("/api/patient/doctors/", {"sort": "fee_asc"})
        fees_low = [row["consultation_fee"] for row in res_low.data["results"]]
        self.assertEqual(fees_low, sorted(fees_low))
        res_high = self.client.get("/api/patient/doctors/", {"sort": "fee_desc"})
        fees_high = [row["consultation_fee"] for row in res_high.data["results"]]
        self.assertEqual(fees_high, sorted(fees_high, reverse=True))

    def test_doctor_date_availability_excludes_closed_override(self):
        day = pakistan_today() + timedelta(days=3)
        # Mark derm doctor closed on that date with an inactive override marker.
        DoctorAvailability.objects.create(
            doctor=self.doc_derm,
            clinic=self.clinic_skin,
            weekday=day.weekday(),
            specific_date=day,
            start_time=time(0, 0),
            end_time=time(0, 0),
            is_active=False,
        )
        uuids = self._doctor_uuids({"date": day.isoformat()})
        self.assertIn(str(self.doc_dentist.uuid), uuids)
        self.assertIn(str(self.doc_dentist_lhr.uuid), uuids)
        self.assertNotIn(str(self.doc_derm.uuid), uuids)

    def test_invalid_doctor_filter_params_return_400(self):
        for params in (
            {"speciality": "abc"},
            {"clinic": "xyz"},
            {"fee_min": "not-a-number"},
            {"date": "2026-99-99"},
            {"doctor": "not-a-uuid"},
            {"sort": "nonsense"},
        ):
            res = self.client.get("/api/patient/doctors/", params)
            self.assertEqual(
                res.status_code, status.HTTP_400_BAD_REQUEST, f"{params} -> {res.data}"
            )

    def test_specialities_include_doctor_count(self):
        res = self.client.get("/api/patient/specialities/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        by_name = {row["name"]: row for row in res.data}
        self.assertEqual(by_name["Dentist"]["doctor_count"], 2)
        self.assertEqual(by_name["Dermatology"]["doctor_count"], 1)

    def test_filter_options_endpoint(self):
        res = self.client.get("/api/patient/doctors/filters/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        data = res.data
        spec_counts = {row["name"]: row["doctor_count"] for row in data["specialities"]}
        self.assertEqual(spec_counts["Dentist"], 2)
        clinics_by_name = {row["name"]: row for row in data["clinics"]}
        for name in (
            "Filter City Care Clinic",
            "Filter Tawakkal Dental Clinic",
            "Filter Clifton Skin Center",
        ):
            self.assertIn(name, clinics_by_name)
        self.assertEqual(clinics_by_name["Filter City Care Clinic"]["doctor_count"], 1)
        self.assertEqual(
            clinics_by_name["Filter Tawakkal Dental Clinic"]["doctor_count"], 1
        )
        self.assertEqual(data["cities"], ["Karachi", "Lahore"])
        self.assertIn({"city": "Karachi", "area": "Gulshan"}, data["areas"])
        self.assertIn({"city": "Karachi", "area": "Clifton"}, data["areas"])
        self.assertEqual(data["fee_range"]["min"], "1500.00")
        self.assertEqual(data["fee_range"]["max"], "3000.00")
        self.assertEqual(len(data["sort_options"]), 4)

    def test_clinics_list_filters(self):
        res = self.client.get("/api/patient/clinics/", {"q": "Filter"})
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["count"], 3)

        by_spec = self.client.get(
            "/api/patient/clinics/",
            {"q": "Filter", "speciality": self.dentist.id},
        )
        self.assertEqual(by_spec.data["count"], 2)
        names = {row["name"] for row in by_spec.data["results"]}
        self.assertEqual(
            names,
            {"Filter City Care Clinic", "Filter Tawakkal Dental Clinic"},
        )
        row = next(
            row for row in by_spec.data["results"]
            if row["name"] == "Filter City Care Clinic"
        )
        self.assertEqual(row["doctor_count"], 1)
        self.assertEqual(row["area"], "Gulshan")
        self.assertEqual(row["specialities"], [{"id": self.dentist.id, "name": "Dentist"}])

        by_city = self.client.get(
            "/api/patient/clinics/", {"q": "Filter", "city": "Karachi"}
        )
        self.assertEqual(by_city.data["count"], 2)

        by_area = self.client.get(
            "/api/patient/clinics/", {"q": "Filter", "area": "Clifton"}
        )
        self.assertEqual(
            {row["name"] for row in by_area.data["results"]},
            {"Filter Clifton Skin Center"},
        )

        by_doctor_uuid = self.client.get(
            "/api/patient/clinics/", {"doctor": self.doc_dentist.uuid}
        )
        self.assertEqual(
            {row["name"] for row in by_doctor_uuid.data["results"]},
            {"Filter City Care Clinic"},
        )

        by_doctor_name = self.client.get(
            "/api/patient/clinics/", {"doctor": "Hammad"}
        )
        self.assertEqual(
            {row["name"] for row in by_doctor_name.data["results"]},
            {"Filter City Care Clinic"},
        )

        by_q = self.client.get("/api/patient/clinics/", {"q": "Tawakkal"})
        self.assertEqual(
            {row["name"] for row in by_q.data["results"]},
            {"Filter Tawakkal Dental Clinic"},
        )

    def test_nearby_clinics_support_filters(self):
        base_params = {"lat": "24.8607", "lng": "67.0011", "radius_km": "25"}
        res = self.client.get("/api/patient/clinics/nearby/", base_params)
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        names = [row["name"] for row in res.data["results"]]
        self.assertIn("Filter City Care Clinic", names)
        self.assertIn("Filter Clifton Skin Center", names)
        self.assertNotIn("Filter Tawakkal Dental Clinic", names)

        by_spec = self.client.get(
            "/api/patient/clinics/nearby/",
            {**base_params, "speciality": self.derm.id},
        )
        self.assertEqual(
            [row["name"] for row in by_spec.data["results"]],
            ["Filter Clifton Skin Center"],
        )

        by_doctor = self.client.get(
            "/api/patient/clinics/nearby/",
            {**base_params, "doctor": self.doc_dentist.uuid},
        )
        self.assertEqual(
            [row["name"] for row in by_doctor.data["results"]],
            ["Filter City Care Clinic"],
        )

    def test_clinic_detail_area_and_speciality_filter(self):
        res = self.client.get(f"/api/patient/clinics/{self.clinic_city.id}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["area"], "Gulshan")
        self.assertEqual(len(res.data["doctors"]), 1)

        filtered = self.client.get(
            f"/api/patient/clinics/{self.clinic_city.id}/",
            {"speciality": self.derm.id},
        )
        self.assertEqual(filtered.status_code, status.HTTP_200_OK)
        self.assertEqual(filtered.data["doctors"], [])
