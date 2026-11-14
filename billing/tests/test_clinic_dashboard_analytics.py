"""Clinic Admin dashboard analytics API tests."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from accounts.models import ClinicAdminProfile
from appointments.models import Appointment
from appointments.services import pakistan_today
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
)
from billing.tests import unlock_clinic

User = get_user_model()
PK_TZ = ZoneInfo("Asia/Karachi")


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


def _seed(doctor, clinic, patient, n: int, status=Appointment.Status.COMPLETED):
    # Stay in current month but never on "today" so today-only filters stay clean.
    for i in range(n):
        make_appointment(
            patient=patient,
            doctor=doctor,
            clinic=clinic,
            scheduled_at=_slot(-(1 + (i % 5)), 9 + (i % 4)),
            token_number=i + 1,
            status=status,
        )


class ClinicDashboardAnalyticsTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic_a = make_clinic(name="Dash Clinic A")
        self.clinic_b = make_clinic(name="Dash Clinic B")
        self.doc_a = make_doctor(username="dash_a", clinic=self.clinic_a, first_name="High")
        self.doc_b = make_doctor(username="dash_b", clinic=self.clinic_a, first_name="Mid")
        self.doc_c = make_doctor(username="dash_c", clinic=self.clinic_a, first_name="Low")
        self.doc_zero = make_doctor(
            username="dash_zero", clinic=self.clinic_a, first_name="Idle"
        )
        self.doc_bx = make_doctor(username="dash_bx", clinic=self.clinic_b, first_name="Noise")
        self.patient = make_patient("03002220001", "Dash Patient")
        self.patient2 = make_patient("03002220002", "Dash Patient 2")

        # 50 / 30 / 20 in current month window (default filter)
        _seed(self.doc_a, self.clinic_a, self.patient, 50)
        _seed(self.doc_b, self.clinic_a, self.patient, 30)
        _seed(self.doc_c, self.clinic_a, self.patient2, 20)
        _seed(self.doc_bx, self.clinic_b, self.patient, 15)

        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(0, 11),
            token_number=900,
            status=Appointment.Status.UPCOMING,
        )

        self.admin_a = _make_clinic_admin("dash_admin_a", self.clinic_a)
        self.admin_b = _make_clinic_admin("dash_admin_b", self.clinic_b)
        self.doctor_user = self.doc_a.user
        self.superadmin = User.objects.create_user(
            username="dash_super",
            email="dash_super@example.com",
            password="pass12345",
            role=User.Role.SUPERADMIN,
        )

    def test_unauthenticated_401(self):
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_doctor_role_403(self):
        self.client.force_authenticate(user=self.doctor_user)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_superadmin_403(self):
        self.client.force_authenticate(user=self.superadmin)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_clinic_a_admin_does_not_see_clinic_b_counts(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        # 50+30+20 completed + 1 upcoming = 101
        self.assertEqual(res.data["total_appointments"], 101)
        self.assertEqual(res.data["clinic_id"], self.clinic_a.id)

    def test_clinic_a_contributions_exclude_clinic_b_appointments(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        ids = {row["doctor_id"] for row in res.data["doctor_contributions"]}
        self.assertNotIn(self.doc_bx.id, ids)

    def test_total_doctors_counts_only_linked_active(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.data["total_doctors"], 4)

    def test_doctor_contribution_percentage_math(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        by_id = {r["doctor_id"]: r for r in res.data["doctor_contributions"]}
        # completed-only seed was 50/30/20 but +1 upcoming on doc_a
        self.assertEqual(by_id[self.doc_a.id]["appointment_count"], 51)
        self.assertEqual(by_id[self.doc_b.id]["appointment_count"], 30)
        self.assertEqual(by_id[self.doc_c.id]["appointment_count"], 20)
        total = res.data["total_appointments"]
        self.assertAlmostEqual(
            by_id[self.doc_a.id]["percentage"],
            round(100 * 51 / total, 1),
            delta=0.05,
        )

    def test_top_and_lowest_doctor_fields(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.data["top_doctor"]["doctor_uuid"], str(self.doc_a.uuid))
        self.assertEqual(res.data["lowest_doctor"]["doctor_uuid"], str(self.doc_c.uuid))
        zero = {z["doctor_uuid"] for z in res.data["doctors_with_zero_appointments"]}
        self.assertIn(str(self.doc_zero.uuid), zero)

    def test_today_upcoming_card(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertGreaterEqual(res.data["today_upcoming"], 1)

    def test_unique_patients(self):
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertGreaterEqual(res.data["unique_patients"], 2)

    def test_date_from_date_to_filter(self):
        self.client.force_authenticate(user=self.admin_a)
        day = pakistan_today()
        res = self.client.get(
            "/api/clinic/dashboard/",
            {"date_from": day.isoformat(), "date_to": day.isoformat()},
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["filters"]["date_from"], day.isoformat())
        # only today's upcoming seeded for today (completed were on past days)
        self.assertEqual(res.data["total_appointments"], 1)

    def test_locked_package_still_allows_dashboard_get(self):
        # No active subscription → access_locked for ops, dashboard still OK
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.get("/api/clinic/dashboard/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("doctor_contributions", res.data)


class ClinicDoctorDetailStatsAggregateTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="Agg Clinic")
        self.doc = make_doctor(username="agg_doc", clinic=self.clinic)
        self.patient = make_patient("03003330001", "Agg Patient")
        self.admin = _make_clinic_admin("agg_admin", self.clinic)
        unlock_clinic(self.clinic, code="AGG1")
        for i in range(60):
            make_appointment(
                patient=self.patient,
                doctor=self.doc,
                clinic=self.clinic,
                scheduled_at=_slot(-(i % 20), 9),
                token_number=i + 1,
                status=Appointment.Status.COMPLETED,
            )

    def test_detail_stats_not_capped_by_last_50(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.get(f"/api/clinic/doctors/{self.doc.uuid}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["stats"]["completed_count"], 60)
        self.assertEqual(res.data["stats"]["total_appointments"], 60)
        self.assertEqual(len(res.data["appointments"]), 50)
        self.assertIn("contribution_percentage", res.data["stats"])
        self.assertEqual(res.data["stats"]["contribution_percentage"], 100.0)
