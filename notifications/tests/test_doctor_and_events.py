"""Doctor notifications + cancellation, vacation and follow-up triggers."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from appointments.models import Appointment, VisitAttachment
from appointments.services import book_token, pakistan_today
from assistant.tests import factories as f
from catalog.models import DoctorClinic, DoctorSubscription
from notifications.models import DeviceToken, PatientNotification
from patients.services.mr_number import create_patient

User = get_user_model()
PK = ZoneInfo("Asia/Karachi")


def _make_patient_user(username: str, phone: str, name: str = "Test Patient"):
    user = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass12345",
        role=User.Role.PATIENT,
    )
    patient = create_patient(phone=phone, name=name, user=user)
    return user, patient


class DoctorDeviceAndNotificationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.doctor = f.make_doctor(username="notif_doctor_api")
        self.doctor_user = self.doctor.user
        self.client.force_authenticate(user=self.doctor_user)

    def test_doctor_device_token_register_unregister(self):
        res = self.client.post(
            "/api/doctor/devices/",
            {"token": "doc-fcm-1", "platform": "ios"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertTrue(
            DeviceToken.objects.filter(user=self.doctor_user, token="doc-fcm-1").exists()
        )

        res2 = self.client.delete("/api/doctor/devices/?token=doc-fcm-1")
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertFalse(DeviceToken.objects.get(token="doc-fcm-1").is_active)

    def test_patient_cannot_use_doctor_endpoints(self):
        patient_user, _ = _make_patient_user("notif_patient_api", "03001120001")
        self.client.force_authenticate(user=patient_user)
        res = self.client.post(
            "/api/doctor/devices/", {"token": "x"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        res2 = self.client.get("/api/doctor/notifications/")
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)

    def test_doctor_notifications_list_and_read(self):
        n1 = PatientNotification.objects.create(
            user=self.doctor_user,
            kind=PatientNotification.Kind.TODAY_APPOINTMENT,
            title="Today's appointments",
            body="You have 2 appointments today.",
        )
        PatientNotification.objects.create(
            user=self.doctor_user,
            kind=PatientNotification.Kind.SUBSCRIPTION_DUE,
            title="Subscription due",
            body="Renew now.",
            is_read=True,
        )
        res = self.client.get("/api/doctor/notifications/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 2)
        self.assertEqual(
            {row["id"] for row in res.data["results"]},
            set(PatientNotification.objects.filter(user=self.doctor_user).values_list("id", flat=True)),
        )

        unread = self.client.get("/api/doctor/notifications/unread-count/")
        self.assertEqual(unread.data, {"count": 1})

        mark = self.client.post(f"/api/doctor/notifications/{n1.id}/read/")
        self.assertEqual(mark.status_code, status.HTTP_200_OK)
        n1.refresh_from_db()
        self.assertTrue(n1.is_read)

        all_read = self.client.post("/api/doctor/notifications/read-all/")
        self.assertEqual(all_read.status_code, status.HTTP_200_OK)


class CancellationNotificationTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Cancel Notif Clinic")
        self.doctor = f.make_doctor(
            username="cancel_notif_doc", clinic=self.clinic, session_time=15
        )
        self.user, self.patient = _make_patient_user(
            "cancel_notif_patient", "03001120002", "Cancel Patient"
        )

    def test_cancelled_appointment_notifies_patient(self):
        appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=1),
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        PatientNotification.objects.all().delete()

        with patch("notifications.services.push_to_user") as mock_push:
            with self.captureOnCommitCallbacks(execute=True):
                appt.status = Appointment.Status.CANCELLED
                appt.save(update_fields=["status"])

        notif = PatientNotification.objects.get(
            user=self.user,
            kind=PatientNotification.Kind.APPOINTMENT_CANCELLED,
        )
        self.assertEqual(notif.title, "Appointment cancelled")
        self.assertIn(appt.token_code, notif.body)
        args = mock_push.call_args.args
        self.assertEqual(args[3]["type"], "appointment_cancelled")

    def test_rejected_appointment_notifies_patient(self):
        appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today() + timedelta(days=2),
            slot_time=time(11, 0),
            clinic=self.clinic,
        )
        PatientNotification.objects.all().delete()

        with patch("notifications.services.push_to_user"):
            with self.captureOnCommitCallbacks(execute=True):
                appt.status = Appointment.Status.REJECTED
                appt.save(update_fields=["status"])

        notif = PatientNotification.objects.get(
            user=self.user,
            kind=PatientNotification.Kind.APPOINTMENT_CANCELLED,
        )
        self.assertEqual(notif.title, "Appointment rejected")

    def test_past_cancelled_appointment_does_not_notify(self):
        yesterday = pakistan_today() - timedelta(days=1)
        appt = Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            clinic=self.clinic,
            scheduled_at=datetime.combine(yesterday, time(10, 0)).replace(
                tzinfo=PK
            ),
            token_date=yesterday,
            token_number=1,
            status=Appointment.Status.UPCOMING,
        )
        PatientNotification.objects.all().delete()

        with patch("notifications.services.push_to_user"):
            with self.captureOnCommitCallbacks(execute=True):
                appt.status = Appointment.Status.CANCELLED
                appt.save(update_fields=["status"])

        self.assertFalse(
            PatientNotification.objects.filter(
                user=self.user,
                kind=PatientNotification.Kind.APPOINTMENT_CANCELLED,
            ).exists()
        )


class DoctorVacationNotificationTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Vacation Notif Clinic")
        self.doctor = f.make_doctor(
            username="vac_notif_doc", clinic=self.clinic, session_time=15
        )
        self.user_in, self.patient_in = _make_patient_user(
            "vac_in_patient", "03001120003", "In Window"
        )
        self.user_out, self.patient_out = _make_patient_user(
            "vac_out_patient", "03001120004", "Out Window"
        )

    def test_vacation_notifies_only_affected_patients_and_dedupes(self):
        today = pakistan_today()
        in_day = today + timedelta(days=1)
        out_day = today + timedelta(days=6)
        appt_in = book_token(
            self.patient_in,
            self.doctor,
            in_day,
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        book_token(
            self.patient_out,
            self.doctor,
            out_day,
            slot_time=time(10, 0),
            clinic=self.clinic,
        )
        PatientNotification.objects.all().delete()

        link = DoctorClinic.objects.get(doctor=self.doctor, clinic=self.clinic)
        link.on_vacation = True
        link.vacation_from = today + timedelta(days=1)
        link.vacation_until = today + timedelta(days=2)
        with patch("notifications.services.push_to_user") as mock_push:
            with self.captureOnCommitCallbacks(execute=True):
                link.save(
                    update_fields=["on_vacation", "vacation_from", "vacation_until"]
                )

        notif = PatientNotification.objects.get(
            user=self.user_in,
            kind=PatientNotification.Kind.DOCTOR_VACATION,
        )
        self.assertEqual(notif.appointment_id, appt_in.id)
        self.assertIn(appt_in.token_code, notif.body)
        self.assertFalse(
            PatientNotification.objects.filter(
                user=self.user_out,
                kind=PatientNotification.Kind.DOCTOR_VACATION,
            ).exists()
        )
        self.assertEqual(mock_push.call_count, 1)

        # Saving again the same day does not duplicate.
        link.save(
            update_fields=["on_vacation", "vacation_from", "vacation_until"]
        )
        self.assertEqual(
            PatientNotification.objects.filter(
                user=self.user_in,
                kind=PatientNotification.Kind.DOCTOR_VACATION,
            ).count(),
            1,
        )


class FollowUpNotificationTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="FollowUp Notif Clinic")
        self.doctor = f.make_doctor(
            username="followup_notif_doc", clinic=self.clinic, session_time=15
        )
        self.user, self.patient = _make_patient_user(
            "followup_notif_patient", "03001120005", "Follow Patient"
        )
        self.appt = book_token(
            self.patient,
            self.doctor,
            pakistan_today(),
            slot_time=time(9, 0),
            clinic=self.clinic,
            allow_past_slot=True,
        )

    def test_follow_up_command_notifies_patient_and_doctor(self):
        tomorrow = (datetime.now(PK) + timedelta(days=1)).date()
        follow_up_at = datetime.combine(tomorrow, time(10, 0)).replace(tzinfo=PK)
        VisitAttachment.objects.create(
            appointment=self.appt,
            kind=VisitAttachment.Kind.VOICE,
            file="visit_attachments/followup-test.ogg",
            follow_up_at=follow_up_at,
        )
        PatientNotification.objects.all().delete()

        class FakeWhatsApp:
            phone_number_id = "x"

            def send_text(self, *args, **kwargs):
                return {"success": True}

        with patch(
            "appointments.management.commands.send_follow_up_reminders.MetaWhatsAppClient.for_doctor",
            return_value=FakeWhatsApp(),
        ):
            out = StringIO()
            call_command("send_follow_up_reminders", stdout=out)

        patient_notif = PatientNotification.objects.get(
            user=self.user, kind=PatientNotification.Kind.FOLLOW_UP
        )
        self.assertIn("Follow-up", patient_notif.title)
        doctor_notif = PatientNotification.objects.get(
            user=self.doctor.user,
            kind=PatientNotification.Kind.FOLLOW_UP_VISIT,
        )
        self.assertIn(self.patient.name, doctor_notif.body)


class DoctorDailyNotificationsTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Doctor Daily Clinic")
        self.doctor = f.make_doctor(
            username="doctor_daily_doc", clinic=self.clinic, session_time=15
        )
        self.patient = f.make_patient("03001120006", name="Daily Patient")

    def test_today_appointments_and_subscription_due_command(self):
        today = pakistan_today()
        book_token(
            self.patient,
            self.doctor,
            today,
            slot_time=time(19, 0),
            clinic=self.clinic,
            allow_past_slot=True,
        )
        DoctorSubscription.objects.create(
            doctor=self.doctor,
            amount=1500,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=2),
            is_active=True,
        )
        PatientNotification.objects.all().delete()

        out = StringIO()
        call_command("send_doctor_notifications", stdout=out)

        self.assertTrue(
            PatientNotification.objects.filter(
                user=self.doctor.user,
                kind=PatientNotification.Kind.TODAY_APPOINTMENT,
            ).exists()
        )
        sub_notif = PatientNotification.objects.get(
            user=self.doctor.user,
            kind=PatientNotification.Kind.SUBSCRIPTION_DUE,
        )
        self.assertIn("due", sub_notif.body.lower())

        # Running again the same day should not duplicate.
        call_command("send_doctor_notifications", stdout=StringIO())
        self.assertEqual(
            PatientNotification.objects.filter(
                user=self.doctor.user,
                kind=PatientNotification.Kind.TODAY_APPOINTMENT,
            ).count(),
            1,
        )
        self.assertEqual(
            PatientNotification.objects.filter(
                user=self.doctor.user,
                kind=PatientNotification.Kind.SUBSCRIPTION_DUE,
            ).count(),
            1,
        )

    def test_celery_task_runs_command(self):
        from notifications.tasks import send_doctor_notifications_task

        self.assertEqual(send_doctor_notifications_task.run(), "ok")
