"""Per-clinic doctor vacation mode (toggle + date range)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from accounts.models import ClinicAdminProfile
from assistant.repo import ClinicCatalogRepo
from assistant.tests.factories import make_clinic, make_doctor, make_speciality
from billing.tests import unlock_clinic
from catalog.booking_eligibility import is_doctor_bookable_at_clinic
from catalog.models import DoctorClinic

User = get_user_model()


def _make_clinic_admin(username: str, clinic) -> User:
    user = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass12345",
        role=User.Role.CLINIC_ADMIN,
    )
    ClinicAdminProfile.objects.create(user=user, clinic=clinic)
    return user


class DoctorVacationTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="Vacation Clinic")
        unlock_clinic(self.clinic)
        self.spec = make_speciality("Derm")
        self.doctor = make_doctor(
            username="vac_doc",
            first_name="Vaca",
            last_name="Tion",
            clinic=self.clinic,
            specialities=[self.spec],
        )
        self.admin = _make_clinic_admin("vac_admin", self.clinic)
        self.link = DoctorClinic.objects.get(doctor=self.doctor, clinic=self.clinic)
        self.today = timezone.localdate()

    def test_repo_excludes_vacationed_doctor(self):
        repo = ClinicCatalogRepo(self.clinic)
        self.assertIn(self.doctor, list(repo.doctors_qs()))
        self.link.on_vacation = True
        self.link.save(update_fields=["on_vacation"])
        self.assertNotIn(self.doctor, list(repo.doctors_qs()))
        self.assertFalse(repo.doctor_in_clinic(self.doctor.id))
        self.assertFalse(is_doctor_bookable_at_clinic(self.doctor, self.clinic))

    def test_date_range_outside_still_listed_and_bookable(self):
        repo = ClinicCatalogRepo(self.clinic)
        self.link.on_vacation = True
        self.link.vacation_from = self.today + timedelta(days=10)
        self.link.vacation_until = self.today + timedelta(days=20)
        self.link.save(
            update_fields=["on_vacation", "vacation_from", "vacation_until"]
        )
        self.assertIn(self.doctor, list(repo.doctors_qs()))
        self.assertTrue(is_doctor_bookable_at_clinic(self.doctor, self.clinic))
        inside = self.today + timedelta(days=15)
        self.assertFalse(
            is_doctor_bookable_at_clinic(self.doctor, self.clinic, for_date=inside)
        )
        outside = self.today + timedelta(days=25)
        self.assertTrue(
            is_doctor_bookable_at_clinic(self.doctor, self.clinic, for_date=outside)
        )

    def test_date_range_inside_hides_from_repo(self):
        repo = ClinicCatalogRepo(self.clinic)
        self.link.on_vacation = True
        self.link.vacation_from = self.today - timedelta(days=1)
        self.link.vacation_until = self.today + timedelta(days=5)
        self.link.save(
            update_fields=["on_vacation", "vacation_from", "vacation_until"]
        )
        self.assertNotIn(self.doctor, list(repo.doctors_qs()))
        self.assertFalse(is_doctor_bookable_at_clinic(self.doctor, self.clinic))

    def test_patch_on_vacation_and_list_badge(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.patch(
            f"/api/clinic/doctors/{self.doctor.uuid}/",
            {
                "on_vacation": True,
                "vacation_from": "2030-03-01",
                "vacation_until": "2030-03-10",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["clinic_link"]["on_vacation"])
        self.assertEqual(res.data["clinic_link"]["vacation_from"], "2030-03-01")
        self.assertEqual(res.data["clinic_link"]["vacation_until"], "2030-03-10")
        self.link.refresh_from_db()
        self.assertTrue(self.link.on_vacation)
        self.assertEqual(self.link.vacation_from.isoformat(), "2030-03-01")
        self.assertEqual(self.link.vacation_until.isoformat(), "2030-03-10")

        list_res = self.client.get("/api/clinic/doctors/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        results = (
            list_res.data["results"]
            if isinstance(list_res.data, dict)
            else list_res.data
        )
        row = next(r for r in results if r["id"] == self.doctor.id)
        self.assertTrue(row["on_vacation"])
        self.assertEqual(row["vacation_from"], "2030-03-01")
        self.assertTrue(row["clinic_link"]["on_vacation"])

    def test_patch_off_clears_dates(self):
        self.link.on_vacation = True
        self.link.vacation_from = self.today
        self.link.vacation_until = self.today + timedelta(days=3)
        self.link.save(
            update_fields=["on_vacation", "vacation_from", "vacation_until"]
        )
        self.client.force_authenticate(user=self.admin)
        res = self.client.patch(
            f"/api/clinic/doctors/{self.doctor.uuid}/",
            {"on_vacation": False},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.link.refresh_from_db()
        self.assertFalse(self.link.on_vacation)
        self.assertIsNone(self.link.vacation_from)
        self.assertIsNone(self.link.vacation_until)

    def test_clinic_create_appointment_blocked_on_vacation(self):
        self.link.on_vacation = True
        self.link.save(update_fields=["on_vacation"])
        self.client.force_authenticate(user=self.admin)
        res = self.client.post(
            "/api/clinic/appointments/",
            {
                "patient_name": "Test Patient",
                "patient_phone": "3001234567",
                "doctor": self.doctor.id,
                "token_date": "2030-01-15",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_clinic_create_allowed_outside_vacation_range(self):
        self.link.on_vacation = True
        self.link.vacation_from = self.today + timedelta(days=1)
        self.link.vacation_until = self.today + timedelta(days=5)
        self.link.save(
            update_fields=["on_vacation", "vacation_from", "vacation_until"]
        )
        self.client.force_authenticate(user=self.admin)
        # Far future date outside the short vacation window
        res = self.client.post(
            "/api/clinic/appointments/",
            {
                "patient_name": "Test Patient",
                "patient_phone": "3001234567",
                "doctor": self.doctor.id,
                "token_date": "2030-06-15",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        # Inside range blocked
        inside = (self.link.vacation_from + timedelta(days=1)).isoformat()
        res2 = self.client.post(
            "/api/clinic/appointments/",
            {
                "patient_name": "Test Patient 2",
                "patient_phone": "3001234568",
                "doctor": self.doctor.id,
                "token_date": inside,
            },
            format="json",
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)
