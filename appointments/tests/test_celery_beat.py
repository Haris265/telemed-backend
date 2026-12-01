"""Smoke tests for Celery beat schedule + app import."""

from django.test import SimpleTestCase


class CeleryBeatScheduleTests(SimpleTestCase):
    def test_beat_schedule_has_reminder_and_expire_tasks(self):
        from django.conf import settings

        schedule = settings.CELERY_BEAT_SCHEDULE
        self.assertIn("send-follow-up-reminders", schedule)
        self.assertEqual(
            schedule["send-follow-up-reminders"]["task"],
            "appointments.send_follow_up_reminders",
        )
        self.assertIn("expire-subscriptions", schedule)
        self.assertEqual(
            schedule["expire-subscriptions"]["task"],
            "billing.expire_subscriptions",
        )

    def test_celery_app_imports(self):
        from config.celery import app

        self.assertEqual(app.main, "telemed")
