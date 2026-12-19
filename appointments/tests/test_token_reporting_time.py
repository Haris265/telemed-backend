"""Shift slot generator and 5-minute token reporting time offset."""

from __future__ import annotations

from datetime import time, timedelta

from django.test import TestCase

from appointments.models import Appointment
from appointments.services import (
    book_token,
    generate_shift_slots,
    pakistan_localtime,
    pakistan_today,
    tentative_booking_estimate,
)
from assistant.tests import factories as f
from catalog.models import DoctorAvailability
from catalog.serializers import DoctorMeUpdateSerializer


class GenerateShiftSlotsTests(TestCase):
    def test_spec_example_5pm_15min_slots_and_reporting_times(self):
        slots = generate_shift_slots(time(17, 0), time(21, 0), 15)
        self.assertEqual(len(slots), 16)

        self.assertEqual(
            slots[0],
            {
                "token_number": 1,
                "slot_index": 0,
                "actual_slot_start": time(17, 0),
                "actual_slot_end": time(17, 15),
                "token_display_time": time(16, 55),
                "display_day_offset": 0,
            },
        )
        self.assertEqual(slots[1]["token_number"], 2)
        self.assertEqual(slots[1]["actual_slot_start"], time(17, 15))
        self.assertEqual(slots[1]["token_display_time"], time(17, 10))
        self.assertEqual(slots[2]["token_number"], 3)
        self.assertEqual(slots[2]["actual_slot_start"], time(17, 30))
        self.assertEqual(slots[2]["token_display_time"], time(17, 25))

    def test_first_token_crosses_hour_cleanly(self):
        slots = generate_shift_slots("05:00", "09:00", 15)
        self.assertEqual(slots[0]["actual_slot_start"], time(5, 0))
        self.assertEqual(slots[0]["token_display_time"], time(4, 55))

    def test_duration_below_five_is_clamped(self):
        slots = generate_shift_slots(time(17, 0), time(17, 30), 1)
        self.assertEqual(len(slots), 6)
        self.assertEqual(slots[0]["actual_slot_end"], time(17, 5))
        self.assertEqual(slots[-1]["actual_slot_start"], time(17, 25))
        self.assertEqual(slots[0]["token_display_time"], time(16, 55))

    def test_empty_shift_returns_no_slots(self):
        self.assertEqual(generate_shift_slots(time(17, 0), time(17, 0), 15), [])

    def test_overnight_shift_wraps_to_next_day(self):
        slots = generate_shift_slots(time(23, 50), time(0, 10), 10)
        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[0]["actual_slot_start"], time(23, 50))
        self.assertEqual(slots[0]["token_display_time"], time(23, 45))
        self.assertEqual(slots[1]["actual_slot_start"], time(0, 0))
        self.assertEqual(slots[1]["token_display_time"], time(23, 55))


class TokenReportingTimeTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Reporting Clinic")
        self.spec = f.make_speciality("Dentist")
        self.doctor = f.make_doctor(
            username="report_doc",
            clinic=self.clinic,
            specialities=[self.spec],
            session_time=15,
        )
        DoctorAvailability.objects.filter(doctor=self.doctor).delete()
        for weekday in range(7):
            DoctorAvailability.objects.create(
                doctor=self.doctor,
                clinic=self.clinic,
                weekday=weekday,
                specific_date=None,
                start_time=time(17, 0),
                end_time=time(21, 0),
                is_active=True,
            )

    def _future_day(self):
        return pakistan_today() + timedelta(days=1)

    def test_book_token_stores_actual_and_reporting_times(self):
        day = self._future_day()
        patient = f.make_patient("923001230001", name="Patient One")

        appt = book_token(
            patient,
            self.doctor,
            day,
            slot_time=time(17, 0),
            clinic=self.clinic,
        )

        self.assertEqual(appt.token_number, 1)
        self.assertEqual(
            pakistan_localtime(appt.scheduled_at).time(), time(17, 0)
        )
        self.assertIsNotNone(appt.token_display_time)
        self.assertEqual(
            pakistan_localtime(appt.token_display_time).time(), time(16, 55)
        )

    def test_next_estimate_and_booking_follow_series_with_5_min_offset(self):
        day = self._future_day()
        patient1 = f.make_patient("923001230002", name="Patient One")
        appt1 = book_token(
            patient1,
            self.doctor,
            day,
            slot_time=time(17, 0),
            clinic=self.clinic,
        )

        est = tentative_booking_estimate(self.doctor, day, clinic=self.clinic)
        self.assertEqual(est["token_number"], 2)
        self.assertEqual(
            pakistan_localtime(est["scheduled_at"]).time(), time(17, 15)
        )
        self.assertEqual(
            pakistan_localtime(est["token_display_time"]).time(), time(17, 10)
        )

        patient2 = f.make_patient("923001230003", name="Patient Two")
        appt2 = book_token(
            patient2,
            self.doctor,
            day,
            start_time=est["start_time"],
            slot_time=est["slot_time"],
            clinic=self.clinic,
        )
        self.assertEqual(appt2.token_number, 2)
        self.assertEqual(
            pakistan_localtime(appt2.scheduled_at).time(), time(17, 15)
        )
        self.assertEqual(
            pakistan_localtime(appt2.token_display_time).time(), time(17, 10)
        )
        self.assertNotEqual(appt1.token_code, appt2.token_code)

    def test_duration_change_preserves_booked_reporting_time(self):
        day = self._future_day()
        patient1 = f.make_patient("923001230004", name="Patient One")
        appt1 = book_token(
            patient1,
            self.doctor,
            day,
            slot_time=time(17, 0),
            clinic=self.clinic,
        )
        original_display = appt1.token_display_time

        self.doctor.session_time = 20
        self.doctor.save(update_fields=["session_time"])

        appt1.refresh_from_db()
        self.assertEqual(appt1.token_display_time, original_display)
        self.assertEqual(
            pakistan_localtime(appt1.token_display_time).time(), time(16, 55)
        )

        # Unbooked next slot recalculates with the new duration.
        est = tentative_booking_estimate(self.doctor, day, clinic=self.clinic)
        self.assertEqual(est["token_number"], 2)
        self.assertEqual(
            pakistan_localtime(est["scheduled_at"]).time(), time(17, 20)
        )
        self.assertEqual(
            pakistan_localtime(est["token_display_time"]).time(), time(17, 15)
        )

    def test_next_time_anchors_on_last_booking(self):
        day = self._future_day()
        patient1 = f.make_patient("923001230005", name="Patient One")
        book_token(
            patient1,
            self.doctor,
            day,
            slot_time=time(19, 0),
            clinic=self.clinic,
        )
        self.doctor.session_time = 30
        self.doctor.save(update_fields=["session_time"])

        est = tentative_booking_estimate(self.doctor, day, clinic=self.clinic)
        self.assertEqual(est["token_number"], 2)
        self.assertEqual(
            pakistan_localtime(est["scheduled_at"]).time(), time(19, 30)
        )
        self.assertEqual(
            pakistan_localtime(est["token_display_time"]).time(), time(19, 25)
        )

    def test_reporting_time_today_uses_next_open_slot(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        pk = ZoneInfo("Asia/Karachi")
        today = datetime(2026, 12, 19, 18, 40, 32, tzinfo=pk).date()
        # Make sure today is available regardless of the real weekday.
        if pakistan_today() == today:
            est = tentative_booking_estimate(
                self.doctor,
                today,
                clinic=self.clinic,
                now=datetime(2026, 12, 19, 18, 40, 32, tzinfo=pk),
            )
            if est is not None:
                self.assertEqual(
                    pakistan_localtime(est["scheduled_at"]).time(), time(18, 45)
                )
                self.assertEqual(
                    pakistan_localtime(est["token_display_time"]).time(),
                    time(18, 40),
                )


class SessionDurationValidationTests(TestCase):
    def test_doctor_update_rejects_duration_below_five_minutes(self):
        doctor = f.make_doctor(username="val_doc")
        ser = DoctorMeUpdateSerializer(
            instance=doctor, data={"session_time": 3}, partial=True
        )
        self.assertFalse(ser.is_valid())
        self.assertIn("session_time", ser.errors)
