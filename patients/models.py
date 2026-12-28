import uuid

from django.conf import settings
from django.db import models

from catalog.models import Speciality


class PatientProfile(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="patient_profile",
    )
    phone = models.CharField(max_length=20, unique=True, db_index=True)
    name = models.CharField(max_length=150)
    mr_number = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        help_text="Platform-wide Medical Record number (e.g. MR-000001).",
    )
    is_verified = models.BooleanField(default=False)
    appointments_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        mr = self.mr_number or "—"
        return f"{self.name} ({self.phone}) [{mr}]"

    def save(self, *args, **kwargs):
        # Safety net for stray .objects.create(...) without an MR.
        if self.pk is None and not (self.mr_number or "").strip():
            from patients.services.mr_number import allocate_mr_number

            self.mr_number = allocate_mr_number()
        super().save(*args, **kwargs)


class SymptomCheck(models.Model):
    class Urgency(models.TextChoices):
        ROUTINE = "routine", "Routine"
        URGENT = "urgent", "Urgent"
        EMERGENCY = "emergency", "Emergency"

    patient = models.ForeignKey(
        PatientProfile,
        on_delete=models.CASCADE,
        related_name="symptom_checks",
    )
    symptoms_text = models.TextField()
    urgency = models.CharField(
        max_length=20,
        choices=Urgency.choices,
        default=Urgency.ROUTINE,
    )
    summary = models.TextField(blank=True, default="")
    recommended_specialities = models.ManyToManyField(
        Speciality,
        related_name="symptom_checks",
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"SymptomCheck #{self.pk} ({self.patient})"
