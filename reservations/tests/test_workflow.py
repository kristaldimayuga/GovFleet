"""Approve / reject / cancel (QA Bugs 01, 03, 04)."""

import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from reservations.models import Reservation
from reservations.services import (
    InvalidStatusTransition,
    ReservationNotFound,
    ReservationValidationError,
    ReservationWorkflowService,
    VehicleReservationService,
    VehicleUnavailableError,
)

pytestmark = pytest.mark.django_db

Status = Reservation.Status
MINE_URL = reverse("api:my-reservations")
REVIEW_URL = reverse("api:review-queue")


def request(user, vehicle, start, end, purpose="Site visit"):
    return VehicleReservationService.create_reservation(
        requester=user, vehicle_id=vehicle.pk, start_time=start, end_time=end, purpose=purpose
    )


def url(name, reservation):
    return reverse(f"api:reservation-{name}", args=[reservation.pk])


@pytest.fixture
def pending(user, vehicle, slot):
    return request(user, vehicle, *slot)


@pytest.fixture
def competing(other_user, vehicle, slot):
    """Another person's pending request for the same vehicle, overlapping."""
    start, end = slot
    return request(other_user, vehicle, start + timedelta(hours=1), end + timedelta(hours=1))


# --- approve ------------------------------------------------------------------------

def test_approve(pending, admin_user):
    result = ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    pending.refresh_from_db()
    assert result.status == pending.status == Status.APPROVED
    assert pending.reviewed_by == admin_user and pending.reviewed_at is not None


def test_approving_one_leaves_competing_requests_pending(pending, competing, admin_user):
    """The group's choice: other overlapping requests stay pending."""
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    competing.refresh_from_db()
    assert competing.status == Status.PENDING


def test_competing_request_cannot_be_approved_after_one_is(pending, competing, admin_user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    with pytest.raises(VehicleUnavailableError) as exc:
        ReservationWorkflowService.approve(reservation_id=competing.pk, reviewer=admin_user)
    assert [c.pk for c in exc.value.conflicts] == [pending.pk]
    competing.refresh_from_db()
    assert competing.status == Status.PENDING


def test_competing_request_can_be_approved_after_the_approved_one_is_cancelled(pending, competing, admin_user, user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    ReservationWorkflowService.approve(reservation_id=competing.pk, reviewer=admin_user)
    competing.refresh_from_db()
    assert competing.status == Status.APPROVED


@pytest.mark.parametrize("status", [Status.APPROVED, Status.REJECTED, Status.CANCELLED, Status.COMPLETED])
def test_only_pending_can_be_approved(pending, admin_user, status):
    Reservation.objects.filter(pk=pending.pk).update(status=status)
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)


def test_cannot_approve_after_start_time(pending, admin_user):
    Reservation.objects.filter(pk=pending.pk).update(
        start_time=timezone.now() - timedelta(hours=1), end_time=timezone.now() + timedelta(hours=1)
    )
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)


def test_cannot_approve_on_deactivated_vehicle(pending, admin_user, vehicle):
    vehicle.is_active = False
    vehicle.save()
    with pytest.raises(VehicleUnavailableError):
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)


def test_approve_unknown_reservation(admin_user):
    with pytest.raises(ReservationNotFound):
        ReservationWorkflowService.approve(reservation_id=999999, reviewer=admin_user)


@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_of_overlapping_requests_approve_exactly_one(user, other_user, admin_user, vehicle, slot):
    """Two Schedulers clicking Approve on competing requests at the same moment."""
    start, end = slot
    ids = [
        request(user, vehicle, start, end).pk,
        request(other_user, vehicle, start + timedelta(hours=1), end + timedelta(hours=1)).pk,
    ]
    barrier = threading.Barrier(len(ids))
    outcomes, lock = [], threading.Lock()

    def attempt(reservation_id):
        try:
            barrier.wait()
            ReservationWorkflowService.approve(reservation_id=reservation_id, reviewer=admin_user)
            result = "ok"
        except VehicleUnavailableError:
            result = "conflict"
        except Exception as exc:  # surface unexpected errors in the assertion
            result = f"error: {exc!r}"
        finally:
            connection.close()
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(outcomes) == ["conflict", "ok"], outcomes
    assert Reservation.objects.filter(status=Status.APPROVED).count() == 1


# --- reject -------------------------------------------------------------------------

def test_reject_requires_a_reason(pending, admin_user):
    with pytest.raises(ReservationValidationError) as exc:
        ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="   ")
    assert exc.value.field == "reason"


def test_reject(pending, scheduler_user):
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=scheduler_user, reason="Vehicle under repair")
    pending.refresh_from_db()
    assert pending.status == Status.REJECTED
    assert pending.rejection_reason == "Vehicle under repair"
    assert pending.reviewed_by == scheduler_user


def test_rejecting_a_past_pending_request_is_allowed(pending, admin_user):
    Reservation.objects.filter(pk=pending.pk).update(
        start_time=timezone.now() - timedelta(hours=2), end_time=timezone.now() - timedelta(hours=1)
    )
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="Expired")


def test_only_pending_can_be_rejected(pending, admin_user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="Too late")


# --- cancel -------------------------------------------------------------------------

@pytest.mark.parametrize("approve_first", [False, True])
def test_requester_can_cancel_pending_or_approved(pending, user, admin_user, approve_first):
    if approve_first:
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    pending.refresh_from_db()
    assert pending.status == Status.CANCELLED and pending.cancelled_at is not None


def test_cancelling_an_approved_trip_frees_the_vehicle(pending, user, admin_user, vehicle, slot):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    assert not VehicleReservationService.check_availability(vehicle.pk, *slot)[0]
    ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    assert VehicleReservationService.check_availability(vehicle.pk, *slot)[0]


def test_cannot_cancel_someone_elses_request(pending, other_user):
    with pytest.raises(ReservationNotFound):
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=other_user)


def test_cannot_cancel_a_rejected_request(pending, user, admin_user):
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="No")
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)


def test_cannot_cancel_a_trip_that_has_started(pending, user):
    Reservation.objects.filter(pk=pending.pk).update(
        start_time=timezone.now() - timedelta(minutes=5), end_time=timezone.now() + timedelta(hours=1)
    )
    with pytest.raises(InvalidStatusTransition):
        ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)


# --- review queue -------------------------------------------------------------------

def test_review_queue_flags_what_blocks_approval(pending, competing, admin_user):
    rows = {r.pk: r for r in ReservationWorkflowService.review_queue("PENDING")}
    assert rows[pending.pk].competing_pending == 1 and not rows[pending.pk].has_approved_conflict

    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    rows = {r.pk: r for r in ReservationWorkflowService.review_queue("PENDING")}
    assert list(rows) == [competing.pk]
    assert rows[competing.pk].has_approved_conflict and rows[competing.pk].competing_pending == 0


def test_review_queue_filters(pending, competing, admin_user):
    ReservationWorkflowService.reject(reservation_id=competing.pk, reviewer=admin_user, reason="Duplicate")
    assert [r.pk for r in ReservationWorkflowService.review_queue("REJECTED")] == [competing.pk]
    assert [r.pk for r in ReservationWorkflowService.review_queue("PENDING")] == [pending.pk]
    assert {r.pk for r in ReservationWorkflowService.review_queue("ALL")} == {pending.pk, competing.pk}
    with pytest.raises(ReservationValidationError):
        ReservationWorkflowService.review_queue("BOGUS")


# --- API ----------------------------------------------------------------------------

@pytest.mark.parametrize("staff", ["admin_user", "scheduler_user"])
def test_api_approve_by_staff(request, client_for, pending, staff):
    response = client_for(request.getfixturevalue(staff)).post(url("approve", pending))
    assert response.status_code == 200
    assert response.data["status"] == "APPROVED"


@pytest.mark.parametrize("name", ["approve", "reject"])
def test_api_users_cannot_review(api_client, pending, name):
    response = api_client.post(url(name, pending), {"reason": "x"}, format="json")
    assert response.status_code == 403
    pending.refresh_from_db()
    assert pending.status == Status.PENDING


def test_api_approve_conflict_is_409_with_details_for_staff(client_for, admin_user, pending, competing):
    client = client_for(admin_user)
    client.post(url("approve", pending))
    response = client.post(url("approve", competing))
    assert response.status_code == 409
    assert response.data["code"] == "vehicle_unavailable"
    assert response.data["conflicts"][0]["display_id"] == pending.display_id
    assert response.data["conflicts"][0]["requester"] == pending.requester.email


def test_api_approve_twice_is_409_invalid_status(client_for, admin_user, pending):
    client = client_for(admin_user)
    client.post(url("approve", pending))
    response = client.post(url("approve", pending))
    assert response.status_code == 409 and response.data["code"] == "invalid_status"


def test_api_approve_unknown_is_404(client_for, admin_user):
    assert client_for(admin_user).post(reverse("api:reservation-approve", args=[999999])).status_code == 404


def test_api_reject_without_reason_is_400(client_for, admin_user, pending):
    response = client_for(admin_user).post(url("reject", pending), {}, format="json")
    assert response.status_code == 400 and "reason" in response.data


def test_api_reject(client_for, admin_user, pending):
    response = client_for(admin_user).post(url("reject", pending), {"reason": "Vehicle under repair"}, format="json")
    assert response.status_code == 200
    assert response.data["status"] == "REJECTED"
    assert response.data["rejection_reason"] == "Vehicle under repair"


def test_api_cancel_own(api_client, pending):
    response = api_client.post(url("cancel", pending))
    assert response.status_code == 200 and response.data["status"] == "CANCELLED"


def test_api_cancel_someone_elses_is_404(client_for, other_user, pending):
    assert client_for(other_user).post(url("cancel", pending)).status_code == 404


def test_api_my_requests_shows_only_mine_with_status_and_reason(api_client, client_for, admin_user, pending, competing):
    client_for(admin_user).post(url("reject", pending), {"reason": "Vehicle under repair"}, format="json")
    response = api_client.get(MINE_URL)
    assert response.status_code == 200
    (mine,) = response.data
    assert mine["display_id"] == pending.display_id
    assert mine["status"] == "REJECTED"
    assert mine["rejection_reason"] == "Vehicle under repair"
    assert mine["can_cancel"] is False
    body = response.content.decode()
    assert competing.requester.email not in body and admin_user.email not in body


def test_api_my_requests_can_cancel_flag(api_client, pending):
    (mine,) = api_client.get(MINE_URL).data
    assert mine["can_cancel"] is True


def test_api_review_queue_is_staff_only(api_client, client_for, scheduler_user, pending):
    assert api_client.get(REVIEW_URL).status_code == 403
    response = client_for(scheduler_user).get(REVIEW_URL)
    assert response.status_code == 200
    (row,) = response.data
    assert row["requester"] == pending.requester.email
    assert row["can_review"] is True and row["has_started"] is False


def test_api_review_queue_rejects_unknown_filter(client_for, admin_user):
    assert client_for(admin_user).get(REVIEW_URL, {"status": "BOGUS"}).status_code == 400


def test_api_review_requires_login(pending):
    from rest_framework.test import APIClient

    assert APIClient().get(REVIEW_URL).status_code == 401
    assert APIClient().post(url("approve", pending)).status_code == 401


# --- calendar shows pending requests ------------------------------------------------

def test_calendar_shows_pending_requests_marked_pending(api_client, pending, slot):
    params = {"start": (slot[0] - timedelta(days=1)).isoformat(), "end": (slot[1] + timedelta(days=1)).isoformat()}
    (event,) = api_client.get(reverse("api:calendar-events"), params).data
    assert event["title"].endswith("(pending)")
    assert event["extendedProps"]["displayId"] == pending.display_id


# --- Admins/Schedulers confirm their own bookings directly --------------------------

CREATE_URL = reverse("api:reservation-create")


def booking(vehicle, start, end, purpose="Inspection"):
    return {"vehicle": vehicle.pk, "start_time": start.isoformat(), "end_time": end.isoformat(), "purpose": purpose}


@pytest.mark.parametrize("staff", ["admin_user", "scheduler_user"])
def test_staff_bookings_are_approved_right_away(request, client_for, vehicle, slot, staff):
    booker = request.getfixturevalue(staff)
    response = client_for(booker).post(CREATE_URL, booking(vehicle, *slot), format="json")
    assert response.status_code == 201 and response.data["status"] == "APPROVED"
    reservation = Reservation.objects.get(pk=response.data["id"])
    assert reservation.requester == booker and reservation.reviewed_by == booker
    assert not reservation.notifications.exists()  # nobody to tell: they booked it themselves


def test_user_bookings_still_wait_for_review(api_client, vehicle, slot):
    response = api_client.post(CREATE_URL, booking(vehicle, *slot), format="json")
    assert response.status_code == 201 and response.data["status"] == "PENDING"


def test_staff_booking_on_an_approved_slot_creates_nothing(client_for, scheduler_user, admin_user, vehicle, slot):
    client_for(admin_user).post(CREATE_URL, booking(vehicle, *slot), format="json")
    response = client_for(scheduler_user).post(CREATE_URL, booking(vehicle, *slot), format="json")
    assert response.status_code == 409
    assert Reservation.objects.count() == 1


def test_staff_booking_leaves_competing_user_requests_pending(client_for, admin_user, pending, vehicle, slot):
    response = client_for(admin_user).post(CREATE_URL, booking(vehicle, *slot), format="json")
    assert response.status_code == 201 and response.data["status"] == "APPROVED"
    pending.refresh_from_db()
    assert pending.status == Status.PENDING  # can't be approved now; reviewed on the Requests page


def test_create_confirmed_rolls_back_if_approval_fails(admin_user, vehicle, slot, monkeypatch):
    def refuse(**kwargs):
        raise VehicleUnavailableError("taken")

    monkeypatch.setattr(ReservationWorkflowService, "approve", refuse)
    with pytest.raises(VehicleUnavailableError):
        ReservationWorkflowService.create_confirmed(
            booker=admin_user, vehicle_id=vehicle.pk, start_time=slot[0], end_time=slot[1], purpose="x"
        )
    assert not Reservation.objects.exists()


def test_calendar_page_button_and_confirmation_by_role(user, scheduler_user):
    from django.test import Client

    def page(u):
        c = Client()
        c.force_login(u)
        return c.get(reverse("reservations:calendar")).content.decode()

    staff_page, user_page = page(scheduler_user), page(user)
    assert "Confirm Reservation" in staff_page and 'id="confirm-dialog"' in staff_page
    assert "Submit request" not in staff_page
    assert "Submit request" in user_page
    assert "Confirm Reservation" not in user_page and "confirm-dialog" not in user_page


# --- Names: staff see requesters, requesters never see reviewers ------------------------

@pytest.fixture
def named(user, scheduler_user):
    user.first_name, user.last_name = "Juan", "Dela Cruz"
    user.save()
    scheduler_user.first_name, scheduler_user.last_name = "Pedro", "Santos"
    scheduler_user.save()
    return user, scheduler_user


def test_staff_see_requester_names(client_for, named, pending, scheduler_user):
    (row,) = client_for(scheduler_user).get(REVIEW_URL).data
    assert row["requester_name"] == "Juan Dela Cruz" and row["requester"] == "juandelacruz@dict.gov.ph"


def test_requester_name_is_blank_until_set(client_for, pending, scheduler_user):
    (row,) = client_for(scheduler_user).get(REVIEW_URL).data
    assert row["requester_name"] == ""


def test_staff_conflicts_and_calendar_show_requester_names(client_for, named, pending, admin_user, scheduler_user, vehicle, slot):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    other = client_for(scheduler_user).post(CREATE_URL, booking(vehicle, *slot), format="json")
    assert other.status_code == 409 and other.data["conflicts"]
    start, end = slot
    params = {"start": (start - timedelta(days=1)).isoformat(), "end": (end + timedelta(days=1)).isoformat()}
    (event,) = client_for(scheduler_user).get(reverse("api:calendar-events"), params).data
    assert event["extendedProps"]["requesterName"] == "Juan Dela Cruz"
    assert "Juan Dela Cruz" in event["title"]


def test_requesters_never_see_the_reviewers_name(api_client, named, pending, scheduler_user, vehicle, slot):
    """Approved or rejected by Pedro Santos: nothing the user receives names him."""
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=scheduler_user, reason="Vehicle in use")
    start, end = slot
    later = request(named[0], vehicle, end, end + timedelta(hours=2))
    ReservationWorkflowService.approve(reservation_id=later.pk, reviewer=scheduler_user)
    params = {"start": (start - timedelta(days=1)).isoformat(), "end": (end + timedelta(days=1)).isoformat()}
    responses = [
        api_client.get(MINE_URL),
        api_client.get(reverse("api:notifications")),
        api_client.get(reverse("api:calendar-events"), params),
    ]
    for response in responses:
        body = response.content.decode()
        assert response.status_code == 200
        assert "Pedro" not in body and "Santos" not in body and "pedrosantos" not in body
