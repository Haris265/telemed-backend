"""Doctor weekly schedule replace accepts closed days and persists is_active=false."""

from __future__ import annotations

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from assistant.tests import factories as f
from catalog.models import DoctorAvailability, DoctorClinic


class DoctorWeeklyScheduleClosedDayTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = f.make_clinic(name="Closed Schedule Clinic")
        self.doctor = f.make_doctor(
            username="closed_schedule_doc", clinic=self.clinic
        )
        self.link = DoctorClinic.objects.get(
            doctor=self.doctor, clinic=self.clinic
        )
        self.client.force_authenticate(user=self.doctor.user)

    def _replace(self, slots):
        return self.client.put(
            f"/api/doctor/clinics/{self.link.id}/availability/replace/",
            {"slots": slots},
            format="json",
        )

    def test_closed_days_without_times_are_persisted_as_inactive(self):
        res = self._replace(
            [
                {"weekday": 0, "start_time": "09:00", "end_time": "17:00"},
                {"weekday": 3, "is_active": False},
                {"weekday": 4, "closed": True},
                {"weekday": 5, "enabled": False},
            ]
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)

        rows = {
            row.weekday: row
            for row in DoctorAvailability.objects.filter(
                doctor=self.doctor,
                clinic=self.clinic,
                specific_date__isnull=True,
            )
        }
        self.assertTrue(rows[0].is_active)
        self.assertEqual(rows[0].start_time.strftime("%H:%M"), "09:00")
        for weekday in (3, 4, 5):
            self.assertFalse(rows[weekday].is_active)
            self.assertEqual(rows[weekday].start_time.strftime("%H:%M"), "00:00")
            self.assertEqual(rows[weekday].end_time.strftime("%H:%M"), "00:00")

        get_res = self.client.get(
            f"/api/doctor/clinics/{self.link.id}/availability/"
        )
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        by_weekday = {row["weekday"]: row for row in get_res.data}
        self.assertFalse(by_weekday[3]["is_active"])
        self.assertFalse(by_weekday[4]["is_active"])
        self.assertFalse(by_weekday[5]["is_active"])
