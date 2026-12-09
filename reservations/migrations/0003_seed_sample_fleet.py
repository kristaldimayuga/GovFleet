# Adds the 20-vehicle sample fleet to every database (QA Bug 02).

from django.db import migrations

from reservations.fleet_seed import seed_sample_fleet


def add_sample_fleet(apps, schema_editor):
    seed_sample_fleet(apps.get_model("reservations", "Vehicle"))


class Migration(migrations.Migration):

    dependencies = [
        ("reservations", "0002_review_fields_and_pending_overlap"),
    ]

    operations = [
        # Reverse is a no-op: the vehicles may already have reservations.
        migrations.RunPython(add_sample_fleet, migrations.RunPython.noop),
    ]
