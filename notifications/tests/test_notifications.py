"""FCM device tokens, notification APIs and booking/queue triggers."""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from appointments.models import Appointment
from appointments.services import book_token, pakistan_localtime, pakistan_today
from assistant.tests import factories as f
from notifications import fcm
from notifications.models import DeviceToken, PatientNotification
from patients.services.mr_number import create_patient

User = get_user_model()


def _make_patient_user(username: str, phone: str, name: str = "Test Patient"):
    user = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass12345",
        role=User.Role.PATIENT,
    )
    patient = create_patient(phone=phone, name=name, user=user)
    return user, patient


class DeviceTokenApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user, _ = _make_patient_user("device_patient", "03001110001")
        self.client.force_authenticate(user=self.user)

    def test_register_and_refresh_device_token(self):
        res = self.client.post(
            "/api/patient/devices/",
            {"token": "fcm-token-1", "platform": "android"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(DeviceToken.objects.count(), 1)

        res2 = self.client.post(
            "/api/patient/devices/",
            {"token": "fcm-token-1", "platform": "ios"},
            format="json",
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK, res2.data)
        self.assertEqual(DeviceToken.objects.count(), 1)
        device = DeviceToken.objects.get(token="fcm-token-1")
        self.assertEqual(device.platform, DeviceToken.Platform.IOS)
        self.assertTrue(device.is_active)

    def test_unregister_device_token(self):
        DeviceToken.objects.create(
            user=self.user, token="fcm-token-2", platform="android"
        )

        res = self.client.delete("/api/patient/devices/?token=fcm-token-2")

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(DeviceToken.objects.get(token="fcm-token-2").is_active)

    def test_unregister_requires_token_and_rejects_unknown(self):
        res = self.client.delete("/api/patient/devices/")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        res2 = self.client.delete("/api/patient/devices/?token=unknown")
        self.assertEqual(res2.status_code, status.HTTP_404_NOT_FOUND)

    def test_requires_patient_role(self):
        self.client.force_authenticate(user=None)
        res = self.client.post(
            "/api/patient/devices/", {"token": "x"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        doctor = User.objects.create_user(
            username="device_doctor", password="pw", role="doctor"
        )
        self.client.force_authenticate(user=doctor)
        res2 = self.client.post(
            "/api/patient/devices/", {"token": "x"}, format="json"
        )
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)


class NotificationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user, self.patient = _make_patient_user(
            "notif_patient", "03001110002", "Notif Patient"
        )
        self.other_user, _ = _make_patient_user(
            "other_patient", "03001110003", "Other Patient"
        )
        self.n1 = PatientNotification.objects.create(
            user=self.user,
            kind=PatientNotification.Kind.GENERAL,
            title="First",
            body="Body one",
            data={"a": 1},
        )
        self.n2 = PatientNotification.objects.create(
            user=self.user,
            kind=PatientNotification.Kind.QUEUE_TURN,
            title="Second",
            body="Body two",
        )
        self.read_notif = PatientNotification.objects.create(
            user=self.user,
            kind=PatientNotification.Kind.GENERAL,
            title="Read one",
            body="Body read",
            is_read=True,
        )
        self.other_notif = PatientNotification.objects.create(
            user=self.other_user,
            kind=PatientNotification.Kind.GENERAL,
            title="Other",
            body="Other body",
        )
        self.client.force_authenticate(user=self.user)

    def test_list_only_own_notifications_newest_first(self):
        res = self.client.get("/api/patient/notifications/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 3)
        ids = [row["id"] for row in res.data["results"]]
        self.assertNotIn(self.other_notif.id, ids)
        self.assertEqual(ids[0], self.read_notif.id)

    def test_list_unread_filter_and_unread_count(self):
        res = self.client.get("/api/patient/notifications/?unread=1")
        self.assertEqual(res.data["count"], 2)
        ids = {row["id"] for row in res.data["results"]}
        self.assertEqual(ids, {self.n1.id, self.n2.id})

        res2 = self.client.get("/api/patient/notifications/unread-count/")
        self.assertEqual(res2.data, {"count": 2})

    def test_mark_single_read(self):
        res = self.client.post(f"/api/patient/notifications/{self.n1.id}/read/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.n1.refresh_from_db()
        self.assertTrue(self.n1.is_read)
        self.assertIsNotNone(self.n1.read_at)

        # Other user's notification cannot be marked.
        res2 = self.client.post(
            f"/api/patient/notifications/{self.other_notif.id}/read/"
        )
        self.assertEqual(res2.status_code, status.HTTP_404_NOT_FOUND)

    def test_mark_all_read(self):
        res = self.client.post("/api/patient/notifications/read-all/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["updated"], 2)
        self.assertEqual(
            PatientNotification.objects.filter(
                user=self.user, is_read=False
            ).count(),
            0,
        )
        # Other user's notification stays unread.
        self.other_notif.refresh_from_db()
        self.assertFalse(self.other_notif.is_read)

    def test_requires_patient_auth(self):
        self.client.force_authenticate(user=None)
        res = self.client.get("/api/patient/notifications/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class NotificationTriggerTests(TestCase):
    def setUp(self):
        self.clinic = f.make_clinic(name="Notif Clinic")
        self.doctor = f.make_doctor(
            username="notif_doc", clinic=self.clinic, session_time=15
        )
        self.user1, self.patient1 = _make_patient_user(
            "trig_patient_1", "03001110004", "Patient One"
        )
        self.user2, self.patient2 = _make_patient_user(
            "trig_patient_2", "03001110005", "Patient Two"
        )
        self.t1 = DeviceToken.objects.create(
            user=self.user1, token="device-token-1", platform="android"
        )
        self.t2 = DeviceToken.objects.create(
            user=self.user2, token="device-token-2", platform="android"
        )

    def test_booking_creates_notification_and_pushes(self):
        with patch("notifications.services.push_to_user") as mock_push:
            with self.captureOnCommitCallbacks(execute=True):
                appt = book_token(
                    self.patient1,
                    self.doctor,
                    pakistan_today(),
                    slot_time=time(9, 0),
                    clinic=self.clinic,
                    allow_past_slot=True,
                )

        notif = PatientNotification.objects.get(
            user=self.user1,
            kind=PatientNotification.Kind.APPOINTMENT_BOOKED,
        )
        self.assertEqual(notif.appointment_id, appt.id)
        self.assertIn(appt.token_code, notif.body)
        self.assertIn("Reporting time:", notif.body)
        self.assertEqual(notif.data["token_code"], appt.token_code)
        self.assertEqual(notif.data["appointment_id"], appt.id)
        mock_push.assert_called_once()
        args = mock_push.call_args.args
        self.assertEqual(args[3]["type"], "appointment_booked")
        # Reporting time is 5 minutes before the actual slot (9:00 -> 8:55).
        self.assertEqual(
            pakistan_localtime(appt.token_display_time).time(), time(8, 55)
        )

    def test_completing_token_notifies_next_patient(self):
        day = pakistan_today()
        appt1 = book_token(
            self.patient1,
            self.doctor,
            day,
            slot_time=time(9, 0),
            clinic=self.clinic,
            allow_past_slot=True,
        )
        appt2 = book_token(
            self.patient2,
            self.doctor,
            day,
            slot_time=time(9, 15),
            clinic=self.clinic,
            allow_past_slot=True,
        )
        PatientNotification.objects.all().delete()

        with patch("notifications.services.push_to_user") as mock_push:
            with self.captureOnCommitCallbacks(execute=True):
                appt1.status = Appointment.Status.COMPLETED
                appt1.save(update_fields=["status"])

        notif = PatientNotification.objects.get(
            user=self.user2, kind=PatientNotification.Kind.QUEUE_TURN
        )
        self.assertEqual(notif.appointment_id, appt2.id)
        self.assertIn(appt2.token_code, notif.body)
        self.assertEqual(notif.data["token_number"], appt2.token_number)
        self.assertEqual(mock_push.call_count, 1)

        # Dedupe: running the trigger again does not create a second notification.
        from notifications.services import notify_queue_turn

        self.assertIsNone(notify_queue_turn(appt1))
        self.assertEqual(
            PatientNotification.objects.filter(
                user=self.user2, kind=PatientNotification.Kind.QUEUE_TURN
            ).count(),
            1,
        )

    def test_cancelling_token_notifies_next_patient(self):
        day = pakistan_today()
        appt1 = book_token(
            self.patient1,
            self.doctor,
            day,
            slot_time=time(10, 0),
            clinic=self.clinic,
            allow_past_slot=True,
        )
        appt2 = book_token(
            self.patient2,
            self.doctor,
            day,
            slot_time=time(10, 15),
            clinic=self.clinic,
            allow_past_slot=True,
        )
        PatientNotification.objects.all().delete()

        with patch("notifications.services.push_to_user"):
            with self.captureOnCommitCallbacks(execute=True):
                appt1.status = Appointment.Status.CANCELLED
                appt1.save(update_fields=["status"])

        self.assertTrue(
            PatientNotification.objects.filter(
                user=self.user2,
                kind=PatientNotification.Kind.QUEUE_TURN,
                appointment_id=appt2.id,
            ).exists()
        )

    def test_patient_without_user_skips_notification(self):
        no_user_patient = f.make_patient("03001110099", name="No App Patient")
        with patch("notifications.services.push_to_user") as mock_push:
            book_token(
                no_user_patient,
                self.doctor,
                pakistan_today(),
                slot_time=time(11, 0),
                clinic=self.clinic,
                allow_past_slot=True,
            )
        self.assertEqual(PatientNotification.objects.count(), 0)
        mock_push.assert_not_called()


class FcmSendTests(TestCase):
    def test_send_push_sends_payload_and_deactivates_invalid_token(self):
        DeviceToken.objects.create(
            user=_make_patient_user("fcm_user_1", "03001110006")[0],
            token="good-token",
        )
        DeviceToken.objects.create(
            user=_make_patient_user("fcm_user_2", "03001110007")[0],
            token="bad-token",
        )

        sent = {}

        class UnregisteredError(Exception):
            pass

        def fake_send_each(messages):
            sent["messages"] = messages
            return SimpleNamespace(
                responses=[
                    SimpleNamespace(success=True, exception=None),
                    SimpleNamespace(success=False, exception=UnregisteredError()),
                ]
            )

        fake_messaging = SimpleNamespace(
            Message=lambda **kw: kw,
            Notification=lambda **kw: kw,
            send_each=fake_send_each,
        )

        with patch("notifications.fcm._get_messaging", return_value=fake_messaging):
            fcm.send_push(
                ["good-token", "bad-token"],
                "Title",
                "Body",
                {"appointment_id": 7, "token_code": "AB-001"},
            )

        messages = sent["messages"]
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["token"], "good-token")
        self.assertEqual(messages[0]["notification"]["title"], "Title")
        self.assertEqual(
            messages[0]["data"],
            {"appointment_id": "7", "token_code": "AB-001"},
        )
        self.assertTrue(DeviceToken.objects.get(token="good-token").is_active)
        self.assertFalse(DeviceToken.objects.get(token="bad-token").is_active)

    def test_missing_credentials_is_noop(self):
        with patch("notifications.fcm._get_messaging", return_value=None):
            # Should not raise.
            fcm.send_push(["some-token"], "Title", "Body", {})
