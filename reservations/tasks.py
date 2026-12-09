"""Celery tasks: the periodic background jobs (Phase 4).

Scheduled every minute by `celery beat` (see CELERY_BEAT_SCHEDULE in
settings). Each job is idempotent (see services/lifecycle_service.py), so a
retry or an overlapping run never moves a booking twice or sends a duplicate.

Database errors (e.g. PostgreSQL restarting) are retried with exponential
backoff and jitter, up to 5 times; each failure is logged. Anything still
missed is caught up by the next scheduled run.
"""

import logging

from celery import shared_task
from django.db import DatabaseError

from .services.lifecycle_service import ReservationLifecycleService

logger = logging.getLogger("govfleet.jobs")

RETRY_OPTIONS = {
    "autoretry_for": (DatabaseError,),
    "retry_backoff": 5,  # 5 s, 10 s, 20 s, ... between attempts
    "retry_backoff_max": 120,
    "retry_jitter": True,
    "max_retries": 5,
}


def _log_failure(task_name, exc, retries):
    logger.warning("%s failed (attempt %d): %s", task_name, retries + 1, exc)


@shared_task(bind=True, **RETRY_OPTIONS)
def update_reservation_statuses(self):
    """Approved -> ongoing -> completed, and pending past its start -> expired."""
    try:
        counts = ReservationLifecycleService.update_statuses()
    except DatabaseError as exc:
        _log_failure(self.name, exc, self.request.retries)
        raise
    if any(counts.values()):
        logger.info(
            "Reservation statuses updated: %(started)d started, %(completed)d completed, %(expired)d expired",
            counts,
        )
    return counts


@shared_task(bind=True, **RETRY_OPTIONS)
def send_trip_reminders(self):
    """In-app reminders 24 h, 6 h and 1 h before each approved trip."""
    try:
        sent = ReservationLifecycleService.send_trip_reminders()
    except DatabaseError as exc:
        _log_failure(self.name, exc, self.request.retries)
        raise
    if any(sent.values()):
        logger.info("Trip reminders sent: %s", sent)
    return sent
