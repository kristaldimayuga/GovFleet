"""Vehicle requests: a user asks the Admins to add a kind of vehicle to the fleet."""

import pytest
from django.contrib.admin.sites import site as admin_site
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from rest_framework.throttling import ScopedRateThrottle

from reservations.models import Vehicle, VehicleRequest
from reservations.services import (
    InvalidStatusTransition,
    ReservationValidationError,
    VehicleRequestNotFound,
    VehicleRequestService,
)
from reservations.services.vehicle_request_service import MAX_OPEN_PER_USER

pytestmark = pytest.mark.django_db
Status = VehicleRequest.Status

CREATE_URL = reverse("api:vehicle-request-create")
MINE_URL = reverse("api:my-vehicle-requests")
REVIEW_URL = reverse("api:vehicle-request-review-queue")


def submit(user, vehicle_type="Van", capacity=15, reason="Field team of 14 needs one vehicle."):
    return VehicleRequestService.submit(requester=user, vehicle_type=vehicle_type, capacity=capacity, reason=reason)


def url(name, item):
    return reverse(f"api:vehicle-request-{name}", args=[item.pk])


def signed_in(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def pending(user):
    return submit(user)


BUS = {"plate_number": "nbc  1234", "name": "Hino RK1J", "vehicle_type": "Bus", "capacity": 50}


def approve(item, reviewer, **overrides):
    return VehicleRequestService.approve(request_id=item.pk, reviewer=reviewer, **{**BUS, **overrides})


# --- submit -------------------------------------------------------------------------

def test_submit_creates_a_pending_request(user):
    item = submit(user, vehicle_type="  Van  ", reason="  Weekly field trips.  ")
    assert item.status == Status.PENDING
    assert item.requester == user
    assert (item.vehicle_type, item.capacity, item.reason) == ("Van", 15, "Weekly field trips.")
    assert item.display_id == f"VRQ-{item.pk:03d}"


@pytest.mark.parametrize(
    "kwargs, field",
    [
        ({"vehicle_type": "   "}, "vehicle_type"),
        ({"vehicle_type": "x" * 51}, "vehicle_type"),
        ({"capacity": 0}, "capacity"),
        ({"capacity": 61}, "capacity"),
        ({"capacity": True}, "capacity"),
        ({"reason": ""}, "reason"),
        ({"reason": "x" * 501}, "reason"),
    ],
)
def test_submit_validation(user, kwargs, field):
    with pytest.raises(ReservationValidationError) as exc:
        submit(user, **kwargs)
    assert exc.value.field == field
    assert not VehicleRequest.objects.exists()


def test_open_request_limit_per_user(user, other_user):
    for _ in range(MAX_OPEN_PER_USER):
        submit(user)
    with pytest.raises(ReservationValidationError):
        submit(user)
    # Another user has their own limit, and cancelling frees a place.
    submit(other_user)
    VehicleRequestService.cancel(request_id=VehicleRequest.objects.filter(requester=user).first().pk, requester=user)
    submit(user)


# --- approve ------------------------------------------------------------------------

def test_approve_registers_a_new_vehicle_and_links_it(user, admin_user):
    pending = submit(user, vehicle_type="Bus", capacity=50)
    before = Vehicle.objects.count()

    result = approve(pending, admin_user)

    pending.refresh_from_db()
    assert result.status == pending.status == Status.APPROVED
    assert Vehicle.objects.count() == before + 1
    bus = pending.fulfilled_by
    # Plate is tidied: spaces collapsed, upper case.
    assert (bus.plate_number, bus.name, bus.vehicle_type, bus.capacity) == ("NBC 1234", "Hino RK1J", "Bus", 50)
    assert bus.is_active  # reservable straight away
    assert pending.reviewed_by == admin_user and pending.reviewed_at is not None


def test_approve_refuses_a_plate_already_in_the_fleet(pending, admin_user):
    Vehicle.objects.create(plate_number="NBC 1234", name="Old bus", capacity=40)
    with pytest.raises(ReservationValidationError) as exc:
        approve(pending, admin_user, plate_number="nbc 1234")
    assert exc.value.field == "plate_number"
    pending.refresh_from_db()
    assert pending.status == Status.PENDING and pending.fulfilled_by is None
    assert Vehicle.objects.count() == 1  # nothing new saved


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"plate_number": "  "}, "plate_number"),
        ({"plate_number": "X" * 21}, "plate_number"),
        ({"name": ""}, "name"),
        ({"name": "x" * 101}, "name"),
        ({"vehicle_type": " "}, "vehicle_type"),
        ({"capacity": 0}, "capacity"),
        ({"capacity": 61}, "capacity"),
    ],
)
def test_approve_validates_the_new_vehicle(pending, admin_user, overrides, field):
    with pytest.raises(ReservationValidationError) as exc:
        approve(pending, admin_user, **overrides)
    assert exc.value.field == field
    pending.refresh_from_db()
    assert pending.status == Status.PENDING
    assert not Vehicle.objects.exists()


def test_approve_allows_fewer_seats_than_requested(user, admin_user):
    """Group decision: the page warns, but the Admin may still register it."""
    pending = submit(user, vehicle_type="Bus", capacity=50)
    approve(pending, admin_user, capacity=45)
    pending.refresh_from_db()
    assert pending.status == Status.APPROVED and pending.fulfilled_by.capacity == 45


def test_only_pending_requests_can_be_reviewed(pending, admin_user):
    VehicleRequestService.reject(request_id=pending.pk, reviewer=admin_user, reason="Budget")
    with pytest.raises(InvalidStatusTransition):
        approve(pending, admin_user)
    with pytest.raises(InvalidStatusTransition):
        VehicleRequestService.reject(request_id=pending.pk, reviewer=admin_user, reason="Again")
    assert not Vehicle.objects.exists()  # no vehicle registered for a closed request


def test_approve_unknown_request(admin_user):
    with pytest.raises(VehicleRequestNotFound):
        VehicleRequestService.approve(request_id=999999, reviewer=admin_user, **BUS)
    assert not Vehicle.objects.exists()


def test_database_requires_a_vehicle_on_approved_requests(pending):
    pending.status = Status.APPROVED
    with pytest.raises(IntegrityError), transaction.atomic():
        pending.save()


def test_vehicle_that_fulfilled_a_request_cannot_be_deleted(pending, admin_user):
    from django.db.models import ProtectedError

    bus = approve(pending, admin_user).fulfilled_by
    with pytest.raises(ProtectedError):
        bus.delete()


# --- reject / cancel ----------------------------------------------------------------

def test_reject_needs_a_reason(pending, admin_user):
    with pytest.raises(ReservationValidationError) as exc:
        VehicleRequestService.reject(request_id=pending.pk, reviewer=admin_user, reason="  ")
    assert exc.value.field == "reason"
    item = VehicleRequestService.reject(request_id=pending.pk, reviewer=admin_user, reason=" No budget this year. ")
    assert item.status == Status.REJECTED and item.rejection_reason == "No budget this year."


def test_requester_can_cancel_while_pending(pending, user):
    item = VehicleRequestService.cancel(request_id=pending.pk, requester=user)
    assert item.status == Status.CANCELLED and item.cancelled_at is not None
    with pytest.raises(InvalidStatusTransition):
        VehicleRequestService.cancel(request_id=pending.pk, requester=user)


def test_others_cannot_cancel(pending, other_user):
    with pytest.raises(VehicleRequestNotFound):
        VehicleRequestService.cancel(request_id=pending.pk, requester=other_user)


def test_approved_requests_cannot_be_cancelled(pending, user, admin_user):
    approve(pending, admin_user)
    with pytest.raises(InvalidStatusTransition):
        VehicleRequestService.cancel(request_id=pending.pk, requester=user)


# --- queries ------------------------------------------------------------------------

def test_review_queue_filters(user, other_user, admin_user):
    first, second = submit(user), submit(other_user)
    VehicleRequestService.reject(request_id=second.pk, reviewer=admin_user, reason="No")
    assert [r.pk for r in VehicleRequestService.review_queue("PENDING")] == [first.pk]
    assert [r.pk for r in VehicleRequestService.review_queue("REJECTED")] == [second.pk]
    assert {r.pk for r in VehicleRequestService.review_queue("ALL")} == {first.pk, second.pk}
    assert VehicleRequestService.pending_count() == 1
    with pytest.raises(ReservationValidationError):
        VehicleRequestService.review_queue("BOGUS")


def test_my_requests_only_lists_own(user, other_user):
    mine = submit(user)
    submit(other_user)
    assert [r.pk for r in VehicleRequestService.my_requests(user)] == [mine.pk]


# --- API ----------------------------------------------------------------------------

def test_api_submit_and_list_mine(api_client, client_for, other_user):
    response = api_client.post(CREATE_URL, {"vehicle_type": "Bus", "capacity": 30, "reason": "Seminars"}, format="json")
    assert response.status_code == 201
    assert response.data["status"] == "PENDING" and response.data["can_cancel"] is True
    assert response.data["display_id"].startswith("VRQ-")
    assert "reviewed_by" not in response.data

    (row,) = api_client.get(MINE_URL).data
    assert row["vehicle_type"] == "Bus"
    assert client_for(other_user).get(MINE_URL).data == []


def test_api_submit_validation(api_client):
    response = api_client.post(CREATE_URL, {"vehicle_type": "Bus", "capacity": 0, "reason": "x"}, format="json")
    assert response.status_code == 400 and "capacity" in response.data
    response = api_client.post(CREATE_URL, {"vehicle_type": "Bus"}, format="json")
    assert response.status_code == 400


def test_api_requires_authentication():
    assert Client().get(MINE_URL).status_code in (401, 403)


@pytest.mark.parametrize("who", ["user", "scheduler_user"])
def test_api_review_is_admin_only(request, client_for, pending, who):
    client = client_for(request.getfixturevalue(who))
    assert client.get(REVIEW_URL).status_code == 403
    assert client.post(url("approve", pending), BUS, format="json").status_code == 403
    assert client.post(url("reject", pending), {"reason": "No"}, format="json").status_code == 403
    pending.refresh_from_db()
    assert pending.status == Status.PENDING
    assert not Vehicle.objects.exists()


def test_api_admin_reviews(client_for, admin_user, user):
    client = client_for(admin_user)
    first, second = submit(user, vehicle_type="Bus", capacity=50), submit(user)
    (listed_first, listed_second) = client.get(REVIEW_URL).data
    assert listed_first["requester"] == user.email and listed_first["can_review"] is True

    approved = client.post(url("approve", first), BUS, format="json")
    assert approved.status_code == 200
    assert approved.data["fulfilled_by"]["plate_number"] == "NBC 1234"
    assert approved.data["fulfilled_by"]["capacity"] == 50
    assert approved.data["reviewed_by"] == admin_user.email
    # The new bus is in the fleet and reservable.
    plates = [v["plate_number"] for v in client_for(user).get(reverse("api:vehicle-list")).data]
    assert "NBC 1234" in plates

    assert client.post(url("approve", first), {**BUS, "plate_number": "NBC 9999"}, format="json").status_code == 409
    duplicate = client.post(url("approve", second), BUS, format="json")
    assert duplicate.status_code == 400 and "plate_number" in duplicate.data
    assert client.post(url("approve", second), {"plate_number": "ABC 1"}, format="json").status_code == 400
    assert client.post(url("reject", second), {"reason": ""}, format="json").status_code == 400
    rejected = client.post(url("reject", second), {"reason": "Duplicate"}, format="json")
    assert rejected.status_code == 200 and rejected.data["status"] == "REJECTED"

    # The requester sees the outcome but not who reviewed it.
    rows = {r["id"]: r for r in client_for(user).get(MINE_URL).data}
    assert rows[first.pk]["fulfilled_by"]["plate_number"] == "NBC 1234"
    assert rows[second.pk]["rejection_reason"] == "Duplicate"
    assert "reviewed_by" not in rows[first.pk]


def test_api_unknown_request_is_404(client_for, admin_user):
    response = client_for(admin_user).post(reverse("api:vehicle-request-approve", args=[999999]), BUS, format="json")
    assert response.status_code == 404


def test_api_cancel(api_client, client_for, other_user, pending):
    assert client_for(other_user).post(url("cancel", pending), {}, format="json").status_code == 404
    response = api_client.post(url("cancel", pending), {}, format="json")
    assert response.status_code == 200 and response.data["status"] == "CANCELLED"
    assert api_client.post(url("cancel", pending), {}, format="json").status_code == 409


def test_api_submit_is_throttled_per_user(api_client, client_for, other_user, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"vehicle_request_create": "2/min"})
    body = {"vehicle_type": "Van", "capacity": 10, "reason": "Trips"}
    assert api_client.post(CREATE_URL, body, format="json").status_code == 201
    assert api_client.post(CREATE_URL, body, format="json").status_code == 201
    assert api_client.post(CREATE_URL, body, format="json").status_code == 429
    assert client_for(other_user).post(CREATE_URL, body, format="json").status_code == 201


# --- pages, navigation, admin -------------------------------------------------------

def test_request_page_for_any_user(user):
    response = signed_in(user).get(reverse("reservations:request-vehicle"))
    assert response.status_code == 200
    assert b"Request a vehicle" in response.content
    # Users don't get the Admin review link.
    assert reverse("reservations:vehicle-requests").encode() not in response.content


@pytest.mark.parametrize("who, expected", [("user", 403), ("scheduler_user", 403), ("admin_user", 200)])
def test_review_page_is_admin_only(request, who, expected):
    response = signed_in(request.getfixturevalue(who)).get(reverse("reservations:vehicle-requests"))
    assert response.status_code == expected


def test_admin_nav_shows_pending_badge(admin_user, user):
    submit(user)
    submit(user)
    response = signed_in(admin_user).get(reverse("reservations:request-vehicle"))
    assert b'title="Pending vehicle requests">2<' in response.content


def test_pages_require_sign_in():
    response = Client().get(reverse("reservations:request-vehicle"))
    assert response.status_code == 302


def test_admin_site_is_read_only(admin_user, pending):
    model_admin = admin_site._registry[VehicleRequest]
    request = type("R", (), {"user": admin_user})()
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_delete_permission(request, pending)
    assert "status" in model_admin.readonly_fields
    response = signed_in(admin_user).get(reverse("admin:reservations_vehiclerequest_changelist"))
    assert response.status_code == 200 and pending.display_id.encode() in response.content
