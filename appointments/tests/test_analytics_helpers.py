"""Unit tests for appointments.analytics helpers."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from appointments.analytics import (
    apply_date_filters,
    clinic_rankings,
    clinic_snapshot,
    doctor_contributions,
    status_counts,
    unique_patients,
)
from appointments.models import Appointment
from appointments.services import pakistan_today
from assistant.tests.factories import (
    make_appointment,
    make_clinic,
    make_doctor,
    make_patient,
)
PK_TZ = ZoneInfo("Asia/Karachi")


def _slot(days: int = 0, hour: int = 10) -> datetime:
    day = timezone.localdate() + timedelta(days=days)
    return timezone.make_aware(datetime.combine(day, time(hour, 0)), PK_TZ)


class AnalyticsHelpersTests(TestCase):
    def setUp(self):
        self.clinic_a = make_clinic(name="Analytics Clinic A")
        self.clinic_b = make_clinic(name="Analytics Clinic B")
        self.doc_a = make_doctor(username="an_doc_a", clinic=self.clinic_a, first_name="A")
        self.doc_b = make_doctor(username="an_doc_b", clinic=self.clinic_a, first_name="B")
        self.doc_c = make_doctor(username="an_doc_c", clinic=self.clinic_a, first_name="C")
        self.doc_zero = make_doctor(
            username="an_doc_zero", clinic=self.clinic_a, first_name="Zero"
        )
        self.doc_b_other = make_doctor(
            username="an_doc_bx", clinic=self.clinic_b, first_name="Other"
        )
        self.patient = make_patient("03001110001", "P1")
        self.patient2 = make_patient("03001110002", "P2")

    def _seed_counts(self, doctor, clinic, n: int, status=Appointment.Status.COMPLETED):
        for i in range(n):
            make_appointment(
                patient=self.patient if i % 2 == 0 else self.patient2,
                doctor=doctor,
                clinic=clinic,
                scheduled_at=_slot(-(i % 10), 9 + (i % 5)),
                token_number=i + 1,
                status=status,
            )

    def test_status_counts_empty_queryset_returns_zeros(self):
        qs = Appointment.objects.none()
        self.assertEqual(
            status_counts(qs),
            {"upcoming": 0, "completed": 0, "cancelled": 0, "rejected": 0},
        )

    def test_status_counts_groups_all_four_statuses(self):
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(1),
            token_number=1,
            status=Appointment.Status.UPCOMING,
        )
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-1),
            token_number=2,
            status=Appointment.Status.COMPLETED,
        )
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-2),
            token_number=3,
            status=Appointment.Status.CANCELLED,
        )
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-3),
            token_number=4,
            status=Appointment.Status.REJECTED,
        )
        counts = status_counts(Appointment.objects.filter(clinic=self.clinic_a))
        self.assertEqual(counts["upcoming"], 1)
        self.assertEqual(counts["completed"], 1)
        self.assertEqual(counts["cancelled"], 1)
        self.assertEqual(counts["rejected"], 1)

    def test_doctor_contributions_example_50_30_20(self):
        self._seed_counts(self.doc_a, self.clinic_a, 50)
        self._seed_counts(self.doc_b, self.clinic_a, 30)
        self._seed_counts(self.doc_c, self.clinic_a, 20)
        qs = Appointment.objects.filter(clinic=self.clinic_a)
        result = doctor_contributions(self.clinic_a, qs)
        rows = {r["doctor_id"]: r for r in result["doctor_contributions"]}
        self.assertEqual(rows[self.doc_a.id]["appointment_count"], 50)
        self.assertEqual(rows[self.doc_a.id]["percentage"], 50.0)
        self.assertEqual(rows[self.doc_b.id]["appointment_count"], 30)
        self.assertEqual(rows[self.doc_b.id]["percentage"], 30.0)
        self.assertEqual(rows[self.doc_c.id]["appointment_count"], 20)
        self.assertEqual(rows[self.doc_c.id]["percentage"], 20.0)
        total_pct = sum(
            r["percentage"]
            for r in result["doctor_contributions"]
            if r["appointment_count"] > 0
        )
        self.assertAlmostEqual(total_pct, 100.0, delta=0.1)
        self.assertEqual(result["top_doctor"]["appointment_count"], 50)
        self.assertEqual(result["lowest_doctor"]["appointment_count"], 20)
        zero_uuids = {z["doctor_uuid"] for z in result["doctors_with_zero_appointments"]}
        self.assertIn(str(self.doc_zero.uuid), zero_uuids)

    def test_doctor_contributions_excludes_other_clinic(self):
        self._seed_counts(self.doc_a, self.clinic_a, 5)
        self._seed_counts(self.doc_b_other, self.clinic_b, 40)
        qs = Appointment.objects.filter(clinic=self.clinic_a)
        result = doctor_contributions(self.clinic_a, qs)
        ids = {r["doctor_id"] for r in result["doctor_contributions"]}
        self.assertNotIn(self.doc_b_other.id, ids)
        self.assertEqual(sum(r["appointment_count"] for r in result["doctor_contributions"]), 5)

    def test_clinic_rankings_orders_desc(self):
        self._seed_counts(self.doc_a, self.clinic_a, 10)
        self._seed_counts(self.doc_b_other, self.clinic_b, 3)
        rankings = clinic_rankings({})
        self.assertGreaterEqual(len(rankings), 2)
        self.assertEqual(rankings[0]["clinic_id"], self.clinic_a.id)
        self.assertEqual(rankings[0]["appointment_count"], 10)
        self.assertEqual(rankings[1]["clinic_id"], self.clinic_b.id)

    def test_date_filter_token_date_from_to(self):
        today = pakistan_today()
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(0),
            token_number=1,
            status=Appointment.Status.COMPLETED,
        )
        old = make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-40),
            token_number=2,
            status=Appointment.Status.COMPLETED,
        )
        qs = Appointment.objects.filter(clinic=self.clinic_a)
        filtered = apply_date_filters(qs, date_from=today - timedelta(days=7), date_to=today)
        ids = set(filtered.values_list("id", flat=True))
        self.assertIn(
            Appointment.objects.filter(clinic=self.clinic_a, token_date=today).first().id,
            ids,
        )
        self.assertNotIn(old.id, ids)

    def test_today_filter(self):
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(0),
            token_number=1,
            status=Appointment.Status.UPCOMING,
        )
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(2),
            token_number=2,
            status=Appointment.Status.UPCOMING,
        )
        qs = apply_date_filters(Appointment.objects.filter(clinic=self.clinic_a), today=True)
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first().token_date, pakistan_today())

    def test_unique_patients_counts_distinct(self):
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-1),
            token_number=1,
            status=Appointment.Status.COMPLETED,
        )
        make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-2),
            token_number=2,
            status=Appointment.Status.COMPLETED,
        )
        make_appointment(
            patient=self.patient2,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-3),
            token_number=3,
            status=Appointment.Status.COMPLETED,
        )
        self.assertEqual(
            unique_patients(Appointment.objects.filter(clinic=self.clinic_a)),
            2,
        )

    def test_null_clinic_appointments_excluded_from_clinic_scoped(self):
        appt = make_appointment(
            patient=self.patient,
            doctor=self.doc_a,
            clinic=self.clinic_a,
            scheduled_at=_slot(-1),
            token_number=1,
            status=Appointment.Status.COMPLETED,
        )
        Appointment.objects.filter(pk=appt.id).update(clinic=None)
        snap = clinic_snapshot(self.clinic_a, {})
        self.assertEqual(snap["total_appointments"], 0)

    def test_clinic_snapshot_includes_expected_keys(self):
        self._seed_counts(self.doc_a, self.clinic_a, 2)
        snap = clinic_snapshot(self.clinic_a, {})
        for key in (
            "clinic_id",
            "clinic_name",
            "total_doctors",
            "total_appointments",
            "unique_patients",
            "today_upcoming",
            "status_counts",
            "doctor_contributions",
            "top_doctor",
            "lowest_doctor",
            "doctors_with_zero_appointments",
            "filters",
        ):
            self.assertIn(key, snap)
        self.assertEqual(snap["total_doctors"], 4)  # a,b,c,zero
