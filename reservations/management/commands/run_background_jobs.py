"""manage.py run_background_jobs

Run the periodic jobs once, right now, without Celery or Redis: update
reservation statuses (ongoing / completed / expired) and send due trip
reminders. Safe to run any time; it does the same as one scheduled run.
"""

from django.core.management.base import BaseCommand

from reservations.services.lifecycle_service import ReservationLifecycleService


class Command(BaseCommand):
    help = "Run the background jobs once: update reservation statuses and send due trip reminders."

    def handle(self, *args, **options):
        counts = ReservationLifecycleService.update_statuses()
        reminders = ReservationLifecycleService.send_trip_reminders()
        self.stdout.write(
            self.style.SUCCESS(
                f"Statuses: {counts['started']} started, {counts['completed']} completed, "
                f"{counts['expired']} expired. Reminders sent: {sum(reminders.values())}."
            )
        )
