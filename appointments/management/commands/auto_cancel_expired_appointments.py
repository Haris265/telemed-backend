from __future__ import annotations

from django.core.management.base import BaseCommand

from appointments.models import Appointment
from appointments.services import (
    auto_cancel_expired_appointments,
    pakistan_today,
)


class Command(BaseCommand):
    help = "Auto-cancel UPCOMING appointments whose date has passed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show how many appointments would be cancelled without changing them.",
        )

    def handle(self, *args, **options):
        if options["dry_run"]:
            cutoff = pakistan_today()
            qs = Appointment.objects.filter(
                status=Appointment.Status.UPCOMING,
                token_date__lt=cutoff,
            ).order_by("token_date", "token_number", "id")
            count = qs.count()
            sample_ids = list(qs.values_list("id", flat=True)[:50])
            self.stdout.write(
                f"[dry-run] Would auto-cancel {count} appointment(s). "
                f"ids={sample_ids}"
            )
            return

        count = auto_cancel_expired_appointments()
        self.stdout.write(
            self.style.SUCCESS(f"Auto-cancelled {count} expired appointment(s).")
        )
