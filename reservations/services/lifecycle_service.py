"""Time-driven changes, run every minute by the background jobs (Phase 4).

    APPROVED ──start time──► ONGOING ──end time──► COMPLETED
    PENDING  ──start time──► EXPIRED   (nobody decided in time; requester notified)

    Reminders before an approved trip: 24 h, 6 h and 1 h ahead.

Every operation is safe to run twice (a retry, two workers, a late run):

* Status changes are conditional UPDATEs (`WHERE status = ...`), so a row
  already moved is simply skipped. PostgreSQL re-checks the condition on
  rows another transaction changed meanwhile (e.g. a request cancelled or
  approved at the same moment).
* Expiry and reminder notifications are protected by the unique constraint
  `notification_once_per_reservation`, so each is sent at most once.

`now` is a parameter so tests (and a catch-up after downtime) can use any
time. A worker that was down catches up on its next run: a trip whose end
has already passed goes straight to COMPLETED.
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..models import Notification, Reservation

logger = logging.getLogger("govfleet.jobs")

Status = Reservation.Status
Kind = Notification.Kind

# Largest window first. A trip gets the reminder for the band its start
# time falls in: (6 h, 24 h] -> 24 h, (1 h, 6 h] -> 6 h, (0, 1 h] -> 1 h.
# So a trip approved 3 hours ahead gets the 6 h and 1 h reminders only,
# never a stale "24 hours" one.
REMINDER_WINDOWS = (
    (Kind.TRIP_REMINDER_24H, timedelta(hours=24)),
    (Kind.TRIP_REMINDER_6H, timedelta(hours=6)),
    (Kind.TRIP_REMINDER_1H, timedelta(hours=1)),
)
# Rows handled per transaction, so one run never holds locks for long.
BATCH_SIZE = 500


class ReservationLifecycleService:
    @classmethod
    def update_statuses(cls, now=None):
        """Move every reservation whose time has come. Returns counts."""
        now = now or timezone.now()
        return {
            "completed": cls.complete_finished_trips(now),
            "started": cls.start_due_trips(now),
            "expired": cls.expire_stale_requests(now),
        }

    @staticmethod
    def complete_finished_trips(now):
        """APPROVED or ONGOING trips whose end time has passed -> COMPLETED."""
        return Reservation.objects.filter(
            status__in=(Status.APPROVED, Status.ONGOING), end_time__lte=now
        ).update(status=Status.COMPLETED, updated_at=now)

    @staticmethod
    def start_due_trips(now):
        """APPROVED trips that have started and not yet ended -> ONGOING."""
        return Reservation.objects.filter(
            status=Status.APPROVED, start_time__lte=now, end_time__gt=now
        ).update(status=Status.ONGOING, updated_at=now)

    @staticmethod
    def expire_stale_requests(now):
        """PENDING requests whose start time has passed -> EXPIRED, and tell
        each requester. Status and notification commit together."""
        total = 0
        while True:
            with transaction.atomic():
                # SKIP LOCKED: a request someone is approving/cancelling right
                # now is left for the next run instead of waiting on it.
                batch = list(
                    Reservation.objects.select_for_update(skip_locked=True)
                    .filter(status=Status.PENDING, start_time__lte=now)
                    .order_by("pk")
                    .values_list("pk", "requester_id")[:BATCH_SIZE]
                )
                if not batch:
                    return total
                Reservation.objects.filter(pk__in=[pk for pk, _ in batch], status=Status.PENDING).update(
                    status=Status.EXPIRED, updated_at=now
                )
                Notification.objects.bulk_create(
                    [
                        Notification(recipient_id=requester_id, kind=Kind.RESERVATION_EXPIRED, reservation_id=pk)
                        for pk, requester_id in batch
                    ],
                    ignore_conflicts=True,
                )
                total += len(batch)
            if len(batch) < BATCH_SIZE:
                return total

    @staticmethod
    def send_trip_reminders(now=None):
        """Remind requesters of approved trips 24 h, 6 h and 1 h ahead.
        Returns how many reminders were due in each band."""
        now = now or timezone.now()
        sent = {}
        for i, (kind, window) in enumerate(REMINDER_WINDOWS):
            lower = REMINDER_WINDOWS[i + 1][1] if i + 1 < len(REMINDER_WINDOWS) else timedelta(0)
            due = list(
                Reservation.objects.filter(
                    status=Status.APPROVED,
                    start_time__gt=now + lower,
                    start_time__lte=now + window,
                )
                .exclude(notifications__kind=kind)
                .values_list("pk", "requester_id")
            )
            # ignore_conflicts + the unique constraint: a reminder another run
            # just sent is skipped rather than duplicated.
            Notification.objects.bulk_create(
                [Notification(recipient_id=requester_id, kind=kind, reservation_id=pk) for pk, requester_id in due],
                ignore_conflicts=True,
            )
            sent[kind.value] = len(due)
        return sent
