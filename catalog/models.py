from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
import uuid


class Speciality(models.Model):
    name = models.CharField(max_length=120, unique=True)
    icon = models.ImageField(upload_to="specialities/", blank=True, null=True)
    icon_url = models.URLField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "specialities"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def display_icon(self):
        if self.icon:
            return self.icon.url
        return self.icon_url


class Clinic(models.Model):
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300)
    city = models.CharField(max_length=100, blank=True, default="")
    area = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Neighbourhood/area name used for map search (e.g. Gulshan, Clifton).",
    )
    phone = models.CharField(max_length=30, blank=True, default="")
    billing_email = models.EmailField(blank=True, default="")
    owner_name = models.CharField(max_length=200, blank=True, default="")
    latitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True
    )
    longitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.name

    def has_active_package(self) -> bool:
        today = timezone.localdate()
        return self.subscriptions.filter(
            status="active",
            is_active=True,
            start_date__lte=today,
            end_date__gte=today,
        ).exists()


class DoctorProfile(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="doctor_profile",
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    specialities = models.ManyToManyField(Speciality, related_name="doctors", blank=True)
    clinic = models.ForeignKey(
        Clinic,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="doctors",
    )
    session_time = models.PositiveIntegerField(
        default=15,
        validators=[MinValueValidator(5)],
        help_text="Consultation duration in minutes (min 5).",
    )
    consultation_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Expected consultation fee (PKR) for WhatsApp bank-transfer bookings.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Dr. {self.first_name} {self.last_name}"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def consultation_duration(self) -> int:
        return max(int(self.session_time or 15), 5)

    def has_active_subscription(self) -> bool:
        today = timezone.localdate()
        return self.subscriptions.filter(
            is_active=True,
            start_date__lte=today,
            end_date__gte=today,
        ).exists()

    def has_active_marketing(self) -> bool:
        today = timezone.localdate()
        return self.marketing_subscriptions.filter(
            is_active=True,
            start_date__lte=today,
            end_date__gte=today,
        ).exists()

    @property
    def marketing_enabled(self) -> bool:
        return self.has_active_marketing()

    @property
    def subscription_status(self) -> str:
        today = timezone.localdate()
        active = self.subscriptions.filter(
            is_active=True,
            start_date__lte=today,
            end_date__gte=today,
        ).exists()
        if active:
            return "subscribed"
        if self.subscriptions.exists():
            return "expired"
        return "none"


class DoctorBankAccount(models.Model):
    """Bank account a doctor shares with patients for transfer payments."""

    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="bank_accounts",
    )
    bank_name = models.CharField(max_length=120)
    account_title = models.CharField(max_length=200)
    account_number = models.CharField(max_length=64)
    iban = models.CharField(max_length=64, blank=True, default="")
    is_primary = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_primary", "-created_at", "-id"]

    def __str__(self):
        return f"{self.bank_name} {self.account_number} ({self.doctor})"


class DoctorSubscription(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "cash", "Cash"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="subscriptions",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.doctor} ({self.start_date} → {self.end_date})"

    @property
    def is_currently_valid(self) -> bool:
        today = timezone.localdate()
        return self.is_active and self.start_date <= today <= self.end_date


class DoctorClinic(models.Model):
    """Links a doctor to clinics they practice at (supports multiple clinics)."""

    class CommissionType(models.TextChoices):
        PERCENTAGE = "percentage", "Percentage"
        FIXED = "fixed", "Fixed"

    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="doctor_clinics",
    )
    clinic = models.ForeignKey(
        Clinic,
        on_delete=models.CASCADE,
        related_name="doctor_clinics",
    )
    is_primary = models.BooleanField(default=False)
    commission_type = models.CharField(
        max_length=20,
        choices=CommissionType.choices,
        default=CommissionType.PERCENTAGE,
    )
    commission_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=20,
        help_text="Clinic commission: percent (0-100) or fixed PKR amount.",
    )
    commission_updated_at = models.DateTimeField(null=True, blank=True)
    discounted_commission_type = models.CharField(
        max_length=20,
        choices=CommissionType.choices,
        default=CommissionType.PERCENTAGE,
    )
    discounted_commission_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=20,
        help_text="Clinic commission for discounted/jamat patients.",
    )
    discounted_commission_updated_at = models.DateTimeField(null=True, blank=True)
    on_vacation = models.BooleanField(
        default=False,
        help_text="When true, this doctor is unavailable for new bookings at this clinic only.",
    )
    vacation_from = models.DateField(
        null=True,
        blank=True,
        help_text="Inclusive start of vacation at this clinic. Null with on_vacation means indefinite.",
    )
    vacation_until = models.DateField(
        null=True,
        blank=True,
        help_text="Inclusive end of vacation at this clinic. Null with on_vacation means indefinite.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        unique_together = ("doctor", "clinic")
        verbose_name = "doctor clinic"
        verbose_name_plural = "doctor clinics"

    def __str__(self):
        return f"{self.doctor} @ {self.clinic}"


class DoctorAvailability(models.Model):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.CASCADE,
        related_name="availabilities",
    )
    clinic = models.ForeignKey(
        Clinic,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="availabilities",
    )
    weekday = models.IntegerField(choices=Weekday.choices)
    # Null = recurring weekly window; set = override for that calendar date only.
    specific_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="When set, this row overrides weekly hours for this date only.",
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["specific_date", "weekday", "start_time"]
        verbose_name_plural = "doctor availabilities"

    def __str__(self):
        clinic = f" @ {self.clinic}" if self.clinic_id else ""
        if self.specific_date:
            day = self.specific_date.isoformat()
        else:
            day = self.get_weekday_display()
        return (
            f"{self.doctor}{clinic} — {day} "
            f"{self.start_time}-{self.end_time}"
        )
