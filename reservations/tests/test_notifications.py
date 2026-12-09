"""In-app notifications: requesters hear when their requests are approved or rejected."""

from unittest import mock

import pytest
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from reservations.models import Notification
from reservations.services import (
    ReservationWorkflowService,
    VehicleRequestService,
    VehicleReservationService,
    VehicleUnavailableError,
)

pytestmark = pytest.mark.django_db
Kind = Notification.Kind

LIST_URL = reverse("api:notifications")
READ_URL = reverse("api:notifications-read")
CHANGELIST = "admin:reservations_reservation_changelist"


def make_request(user, vehicle, start, end):
    return VehicleReservationService.create_reservation(
        requester=user, vehicle_id=vehicle.pk, start_time=start, end_time=end, purpose="Site visit"
    )


def make_vehicle_request(user):
    return VehicleRequestService.submit(requester=user, vehicle_type="Bus", capacity=50, reason="Seminar transport")


def approve_vehicle_request(item, reviewer, plate="NBC 5050"):
    return VehicleRequestService.approve(
        request_id=item.pk, reviewer=reviewer, plate_number=plate, name="Hino RK1J", vehicle_type="Bus", capacity=50
    )


@pytest.fixture
def pending(user, vehicle, slot):
    return make_request(user, vehicle, *slot)


# --- Created by decisions -----------------------------------------------------------

def test_approving_a_reservation_notifies_the_requester(pending, scheduler_user, user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=scheduler_user)
    (n,) = Notification.objects.all()
    assert n.recipient == user and n.kind == Kind.RESERVATION_APPROVED
    assert n.reservation == pending and n.vehicle_request is None and not n.is_read


def test_rejecting_a_reservation_notifies_the_requester(pending, admin_user, user):
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="Under repair")
    (n,) = Notification.objects.all()
    assert n.recipient == user and n.kind == Kind.RESERVATION_REJECTED


def test_cancelling_your_own_request_sends_nothing(pending, user):
    ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    assert not Notification.objects.exists()


def test_new_requests_send_nothing(pending):
    assert not Notification.objects.exists()


def test_reviewing_your_own_request_sends_nothing(scheduler_user, vehicle, slot):
    own = make_request(scheduler_user, vehicle, *slot)
    ReservationWorkflowService.approve(reservation_id=own.pk, reviewer=scheduler_user)
    assert not Notification.objects.exists()


def test_failed_approval_sends_nothing(pending, other_user, vehicle, slot, admin_user):
    competing = make_request(other_user, vehicle, *slot)
    ReservationWorkflowService.approve(reservation_id=competing.pk, reviewer=admin_user)
    with pytest.raises(VehicleUnavailableError):
        ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    assert list(Notification.objects.values_list("recipient", flat=True)) == [other_user.pk]


def test_notification_rolls_back_with_the_decision(pending, admin_user):
    """Decision and notification are saved together or not at all."""
    with mock.patch.object(Notification.objects, "create", side_effect=IntegrityError("boom")):
        with pytest.raises(IntegrityError):
            ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    pending.refresh_from_db()
    assert pending.status == "PENDING"
    assert not Notification.objects.exists()


def test_admin_page_actions_notify_too(pending, admin_user, user):
    client = Client()
    client.force_login(admin_user)
    client.post(reverse(CHANGELIST), {"action": "approve_selected", "_selected_action": [pending.pk]}, follow=True)
    assert Notification.objects.get().kind == Kind.RESERVATION_APPROVED


def test_vehicle_request_decisions_notify_the_requester(user, other_user, admin_user):
    approved = make_vehicle_request(user)
    rejected = make_vehicle_request(other_user)
    approve_vehicle_request(approved, admin_user)
    VehicleRequestService.reject(request_id=rejected.pk, reviewer=admin_user, reason="No budget this year")
    kinds = dict(Notification.objects.values_list("recipient", "kind"))
    assert kinds == {user.pk: Kind.VEHICLE_REQUEST_APPROVED, other_user.pk: Kind.VEHICLE_REQUEST_REJECTED}


def test_database_requires_exactly_one_subject(user, pending):
    with pytest.raises(IntegrityError), transaction.atomic():
        Notification.objects.create(recipient=user, kind=Kind.RESERVATION_APPROVED)
    item = make_vehicle_request(user)
    with pytest.raises(IntegrityError), transaction.atomic():
        Notification.objects.create(
            recipient=user, kind=Kind.RESERVATION_APPROVED, reservation=pending, vehicle_request=item
        )


# --- API: list ----------------------------------------------------------------------

def test_list_requires_sign_in(pending):
    assert Client().get(LIST_URL).status_code in (401, 403)


def test_list_shows_reservation_details_and_reason(api_client, pending, admin_user):
    ReservationWorkflowService.reject(reservation_id=pending.pk, reviewer=admin_user, reason="Under repair")
    response = api_client.get(LIST_URL)
    assert response.status_code == 200
    assert response.data["unread"] == 1
    (n,) = response.data["results"]
    assert n["decision"] == "REJECTED" and n["is_read"] is False
    assert n["title"] == f"Your request {pending.display_id} was rejected"
    assert n["link"] == f"{reverse('reservations:my-requests')}#{pending.display_id}"
    subject = n["subject"]
    assert subject["type"] == "reservation" and subject["display_id"] == pending.display_id
    assert subject["vehicle"]["plate_number"] == pending.vehicle.plate_number
    assert subject["rejection_reason"] == "Under repair"
    assert "reviewed_by" not in n and "reviewed_by" not in subject  # reviewer stays private


def test_list_shows_the_vehicle_that_fulfilled_a_vehicle_request(api_client, user, admin_user):
    item = make_vehicle_request(user)
    approve_vehicle_request(item, admin_user, plate="NBC 7070")
    (n,) = api_client.get(LIST_URL).data["results"]
    assert n["decision"] == "APPROVED"
    assert n["link"] == f"{reverse('reservations:request-vehicle')}#{item.display_id}"
    assert n["subject"]["type"] == "vehicle_request"
    assert n["subject"]["fulfilled_by"]["plate_number"] == "NBC 7070"


def test_list_reports_the_current_status_when_it_changed(api_client, pending, user, admin_user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    ReservationWorkflowService.cancel(reservation_id=pending.pk, requester=user)
    (n,) = api_client.get(LIST_URL).data["results"]
    assert n["decision"] == "APPROVED" and n["subject"]["status"] == "CANCELLED"


def test_users_only_see_their_own(client_for, user, other_user, vehicle, slot, admin_user):
    mine = make_request(user, vehicle, *slot)
    theirs = make_request(other_user, vehicle, *slot)
    ReservationWorkflowService.reject(reservation_id=mine.pk, reviewer=admin_user, reason="x")
    ReservationWorkflowService.reject(reservation_id=theirs.pk, reviewer=admin_user, reason="y")
    data = client_for(other_user).get(LIST_URL).data
    assert data["unread"] == 1
    assert [n["subject"]["display_id"] for n in data["results"]] == [theirs.display_id]


def test_list_is_newest_first_and_limited(api_client, user, pending):
    from reservations.services.notification_service import LIST_LIMIT

    Notification.objects.bulk_create(
        Notification(recipient=user, kind=Kind.RESERVATION_REJECTED, reservation=pending)
        for _ in range(LIST_LIMIT + 5)
    )
    data = api_client.get(LIST_URL).data
    assert len(data["results"]) == LIST_LIMIT
    assert data["unread"] == LIST_LIMIT + 5
    ids = [n["id"] for n in data["results"]]
    assert ids == sorted(ids, reverse=True)


# --- API: mark as read --------------------------------------------------------------

@pytest.fixture
def two_notifications(user, vehicle, slot, admin_user):
    start, end = slot
    first = make_request(user, vehicle, start, end)
    second = make_request(user, vehicle, end, end + (end - start))
    ReservationWorkflowService.reject(reservation_id=first.pk, reviewer=admin_user, reason="x")
    ReservationWorkflowService.approve(reservation_id=second.pk, reviewer=admin_user)
    return list(Notification.objects.order_by("pk"))


def test_mark_some_as_read(api_client, two_notifications):
    first, second = two_notifications
    response = api_client.post(READ_URL, {"ids": [first.pk]}, format="json")
    assert response.status_code == 200 and response.data == {"marked": 1, "unread": 1}
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.is_read and not second.is_read


def test_mark_all_as_read(api_client, two_notifications):
    response = api_client.post(READ_URL, {}, format="json")
    assert response.data == {"marked": 2, "unread": 0}
    assert api_client.get(LIST_URL).data["unread"] == 0


def test_marking_again_changes_nothing(api_client, two_notifications):
    api_client.post(READ_URL, {}, format="json")
    first = Notification.objects.order_by("pk").first()
    read_at = first.read_at
    assert api_client.post(READ_URL, {}, format="json").data == {"marked": 0, "unread": 0}
    first.refresh_from_db()
    assert first.read_at == read_at


def test_cannot_mark_someone_elses(client_for, other_user, two_notifications):
    response = client_for(other_user).post(READ_URL, {"ids": [n.pk for n in two_notifications]}, format="json")
    assert response.status_code == 200 and response.data == {"marked": 0, "unread": 0}
    assert Notification.objects.filter(read_at__isnull=True).count() == 2


@pytest.mark.parametrize("payload", [{"ids": "all"}, {"ids": [0]}, {"ids": ["x"]}, {"ids": list(range(1, 102))}])
def test_mark_read_rejects_bad_input(api_client, payload):
    assert api_client.post(READ_URL, payload, format="json").status_code == 400


def test_mark_read_requires_sign_in():
    assert Client().post(READ_URL, {}, content_type="application/json").status_code in (401, 403)


# --- Pages --------------------------------------------------------------------------

def test_bell_shows_unread_count_on_every_page(user, pending, admin_user):
    ReservationWorkflowService.approve(reservation_id=pending.pk, reviewer=admin_user)
    client = Client()
    client.force_login(user)
    for name in ("reservations:calendar", "reservations:my-requests", "reservations:request-vehicle"):
        content = client.get(reverse(name)).content.decode()
        assert 'id="notifications-toggle"' in content
        assert 'aria-label="Notifications, 1 unread"' in content
        assert "reservations/notifications.js" in content


def test_bell_badge_is_hidden_with_nothing_unread(user):
    client = Client()
    client.force_login(user)
    content = client.get(reverse("reservations:my-requests")).content.decode()
    assert 'id="notifications-count" hidden' in content


def test_no_bell_when_signed_out():
    content = Client().get(reverse("login")).content.decode()
    assert "notifications-toggle" not in content
