from django.conf import settings
from django.db import models


class DeviceToken(models.Model):
    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"
        WEB = "web", "Web"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="device_tokens",
    )
    token = models.CharField(max_length=255, unique=True)
    platform = models.CharField(
        max_length=16,
        choices=Platform.choices,
        default=Platform.ANDROID,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        indexes = [
            models.Index(fields=["user", "is_active"]),
        ]

    def __str__(self):
        return f"{self.user} [{self.platform}] ...{self.token[-8:]}"


class PatientNotification(models.Model):
    class Kind(models.TextChoices):
        APPOINTMENT_BOOKED = "appointment_booked", "Appointment booked"
        QUEUE_TURN = "queue_turn", "Queue turn"
        FOLLOW_UP = "follow_up", "Follow-up reminder"
        DOCTOR_VACATION = "doctor_vacation", "Doctor on vacation"
        APPOINTMENT_CANCELLED = "appointment_cancelled", "Appointment cancelled"
        SUBSCRIPTION_DUE = "subscription_due", "Subscription due"
        TODAY_APPOINTMENT = "today_appointment", "Today's appointments"
        FOLLOW_UP_VISIT = "follow_up_visit", "Follow-up visits"
        GENERAL = "general", "General"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    kind = models.CharField(
        max_length=32,
        choices=Kind.choices,
        default=Kind.GENERAL,
    )
    title = models.CharField(max_length=150)
    body = models.TextField()
    data = models.JSONField(default=dict, blank=True)
    appointment = models.ForeignKey(
        "appointments.Appointment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "is_read", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.kind}: {self.title} → {self.user}"
