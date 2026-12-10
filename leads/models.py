import uuid

from django.db import models


class ContactLead(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        CONVERTED = "converted", "Converted"
        CLOSED = "closed", "Closed"

    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )
    full_name = models.CharField(max_length=150)
    email = models.EmailField(db_index=True)
    phone = models.CharField(max_length=30)
    clinic_name = models.CharField(max_length=200, blank=True, default="")
    doctor_count = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text='Free text as entered on the form, e.g. "3-5".',
    )
    message = models.TextField(blank=True, default="")
    source = models.CharField(
        max_length=50,
        blank=True,
        default="landing_contact_form",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    notes = models.TextField(blank=True, default="")
    auto_reply_sent_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        clinic = f" — {self.clinic_name}" if self.clinic_name else ""
        return f"{self.full_name} ({self.email}){clinic}"
