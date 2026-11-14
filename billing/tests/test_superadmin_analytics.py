"""Super Admin dashboard + clinic analytics API tests."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from accounts.models import ClinicAdminProfile
from appointments.models import Appointment
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
)

User = get_user_model()
PK_TZ = ZoneInfo("Asia/Karachi")

BILLING_KEYS = (
    "active_subscriptions",
    "pending_requests",
    "total_packages",
    "total_clinics",
    "cash_collected_month",
    "recent_payments",
    "pending_request_list",
)


def _make_clinic_admin(username: str, clinic) -> User:
    user = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass12345",
        role=User.Role.CLINIC_ADMIN,
    )
    ClinicAdminProfile.objects.create(user=user, clinic=clinic)
    return user


def _slot(days: int = 0, hour: int = 10) -> datetime:
    day = timezone.localdate() + timedelta(days=days)
    return timezone.make_aware(datetime.combine(day, time(hour, 0)), PK_TZ)


def _seed(doctor, clinic, patient, n: int):
    for i in range(n):
        make_appointment(
            patient=patient,
            doctor=doctor,
            clinic=clinic,
            scheduled_at=_slot(-(1 + (i % 5)), 9 + (i % 4)),
            token_number=i + 1,
            status=Appointment.Status.COMPLETED,
        )


class SuperadminAnalyticsTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic_a = make_clinic(name="SA Clinic A")
        self.clinic_b = make_clinic(name="SA Clinic B")
        self.doc_a = make_doctor(username="sa_doc_a", clinic=self.clinic_a, first_name="High")
        self.doc_b = make_doctor(username="sa_doc_b", clinic=self.clinic_a, first_name="Mid")
        self.doc_c = make_doctor(username="sa_doc_c", clinic=self.clinic_a, first_name="Low")
        self.doc_zero = make_doctor(
            username="sa_doc_zero", clinic=self.clinic_a, first_name="Idle"
        )
        self.doc_bx = make_doctor(username="sa_doc_bx", clinic=self.clinic_b, first_name="Noise")
        self.patient = make_patient("03004440001", "SA Patient")

        _seed(self.doc_a, self.clinic_a, self.patient, 50)
        _seed(self.doc_b, self.clinic_a, self.patient, 30)
        _seed(self.doc_c, self.clinic_a, self.patient, 20)
        _seed(self.doc_bx, self.clinic_b, self.patient, 15)

        self.superadmin = User.objects.create_user(
            username="sa_analytics",
            email="sa_analytics@example.com",
            password="pass12345",
            role=User.Role.SUPERADMIN,
        )
        self.clinic_admin = _make_clinic_admin("sa_clinic_admin", self.clinic_a)

    def test_dashboard_preserves_billing_keys(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get("/api/superadmin/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        for key in BILLING_KEYS:
            self.assertIn(key, res.data)

    def test_dashboard_adds_appointment_kpis(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get("/api/superadmin/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(res.data["total_appointments"], 115)
        self.assertIn("status_counts", res.data)
        self.assertIn("completed", res.data["status_counts"])
        self.assertIn("active_doctors", res.data)
        self.assertIsInstance(res.data["clinic_rankings"], list)
        self.assertGreaterEqual(len(res.data["clinic_rankings"]), 2)

    def test_dashboard_clinic_admin_403(self):
        self.client.force_authenticate(user=self.clinic_admin)
        res = self.client.get("/api/superadmin/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_analytics_clinics_list_rankings(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get("/api/superadmin/analytics/clinics/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(res.data["total_appointments"], 115)
        clinics = res.data["clinics"]
        self.assertGreaterEqual(len(clinics), 2)
        top = clinics[0]
        self.assertEqual(top["clinic_id"], self.clinic_a.id)
        self.assertEqual(top["appointment_count"], 100)
        self.assertIn("percentage", top)
        self.assertIn("doctors_count", top)

    def test_analytics_clinics_list_clinic_admin_403(self):
        self.client.force_authenticate(user=self.clinic_admin)
        res = self.client.get("/api/superadmin/analytics/clinics/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_analytics_clinic_detail_matches_high_level_shape(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get(f"/api/superadmin/analytics/clinics/{self.clinic_a.id}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["clinic_id"], self.clinic_a.id)
        self.assertEqual(res.data["total_appointments"], 100)
        self.assertIn("doctor_contributions", res.data)
        self.assertIn("top_doctor", res.data)
        self.assertEqual(res.data["top_doctor"]["doctor_uuid"], str(self.doc_a.uuid))
        self.assertIn("is_active", res.data)
        self.assertIn("city", res.data)

    def test_analytics_clinic_detail_404(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get("/api/superadmin/analytics/clinics/999999/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_analytics_clinic_detail_clinic_admin_403(self):
        self.client.force_authenticate(user=self.clinic_admin)
        res = self.client.get(f"/api/superadmin/analytics/clinics/{self.clinic_a.id}/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
