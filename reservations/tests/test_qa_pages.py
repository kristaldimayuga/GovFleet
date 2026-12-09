"""QA round 1: pages, admin actions, sample fleet, display IDs, hidden Groups."""

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from reservations.fleet_seed import SAMPLE_FLEET, seed_sample_fleet
from reservations.models import Reservation, Vehicle, format_display_id
from reservations.services import VehicleReservationService

pytestmark = pytest.mark.django_db
Status = Reservation.Status


def signed_in(user):
    client = Client()
    client.force_login(user)
    return client


def request(user, vehicle, start, end):
    return VehicleReservationService.create_reservation(
        requester=user, vehicle_id=vehicle.pk, start_time=start, end_time=end, purpose="Trip"
    )


# --- Bug 05: display IDs ------------------------------------------------------------

@pytest.mark.parametrize("pk, expected", [(1, "RES-001"), (42, "RES-042"), (999, "RES-999"), (1000, "RES-1000")])
def test_display_id_format(pk, expected):
    assert format_display_id("RES", pk) == expected


def test_models_expose_display_ids(user, vehicle, slot):
    reservation = request(user, vehicle, *slot)
    assert vehicle.display_id == f"VEH-{vehicle.pk:03d}"
    assert reservation.display_id == f"RES-{reservation.pk:03d}"
    assert str(reservation).startswith(reservation.display_id)


def test_api_returns_display_ids(api_client, vehicle):
    (row,) = api_client.get(reverse("api:vehicle-list")).data
    assert row["display_id"] == vehicle.display_id


# --- Bug 02: sample fleet ------------------------------------------------------------

def test_sample_fleet_has_20_unique_vehicles():
    plates = [plate for plate, *_ in SAMPLE_FLEET]
    assert len(plates) == 20 and len(set(plates)) == 20


def test_seeding_is_idempotent_and_never_overwrites():
    assert seed_sample_fleet(Vehicle) == 20
    edited = Vehicle.objects.get(plate_number="SGA 1001")
    edited.name, edited.is_active = "Renamed by Admin", False
    edited.save()
    Vehicle.objects.get(plate_number="SGA 1020").delete()

    assert seed_sample_fleet(Vehicle) == 1  # only the deleted one comes back
    assert Vehicle.objects.count() == 20
    edited.refresh_from_db()
    assert edited.name == "Renamed by Admin" and not edited.is_active


def test_seed_vehicles_command():
    out = StringIO()
    call_command("seed_vehicles", stdout=out)
    assert "Added 20 vehicle(s)" in out.getvalue()
    call_command("seed_vehicles", stdout=out)
    assert "Added 0 vehicle(s); 20 were already there" in out.getvalue()


def test_migration_seeds_the_fleet():
    """Migration 0003 calls the same function on every real database."""
    import importlib

    migration = importlib.import_module("reservations.migrations.0003_seed_sample_fleet")

    class FakeApps:
        @staticmethod
        def get_model(app_label, model_name):
            assert (app_label, model_name) == ("reservations", "Vehicle")
            return Vehicle

    migration.add_sample_fleet(FakeApps, None)
    assert Vehicle.objects.filter(plate_number__startswith="SGA ").count() == 20


# --- Bug 01 / 03: pages and navigation -----------------------------------------------

def test_my_requests_page_for_any_user(user):
    response = signed_in(user).get(reverse("reservations:my-requests"))
    assert response.status_code == 200
    assert b"My requests" in response.content


def test_review_page_is_staff_only(user, scheduler_user, admin_user):
    assert signed_in(user).get(reverse("reservations:review")).status_code == 403
    assert signed_in(scheduler_user).get(reverse("reservations:review")).status_code == 200
    assert signed_in(admin_user).get(reverse("reservations:review")).status_code == 200


def test_pages_require_login():
    for name in ("reservations:my-requests", "reservations:review"):
        response = Client().get(reverse(name))
        assert response.status_code == 302 and reverse("login") in response["Location"]


def test_nav_shows_requests_link_and_pending_badge_to_staff_only(user, other_user, admin_user, vehicle, slot):
    request(other_user, vehicle, *slot)
    staff_page = signed_in(admin_user).get(reverse("reservations:calendar")).content.decode()
    assert reverse("reservations:review") in staff_page
    assert 'class="badge"' in staff_page and ">1</span>" in staff_page

    user_page = signed_in(user).get(reverse("reservations:calendar")).content.decode()
    assert reverse("reservations:my-requests") in user_page
    assert reverse("reservations:review") not in user_page


# --- Bug 03: Approve / Reject in the Django admin -------------------------------------

CHANGELIST = "admin:reservations_reservation_changelist"


def run_action(client, action, *reservations, **extra):
    data = {"action": action, "_selected_action": [r.pk for r in reservations], **extra}
    return client.post(reverse(CHANGELIST), data, follow=True)


def test_admin_approve_action(admin_user, user, other_user, vehicle, slot):
    first = request(user, vehicle, *slot)
    competing = request(other_user, vehicle, *slot)
    response = run_action(signed_in(admin_user), "approve_selected", first, competing)
    first.refresh_from_db()
    competing.refresh_from_db()
    assert first.status == Status.APPROVED and first.reviewed_by == admin_user
    assert competing.status == Status.PENDING  # the slot was taken by `first`
    content = response.content.decode()
    assert f"Approved {first.display_id}" in content
    assert f"{competing.display_id} was not approved" in content


def test_admin_reject_action_asks_for_a_reason(admin_user, user, vehicle, slot):
    pending = request(user, vehicle, *slot)
    client = signed_in(admin_user)

    form = run_action(client, "reject_selected", pending)
    assert b'name="reason"' in form.content
    pending.refresh_from_db()
    assert pending.status == Status.PENDING

    missing = run_action(client, "reject_selected", pending, apply="Reject", reason="  ")
    assert b"Please give a reason" in missing.content

    run_action(client, "reject_selected", pending, apply="Reject", reason="No driver available")
    pending.refresh_from_db()
    assert pending.status == Status.REJECTED and pending.rejection_reason == "No driver available"


def test_admin_cannot_edit_status_directly(admin_user, user, vehicle, slot):
    pending = request(user, vehicle, *slot)
    response = signed_in(admin_user).get(reverse("admin:reservations_reservation_change", args=[pending.pk]))
    assert response.status_code == 200
    assert b'name="status"' not in response.content


def test_admin_reservation_list_shows_ids_and_requests_link(admin_user, user, vehicle, slot):
    pending = request(user, vehicle, *slot)
    content = signed_in(admin_user).get(reverse(CHANGELIST)).content.decode()
    assert pending.display_id in content
    assert reverse("reservations:review") in content


def test_admin_vehicle_list_shows_ids(admin_user, vehicle):
    content = signed_in(admin_user).get(reverse("admin:reservations_vehicle_changelist")).content.decode()
    assert vehicle.display_id in content


# --- Suggestion: Groups hidden from the admin ------------------------------------------

def test_groups_are_not_in_the_admin(admin_user):
    from django.contrib import admin

    assert not admin.site.is_registered(Group)
    index = signed_in(admin_user).get(reverse("admin:index")).content.decode()
    assert "/admin/auth/group/" not in index


# --- Calendar: approved trip still blocks after a new pending request ------------------

def test_new_request_for_approved_slot_is_409(api_client, client_for, other_user, admin_user, vehicle, slot):
    first = request(other_user, vehicle, *slot)
    client_for(admin_user).post(reverse("api:reservation-approve", args=[first.pk]))
    start, end = slot
    response = api_client.post(
        reverse("api:reservation-create"),
        {
            "vehicle": vehicle.pk,
            "start_time": (start + timedelta(hours=1)).isoformat(),
            "end_time": (end + timedelta(hours=1)).isoformat(),
            "purpose": "Trip",
        },
        format="json",
    )
    assert response.status_code == 409


def test_admin_role_badge_is_the_admin_link(admin_user, scheduler_user):
    admin_url = reverse("admin:index")
    page = signed_in(admin_user).get(reverse("reservations:calendar")).content.decode()
    assert page.count(f'href="{admin_url}"') == 1
    assert 'class="role-badge role-admin role-link"' in page
    scheduler_page = signed_in(scheduler_user).get(reverse("reservations:calendar")).content.decode()
    assert f'href="{admin_url}"' not in scheduler_page
    assert '<span class="role-badge role-scheduler">Scheduler</span>' in scheduler_page
