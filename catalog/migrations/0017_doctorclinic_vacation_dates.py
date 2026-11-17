from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0016_doctorclinic_on_vacation"),
    ]

    operations = [
        migrations.AddField(
            model_name="doctorclinic",
            name="vacation_from",
            field=models.DateField(
                blank=True,
                help_text=(
                    "Inclusive start of vacation at this clinic. "
                    "Null with on_vacation means indefinite."
                ),
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="doctorclinic",
            name="vacation_until",
            field=models.DateField(
                blank=True,
                help_text=(
                    "Inclusive end of vacation at this clinic. "
                    "Null with on_vacation means indefinite."
                ),
                null=True,
            ),
        ),
    ]
