from django.db import migrations, models


def backfill_mr_numbers(apps, schema_editor):
    PatientProfile = apps.get_model("patients", "PatientProfile")
    # Assign in stable id order so existing rows get predictable MR-000001…
    n = 0
    for patient in PatientProfile.objects.order_by("id").iterator():
        if patient.mr_number:
            # Keep existing; bump counter past any numeric suffix we see
            try:
                if str(patient.mr_number).startswith("MR-"):
                    n = max(n, int(str(patient.mr_number).split("-", 1)[1]))
            except (TypeError, ValueError):
                pass
            continue
        n += 1
        width = max(6, len(str(n)))
        patient.mr_number = f"MR-{n:0{width}d}"
        patient.save(update_fields=["mr_number"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("patients", "0005_symptomcheck"),
    ]

    operations = [
        migrations.AddField(
            model_name="patientprofile",
            name="mr_number",
            field=models.CharField(
                blank=True,
                db_index=True,
                help_text="Platform-wide Medical Record number (e.g. MR-000001).",
                max_length=32,
                null=True,
                unique=True,
            ),
        ),
        migrations.RunPython(backfill_mr_numbers, noop_reverse),
        migrations.AlterField(
            model_name="patientprofile",
            name="mr_number",
            field=models.CharField(
                db_index=True,
                help_text="Platform-wide Medical Record number (e.g. MR-000001).",
                max_length=32,
                unique=True,
            ),
        ),
    ]
