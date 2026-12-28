from __future__ import annotations

from django.core.management.base import BaseCommand

from appointments.models import Appointment


class Command(BaseCommand):
    help = (
        "Cancel duplicate UPCOMING appointments for the same patient and date "
        "(keeps the earliest booking)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show duplicates without changing them.",
        )

    def handle(self, *args, **options):
        qs = Appointment.objects.filter(
            status=Appointment.Status.UPCOMING
        ).order_by("patient_id", "token_date", "created_at", "id")
        seen: set[tuple[int, object]] = set()
        duplicates: list[Appointment] = []
        for appt in qs:
            key = (appt.patient_id, appt.token_date)
            if key in seen:
                duplicates.append(appt)
            else:
                seen.add(key)

        if options["dry_run"]:
            ids = [appt.id for appt in duplicates[:100]]
            self.stdout.write(
                f"[dry-run] Would cancel {len(duplicates)} duplicate booking(s). "
                f"ids={ids}"
            )
            return

        cancelled = 0
        line = (
            "Auto-cancelled: duplicate same-day booking "
            "(only one active appointment per day)."
        )
        for appt in duplicates:
            appt.status = Appointment.Status.CANCELLED
            appt.notes = f"{appt.notes}\n{line}" if appt.notes else line
            appt.save(update_fields=["status", "notes", "updated_at"])
            cancelled += 1
        self.stdout.write(
            self.style.SUCCESS(f"Cancelled {cancelled} duplicate booking(s).")
        )
