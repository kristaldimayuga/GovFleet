"""Phase 4 background jobs: automatic status changes and trip reminders."""

import threading
from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from reservations import tasks
from reservations.models import Notification, Reservation
from reservations.services import (
    InvalidStatusTransition,
    ReservationLifecycleService,
    ReservationWorkflowService,
    VehicleReservationService,
    VehicleUnavailableError,
)

pytestmark = pytest.mark.django_db
Status = Reservation.Status
Kind = Notification.Kind
Lifecycle = ReservationLifecycleService


def make_request(user, vehicle, start, end):
    return VehicleReservationService.create_reservation(
        requester=user, vehicle_id=vehicle.pk, start_time=start, end_time=end, purpose="Site visit"
    )


@pytest.fixture
def pending(user, vehicle, slot):
    return make_request(user, vehicle, *slot)


@pytest.fixture
def approved(pending, admin_user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    pending.refresh_from_db()
    Notification.objects.all().delete()  # keep only what the jobs send
    return pending


def status_of(reservation):
    reservation.refresh_from_db()
    return reservation.status


def kinds_for(reservation):
    return sorted(Notification.objects.filter(reservation=reservation).values_list("kind", flat=True))


# --- Approved -> ongoing -> completed ------------------------------------------------

def test_nothing_changes_before_the_trip(approved):
    assert Lifecycle.update_statuses(approved.start_time - timedelta(minutes=1)) == {
        "completed": 0, "started": 0, "expired": 0,
    }
    assert status_of(approved) == Status.APPROVED


def test_approved_trip_becomes_ongoing_at_its_start(approved):
    counts = Lifecycle.update_statuses(approved.start_time)
    assert counts["started"] == 1 and status_of(approved) == Status.ONGOING


def test_ongoing_trip_becomes_completed_at_its_end(approved):
    Lifecycle.update_statuses(approved.start_time)
    counts = Lifecycle.update_statuses(approved.end_time)
    assert counts["completed"] == 1 and status_of(approved) == Status.COMPLETED


def test_catch_up_after_downtime_goes_straight_to_completed(approved):
    """The worker was down for the whole trip: approved -> completed directly."""
    counts = Lifecycle.update_statuses(approved.end_time + timedelta(hours=5))
    assert counts == {"completed": 1, "started": 0, "expired": 0}
    assert status_of(approved) == Status.COMPLETED


@pytest.mark.parametrize("final", [Status.REJECTED, Status.CANCELLED])
def test_closed_requests_are_never_moved(pending, admin_user, user, final):
    if final == Status.REJECTED:
        ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="No")
    else:
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    Lifecycle.update_statuses(pending.end_time + timedelta(days=1))
    assert status_of(pending) == final


def test_running_twice_changes_nothing_more(approved):
    now = approved.start_time + timedelta(minutes=5)
    assert Lifecycle.update_statuses(now)["started"] == 1
    assert Lifecycle.update_statuses(now) == {"completed": 0, "started": 0, "expired": 0}
    assert status_of(approved) == Status.ONGOING


def test_ongoing_trip_still_holds_the_vehicle(approved, other_user, vehicle):
    """Ongoing trips are covered by the no-double-booking rule like approved ones."""
    Lifecycle.update_statuses(approved.start_time)
    with pytest.raises(VehicleUnavailableError):
        make_request(other_user, vehicle, approved.start_time + timedelta(minutes=30), approved.end_time)


def test_ongoing_trips_cannot_be_cancelled(approved, user):
    Lifecycle.update_statuses(approved.start_time)
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.cancel(reservation_id=approved.pk, requester=user)


# --- Pending -> expired --------------------------------------------------------------

def test_pending_request_expires_at_its_start_and_requester_is_told(pending, user):
    assert Lifecycle.update_statuses(pending.start_time - timedelta(seconds=1))["expired"] == 0
    counts = Lifecycle.update_statuses(pending.start_time)
    assert counts["expired"] == 1 and status_of(pending) == Status.EXPIRED
    (n,) = Notification.objects.all()
    assert n.recipient == user and n.kind == Kind.RESERVATION_EXPIRED and n.reservation == pending


def test_expiry_notification_is_sent_once(pending):
    Lifecycle.update_statuses(pending.start_time)
    Lifecycle.update_statuses(pending.start_time + timedelta(minutes=1))
    assert kinds_for(pending) == [Kind.RESERVATION_EXPIRED]


def test_expired_requests_cannot_be_approved_or_cancelled(pending, admin_user, user):
    Lifecycle.update_statuses(pending.start_time)
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)


def test_expiry_handles_more_than_one_batch(user, vehicle, slot, monkeypatch):
    from reservations.services import lifecycle_service

    monkeypatch.setattr(lifecycle_service, "BATCH_SIZE", 2)
    start, end = slot
    requests = [
        make_request(user, vehicle, start + timedelta(hours=4 * i), end + timedelta(hours=4 * i)) for i in range(5)
    ]
    assert Lifecycle.expire_stale_requests(end + timedelta(days=1)) == 5
    assert {status_of(r) for r in requests} == {Status.EXPIRED}
    assert Notification.objects.filter(kind=Kind.RESERVATION_EXPIRED).count() == 5


@pytest.mark.django_db(transaction=True)
def test_request_locked_by_a_reviewer_is_left_for_the_next_run(pending):
    """SKIP LOCKED: expiry doesn't wait on a request someone is deciding."""
    locked = threading.Event()
    release = threading.Event()

    def hold_lock():
        try:
            with transaction.atomic():
                Reservation.objects.select_for_update().get(pk=pending.pk)
                locked.set()
                release.wait(5)
        finally:
            connection.close()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert locked.wait(5)
    try:
        assert Lifecycle.expire_stale_requests(pending.start_time) == 0
    finally:
        release.set()
        holder.join()
    assert Lifecycle.expire_stale_requests(pending.start_time) == 1


# --- Trip reminders ------------------------------------------------------------------

@pytest.mark.parametrize(
    "before, expected",
    [
        (timedelta(hours=30), []),
        (timedelta(hours=24), [Kind.TRIP_REMINDER_24H]),
        (timedelta(hours=7), [Kind.TRIP_REMINDER_24H]),
        (timedelta(hours=6), [Kind.TRIP_REMINDER_6H]),
        (timedelta(hours=2), [Kind.TRIP_REMINDER_6H]),
        (timedelta(hours=1), [Kind.TRIP_REMINDER_1H]),
        (timedelta(minutes=5), [Kind.TRIP_REMINDER_1H]),
    ],
)
def test_reminder_band(approved, before, expected):
    Lifecycle.send_trip_reminders(approved.start_time - before)
    assert kinds_for(approved) == expected


def test_full_countdown_sends_24h_6h_and_1h_once_each(approved, user):
    start = approved.start_time
    for minutes_before in range(25 * 60, 0, -1):  # every minute from 25 h before
        if minutes_before % 30 == 0 or minutes_before in (24 * 60, 6 * 60, 60):
            Lifecycle.send_trip_reminders(start - timedelta(minutes=minutes_before))
    assert kinds_for(approved) == sorted([Kind.TRIP_REMINDER_24H, Kind.TRIP_REMINDER_6H, Kind.TRIP_REMINDER_1H])
    assert set(Notification.objects.values_list("recipient", flat=True)) == {user.pk}


def test_late_approval_skips_reminders_that_are_already_past(pending, admin_user):
    """Approved 3 hours ahead: the 6 h and 1 h reminders only, never "24 hours"."""
    start = pending.start_time
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    Lifecycle.send_trip_reminders(start - timedelta(hours=3))
    Lifecycle.send_trip_reminders(start - timedelta(minutes=50))
    assert kinds_for(pending) == sorted(
        [Kind.RESERVATION_APPROVED, Kind.TRIP_REMINDER_6H, Kind.TRIP_REMINDER_1H]
    )


def test_running_reminders_twice_sends_no_duplicates(approved):
    now = approved.start_time - timedelta(hours=5)
    assert Lifecycle.send_trip_reminders(now)[Kind.TRIP_REMINDER_6H] == 1
    assert Lifecycle.send_trip_reminders(now)[Kind.TRIP_REMINDER_6H] == 0
    assert kinds_for(approved) == [Kind.TRIP_REMINDER_6H]


def test_database_blocks_duplicate_reminders(approved, user):
    Notification.objects.create(recipient=user, kind=Kind.TRIP_REMINDER_1H, reservation=approved)
    with pytest.raises(IntegrityError), transaction.atomic():
        Notification.objects.create(recipient=user, kind=Kind.TRIP_REMINDER_1H, reservation=approved)


@pytest.mark.parametrize("make_state", ["pending", "cancelled", "ongoing"])
def test_no_reminders_unless_approved(pending, admin_user, user, make_state):
    if make_state == "cancelled":
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    elif make_state == "ongoing":
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
        Reservation.objects.filter(pk=pending.pk).update(status=Status.ONGOING)
    Notification.objects.all().delete()
    Lifecycle.send_trip_reminders(pending.start_time - timedelta(minutes=30))
    assert not Notification.objects.exists()


# --- Celery tasks --------------------------------------------------------------------

def test_status_task_runs_the_service(approved):
    with mock.patch("django.utils.timezone.now", return_value=approved.start_time + timedelta(minutes=1)):
        result = tasks.update_reservation_statuses.apply().get()
    assert result["started"] == 1 and status_of(approved) == Status.ONGOING


def test_reminder_task_runs_the_service(approved):
    with mock.patch("django.utils.timezone.now", return_value=approved.start_time - timedelta(minutes=30)):
        result = tasks.send_trip_reminders.apply().get()
    assert result[Kind.TRIP_REMINDER_1H] == 1


@pytest.mark.parametrize("task, method", [
    (tasks.update_reservation_statuses, "update_statuses"),
    (tasks.send_trip_reminders, "send_trip_reminders"),
])
def test_tasks_retry_database_errors(task, method):
    ok = {"completed": 0, "started": 0, "expired": 0}
    with mock.patch.object(ReservationLifecycleService, method, side_effect=[OperationalError("db restarting"), ok]) as m:
        assert task.apply().get() == ok
    assert m.call_count == 2


def test_tasks_give_up_after_max_retries():
    with mock.patch.object(ReservationLifecycleService, "update_statuses", side_effect=OperationalError("down")) as m:
        result = tasks.update_reservation_statuses.apply()
    assert result.failed()
    assert m.call_count == tasks.RETRY_OPTIONS["max_retries"] + 1


def test_beat_schedule_points_at_real_tasks():
    names = {entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()}
    assert names == {tasks.update_reservation_statuses.name, tasks.send_trip_reminders.name}
    assert all(entry["schedule"] == 60.0 for entry in settings.CELERY_BEAT_SCHEDULE.values())


def test_run_background_jobs_command(pending):
    out = StringIO()
    with mock.patch("django.utils.timezone.now", return_value=pending.start_time + timedelta(minutes=1)):
        call_command("run_background_jobs", stdout=out)
    assert "1 expired" in out.getvalue()
    assert status_of(pending) == Status.EXPIRED


# --- What users and staff see --------------------------------------------------------

def test_expired_and_reminder_notifications_in_the_bell(api_client, approved):
    sent_at = approved.start_time - timedelta(hours=6)
    Lifecycle.send_trip_reminders(sent_at)
    Notification.objects.update(created_at=sent_at)  # as if the job ran then
    results = api_client.get(reverse("api:notifications")).data["results"]
    (reminder,) = results
    assert reminder["decision"] == "REMINDER"
    assert reminder["title"] == f"Reminder: your trip {approved.display_id} starts in about 6 hours"
    assert reminder["subject"]["status"] == "APPROVED"


def test_reminder_title_uses_the_real_time_left(approved):
    from reservations.api.serializers import NotificationSerializer

    sent_at = approved.start_time - timedelta(minutes=40)
    Lifecycle.send_trip_reminders(sent_at)
    n = Notification.objects.get()
    n.created_at = sent_at
    assert NotificationSerializer(n).data["title"].endswith("starts in 40 minutes")


def test_expired_notification_title(api_client, pending):
    Lifecycle.update_statuses(pending.start_time)
    (n,) = api_client.get(reverse("api:notifications")).data["results"]
    assert n["decision"] == "EXPIRED"
    assert n["title"] == f"Your request {pending.display_id} expired before anyone reviewed it"
    assert n["subject"]["status"] == "EXPIRED"


def test_my_requests_shows_expired(api_client, pending):
    Lifecycle.update_statuses(pending.start_time)
    (mine,) = api_client.get(reverse("api:my-reservations")).data
    assert mine["status"] == "EXPIRED" and mine["can_cancel"] is False


@pytest.mark.parametrize("status_filter", ["ONGOING", "COMPLETED", "EXPIRED"])
def test_requests_page_filters_by_new_statuses(client_for, admin_user, approved, status_filter):
    target = {"ONGOING": approved.start_time, "COMPLETED": approved.end_time}.get(status_filter)
    if status_filter == "EXPIRED":
        Reservation.objects.filter(pk=approved.pk).update(status=Status.EXPIRED)
    else:
        Lifecycle.update_statuses(target)
    response = client_for(admin_user).get(reverse("api:review-queue"), {"status": status_filter})
    assert response.status_code == 200
    assert [r["display_id"] for r in response.data] == [approved.display_id]


def test_vehicle_request_filter_does_not_accept_expired(client_for, admin_user):
    response = client_for(admin_user).get(reverse("api:vehicle-request-review-queue"), {"status": "EXPIRED"})
    assert response.status_code == 400


def test_completed_trips_stay_on_the_calendar(api_client, approved):
    Lifecycle.update_statuses(approved.end_time)
    day = approved.start_time
    params = {"start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}
    (event,) = api_client.get(reverse("api:calendar-events"), params).data
    assert "status-completed" in event["classNames"]


def test_expired_requests_leave_the_calendar(api_client, pending):
    Lifecycle.update_statuses(pending.start_time)
    day = pending.start_time
    params = {"start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}
    assert api_client.get(reverse("api:calendar-events"), params).data == []


def test_now_defaults_to_the_current_time(approved):
    with mock.patch("django.utils.timezone.now", return_value=approved.start_time):
        assert Lifecycle.update_statuses()["started"] == 1
    assert timezone.now() < approved.start_time  # the patch didn't leak
