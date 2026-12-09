from django.core.management.base import BaseCommand

from reservations.fleet_seed import SAMPLE_FLEET, seed_sample_fleet
from reservations.models import Vehicle


class Command(BaseCommand):
    help = "Add the 20 sample fleet vehicles if any are missing (existing vehicles are left as they are)."

    def handle(self, *args, **options):
        created = seed_sample_fleet(Vehicle)
        self.stdout.write(
            self.style.SUCCESS(
                f"Added {created} vehicle(s); {len(SAMPLE_FLEET) - created} were already there. "
                f"Total vehicles: {Vehicle.objects.count()}."
            )
        )
