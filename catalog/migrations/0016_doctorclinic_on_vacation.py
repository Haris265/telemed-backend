from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0015_clinic_package_order_by_created"),
    ]

    operations = [
        migrations.AddField(
            model_name="doctorclinic",
            name="on_vacation",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "When true, this doctor is unavailable for new bookings "
                    "at this clinic only."
                ),
            ),
        ),
    ]
