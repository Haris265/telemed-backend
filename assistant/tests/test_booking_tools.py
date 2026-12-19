import json
from datetime import date, time, timedelta

from django.test import TestCase

from appointments.models import Appointment
from appointments.services import book_token, pakistan_localtime, pakistan_today
from assistant.context import ClinicContext
from assistant.services.cancellation import cancel_for_patient
from assistant.services.patients import get_or_create_patient
from assistant.tests import factories as f
from assistant.tools import build_tools
from assistant.tools.booking import FEE_LABEL, PAYMENT_CASH


class BookingToolTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic()
        self.spec = f.make_speciality("Dermatology")
        self.doctor = f.make_doctor(
            username="book_doc", clinic=self.clinic, specialities=[self.spec]
        )
        f.seed_week_availability(self.doctor, self.clinic)
        self.config = f.enable_assistant(self.clinic)
        self.session = {
            "turn_no": 1,
            "patient_name": "",
            "pending": None,
            "refs": [],
            "messages": [],
            "summary": "",
        }
        self.ctx = ClinicContext(
            clinic=self.clinic,
            config=self.config,
            plan=self.config.plan,
            phone="923007777777",
        )

    def _tools(self):
        return {t.name: t for t in build_tools(self.ctx, self.session)}

    def _future_date(self):
        from assistant.services import slots as slot_svc

        dates = slot_svc.next_available_dates(self.doctor, self.clinic, limit=5)
        today = pakistan_today()
        chosen = next(
            row for row in dates if date.fromisoformat(row["date"]) > today
        )
        return chosen

    def test_two_phase_same_turn_rejected(self):
        tools = self._tools()
        chosen = self._future_date()
        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertTrue(prep["ok"], prep)
        # Same turn_no as prepare
        confirm = json.loads(tools["confirm_booking"].invoke({}))
        self.assertFalse(confirm["ok"])
        self.assertEqual(confirm["error"]["code"], "pending_not_confirmed")

    def test_confirm_next_turn_needs_name_then_books(self):
        tools = self._tools()
        chosen = self._future_date()
        json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.session["turn_no"] = 2
        confirm = json.loads(tools["confirm_booking"].invoke({}))
        self.assertEqual(confirm["error"]["code"], "needs_name")
        json.loads(tools["set_patient_name"].invoke({"name": "Sara Ali"}))
        confirm2 = json.loads(tools["confirm_booking"].invoke({}))
        self.assertTrue(confirm2["ok"], confirm2)
        self.assertIn("token_code", confirm2["data"])
        self.assertIn("time_label", confirm2["data"])

    def test_prepare_blocks_existing_active_appointment(self):
        chosen = self._future_date()
        patient = f.make_patient(self.ctx.phone, name="Sara Ali")
        book_token(
            patient,
            self.doctor,
            date.fromisoformat(chosen["date"]) + timedelta(days=1),
            slot_time=time(11, 0),
            clinic=self.clinic,
        )
        tools = self._tools()
        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertFalse(prep["ok"])
        self.assertEqual(prep["error"]["code"], "active_appointment_exists")
        facts = prep["error"]["appointment"]
        for key in ("token_code", "doctor", "date_label", "time_label", "can_cancel", "cancel_until"):
            self.assertIn(key, facts)
        self.assertIsNone(self.session["pending"])

    def test_confirm_blocks_appointment_created_after_prepare(self):
        chosen = self._future_date()
        tools = self._tools()
        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertTrue(prep["ok"], prep)
        patient = get_or_create_patient(phone=self.ctx.phone, name="Sara Ali")
        book_token(
            patient,
            self.doctor,
            date.fromisoformat(chosen["date"]),
            start_time=time(9, 0),
            clinic=self.clinic,
        )
        self.session["turn_no"] = 2
        self.session["patient_name"] = "Sara Ali"
        confirm = json.loads(tools["confirm_booking"].invoke({}))
        self.assertFalse(confirm["ok"])
        self.assertEqual(confirm["error"]["code"], "active_appointment_exists")
        self.assertIn("token_code", confirm["error"]["appointment"])
        self.assertIsNone(self.session["pending"])

    def test_cancel_then_prepare_and_confirm(self):
        chosen = self._future_date()
        patient = f.make_patient(self.ctx.phone, name="Sara Ali")
        existing = book_token(
            patient,
            self.doctor,
            date.fromisoformat(chosen["date"]) + timedelta(days=1),
            slot_time=time(11, 0),
            clinic=self.clinic,
        )
        tools = self._tools()
        blocked = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertEqual(blocked["error"]["code"], "active_appointment_exists")
        cancel_for_patient(existing.id, patient=patient, clinic=self.clinic)
        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertTrue(prep["ok"], prep)
        self.session["turn_no"] = 2
        json.loads(tools["set_patient_name"].invoke({"name": "Sara Ali"}))
        confirm = json.loads(tools["confirm_booking"].invoke({}))
        self.assertTrue(confirm["ok"], confirm)

    def test_prepare_and_confirm_share_fee_fields(self):
        chosen = self._future_date()
        tools = self._tools()
        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertTrue(prep["ok"], prep)
        summary = prep["data"]["confirm_summary"]
        self.assertTrue(summary["tentative"])
        self.assertIn("time", summary)
        self.session["turn_no"] = 2
        json.loads(tools["set_patient_name"].invoke({"name": "Sara Ali"}))
        confirm = json.loads(tools["confirm_booking"].invoke({}))
        self.assertTrue(confirm["ok"], confirm)
        for key in ("clinic", "payment", "fee", "fee_label"):
            self.assertEqual(summary[key], confirm["data"][key])
        self.assertEqual(summary["payment"], PAYMENT_CASH)
        self.assertEqual(summary["fee_label"], FEE_LABEL)
        self.assertEqual(summary["clinic"], self.clinic.name)

    def test_availability_date_returns_tentative_time_not_slots(self):
        chosen = self._future_date()
        tools = self._tools()
        avail = json.loads(
            tools["get_doctor_availability"].invoke(
                {"doctor_id": self.doctor.id, "date": chosen["date"]}
            )
        )
        self.assertTrue(avail["ok"], avail)
        data = avail["data"]
        self.assertNotIn("times", data)
        self.assertIn("tentative_time", data)
        self.assertEqual(data["tentative_token_number"], 1)
        self.assertIsNone(self.session.get("last_offered_slots"))

        prep = json.loads(
            tools["prepare_booking"].invoke(
                {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
            )
        )
        self.assertTrue(prep["ok"], prep)
        self.assertEqual(prep["data"]["confirm_summary"]["time"], data["tentative_time"])

    def test_two_patients_get_sequential_tokens_and_tentative_times(self):
        # Mirror Dr. Hammad: 6:00 PM - 9:00 PM, 10-minute sessions.
        from catalog.models import DoctorAvailability

        DoctorAvailability.objects.filter(doctor=self.doctor).delete()
        for weekday in range(7):
            DoctorAvailability.objects.create(
                doctor=self.doctor,
                clinic=self.clinic,
                weekday=weekday,
                specific_date=None,
                start_time=time(18, 0),
                end_time=time(21, 0),
                is_active=True,
            )
        self.doctor.session_time = 10
        self.doctor.save(update_fields=["session_time"])

        chosen = self._future_date()
        day = date.fromisoformat(chosen["date"])

        def book_for(phone: str, name: str):
            session = {
                "turn_no": 1,
                "patient_name": "",
                "pending": None,
                "refs": [],
                "messages": [],
                "summary": "",
            }
            ctx = ClinicContext(
                clinic=self.clinic,
                config=self.config,
                plan=self.config.plan,
                phone=phone,
            )
            tools = {t.name: t for t in build_tools(ctx, session)}
            prep = json.loads(
                tools["prepare_booking"].invoke(
                    {"doctor_id": self.doctor.id, "token_date": chosen["date"]}
                )
            )
            self.assertTrue(prep["ok"], prep)
            summary = prep["data"]["confirm_summary"]
            session["turn_no"] = 2
            json.loads(tools["set_patient_name"].invoke({"name": name}))
            confirm = json.loads(tools["confirm_booking"].invoke({}))
            self.assertTrue(confirm["ok"], confirm)
            return summary, confirm["data"]

        first_summary, first_confirm = book_for("923001111111", "Patient One")
        self.assertEqual(first_summary["time"], "5:55 PM")
        self.assertEqual(first_confirm["time_label"], "5:55 PM")

        second_summary, second_confirm = book_for("923002222222", "Patient Two")
        self.assertEqual(second_summary["time"], "6:05 PM")
        self.assertEqual(second_confirm["time_label"], "6:05 PM")

        appts = list(
            Appointment.objects.filter(doctor=self.doctor, token_date=day)
            .order_by("token_number")
        )
        self.assertEqual([a.token_number for a in appts], [1, 2])
        self.assertEqual(
            [a.token_number for a in appts],
            sorted(a.token_number for a in appts),
        )
        self.assertNotEqual(appts[0].token_code, appts[1].token_code)
        self.assertEqual(
            [pakistan_localtime(a.scheduled_at).time() for a in appts],
            [time(18, 0), time(18, 10)],
        )
        self.assertEqual(
            [pakistan_localtime(a.token_display_time).time() for a in appts],
            [time(17, 55), time(18, 5)],
        )
