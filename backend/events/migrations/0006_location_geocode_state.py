# Generated manually for geocoding robustness improvements

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0005_visible_overridable"),
    ]

    operations = [
        migrations.AddField(
            model_name="location",
            name="geometry_status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("resolved", "Resolved"),
                    ("not_found", "Not found"),
                    ("failed", "Failed"),
                    ("source", "Source"),
                ],
                default="pending",
                help_text="Status of geocoding attempts for this location",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="location",
            name="geocode_attempts",
            field=models.PositiveSmallIntegerField(
                default=0,
                help_text="Number of geocoding attempts",
            ),
        ),
        migrations.AddField(
            model_name="location",
            name="last_geocode_attempt",
            field=models.DateTimeField(
                blank=True,
                help_text="When the last geocoding attempt happened",
                null=True,
            ),
        ),
    ]
