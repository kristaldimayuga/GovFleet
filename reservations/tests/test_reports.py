"""Phase 5: trip tickets and the vehicle utilization report."""

from datetime import date, datetime, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from reservations.models import Reservation, Vehicle
from reservations.services import (
    InvalidStatusTransition,
    ReportService,
    ReservationNotFound,
    ReservationValidationError,
    ReservationWorkflowService,
    VehicleReservationService,
)
from reservations.services.report_service import format_datetime, format_duration

pytestmark = pytest.mark.django_db
Status = Reservation.Status
REPORT_URL = reverse("api:utilization-report")


def ticket_url(reservation):
    return reverse("api:reservation-ticket", args=[reservation.pk])


def make_request(user, vehicle, start, end, purpose="Site visit"):
    return VehicleReservationService.create_reservation(
        requester=user, vehicle_id=vehicle.pk, start_time=start, end_time=end, purpose=purpose
    )


def local(y, m, d, h=0, minute=0):
    return timezone.make_aware(datetime(y, m, d, h, minute), timezone.get_current_timezone())


def add_trip(user, vehicle, start, end, status=Status.COMPLETED):
    """A trip at any time (even past), written directly as in history."""
    return Reservation.objects.create(
        requester=user, vehicle=vehicle, start_time=start, end_time=end, purpose="Trip", status=status
    )


@pytest.fixture
def approved(user, vehicle, slot, scheduler_user):
    user.first_name, user.last_name = "Juan", "Dela Cruz"
    user.save()
    scheduler_user.first_name, scheduler_user.last_name = "Pedro", "Santos"
    scheduler_user.save()
    reservation = make_request(user, vehicle, *slot, purpose="Field inspection in Batangas")
    return ReservationWorkflowService.approve(reservation_id=reservation.pk, reviewer=scheduler_user)


# --- Formatting ---------------------------------------------------------------------

def test_formats_in_the_agency_time_zone():
    assert format_datetime(local(2026, 12, 12, 9, 5)) == "Dec 12, 2026, 9:05 AM"
    assert format_datetime(local(2026, 12, 12, 0, 0)) == "Dec 12, 2026, 12:00 AM"
    assert format_datetime(local(2026, 12, 12, 13, 30)) == "Dec 12, 2026, 1:30 PM"


@pytest.mark.parametrize("delta, text", [
    (timedelta(hours=3), "3 h"), (timedelta(minutes=45), "45 min"), (timedelta(hours=2, minutes=30), "2 h 30 min"),
])
def test_duration(delta, text):
    assert format_duration(delta) == text


# --- Trip tickets -------------------------------------------------------------------

def test_requester_gets_their_ticket_without_the_reviewer(api_client, approved):
    response = api_client.get(ticket_url(approved))
    assert response.status_code == 200
    data = response.data
    assert data["display_id"] == approved.display_id and data["status"] == "APPROVED"
    assert data["requester"] == {"name": "Juan Dela Cruz", "email": "juandelacruz@dict.gov.ph"}
    assert data["vehicle"]["plate_number"] == approved.vehicle.plate_number
    assert data["purpose"] == "Field inspection in Batangas"
    assert data["start_display"] == format_datetime(approved.start_time)
    assert data["duration_display"] == "3 h"
    assert data["approved_at_display"]
    assert data["approved_by"] is None
    assert "Pedro" not in response.content.decode() and "pedrosantos" not in response.content.decode()


@pytest.mark.parametrize("staff", ["admin_user", "scheduler_user"])
def test_staff_get_any_ticket_with_the_reviewer(request, client_for, approved, staff):
    response = client_for(request.getfixturevalue(staff)).get(ticket_url(approved))
    assert response.status_code == 200 and response.data["approved_by"] == "Pedro Santos"


def test_users_cannot_get_other_peoples_tickets(client_for, other_user, approved):
    assert client_for(other_user).get(ticket_url(approved)).status_code == 404


@pytest.mark.parametrize("status", [Status.ONGOING, Status.COMPLETED])
def test_tickets_for_ongoing_and_completed_trips(api_client, approved, status):
    Reservation.objects.filter(pk=approved.pk).update(status=status)
    assert api_client.get(ticket_url(approved)).status_code == 200


@pytest.mark.parametrize("status", [Status.PENDING, Status.REJECTED, Status.CANCELLED, Status.EXPIRED])
def test_no_tickets_unless_the_trip_is_going_ahead(api_client, approved, status):
    Reservation.objects.filter(pk=approved.pk).update(status=status)
    response = api_client.get(ticket_url(approved))
    assert response.status_code == 409 and response.data["code"] == "invalid_status"


def test_ticket_for_missing_reservation(api_client):
    assert api_client.get(reverse("api:reservation-ticket", args=[999999])).status_code == 404


def test_ticket_requires_sign_in(approved):
    assert Client().get(ticket_url(approved)).status_code in (401, 403)


def test_ticket_service_rules(user, other_user, vehicle, slot):
    pending = make_request(user, vehicle, *slot)
    with pytest.raises(InvalidStatusTransition):
        ReportService.trip_ticket(reservation_id=pending.pk, viewer=user)
    with pytest.raises(ReservationNotFound):
        ReportService.trip_ticket(reservation_id=pending.pk, viewer=other_user)


# --- Utilization report -------------------------------------------------------------

@pytest.fixture
def fleet(db):
    return [
        Vehicle.objects.create(plate_number="AAA 1111", name="Toyota Hiace", capacity=12),
        Vehicle.objects.create(plate_number="BBB 2222", name="Toyota Vios", capacity=4),
        Vehicle.objects.create(plate_number="ZZZ 9999", name="Old Van", capacity=10, is_active=False),
    ]


def test_hours_trips_and_utilization(user, fleet):
    hiace, vios, old_van = fleet
    add_trip(user, hiace, local(2026, 11, 2, 8), local(2026, 11, 2, 14))           # 6 h
    add_trip(user, hiace, local(2026, 11, 3, 8), local(2026, 11, 3, 20))           # 12 h
    add_trip(user, vios, local(2026, 11, 2, 9), local(2026, 11, 2, 12), Status.APPROVED)  # 3 h
    add_trip(user, vios, local(2026, 11, 4, 9), local(2026, 11, 4, 12), Status.CANCELLED)  # not counted
    add_trip(user, vios, local(2026, 11, 5, 9), local(2026, 11, 5, 12), Status.PENDING)    # not counted
    report = ReportService.utilization(date(2026, 11, 2), date(2026, 11, 3))  # 48 h

    rows = {r["plate_number"]: r for r in report["vehicles"]}
    assert set(rows) == {"AAA 1111", "BBB 2222"}  # inactive vehicle with no trips is left out
    assert rows["AAA 1111"] == {**rows["AAA 1111"], "trips": 2, "hours": 18.0, "utilization": 37.5}
    assert rows["BBB 2222"]["trips"] == 1 and rows["BBB 2222"]["hours"] == 3.0
    assert [r["plate_number"] for r in report["vehicles"]] == ["AAA 1111", "BBB 2222"]  # busiest first
    assert report["totals"] == {"vehicles": 2, "trips": 3, "hours": 21.0, "utilization": 21.9}
    assert report["days"] == 2 and report["has_data"] is True


def test_trips_are_clipped_to_the_period(user, fleet):
    hiace = fleet[0]
    add_trip(user, hiace, local(2026, 11, 1, 20), local(2026, 11, 2, 4))  # 4 h inside Nov 2
    report = ReportService.utilization(date(2026, 11, 2), date(2026, 11, 2))
    row = next(r for r in report["vehicles"] if r["plate_number"] == "AAA 1111")
    assert row["trips"] == 1 and row["hours"] == 4.0


def test_inactive_vehicles_with_trips_are_listed(user, fleet):
    add_trip(user, fleet[2], local(2026, 11, 2, 8), local(2026, 11, 2, 10))
    report = ReportService.utilization(date(2026, 11, 2), date(2026, 11, 2))
    old = next(r for r in report["vehicles"] if r["plate_number"] == "ZZZ 9999")
    assert old["is_active"] is False and old["trips"] == 1


def test_requests_by_status_counts_trips_starting_in_the_period(user, fleet):
    add_trip(user, fleet[0], local(2026, 11, 2, 8), local(2026, 11, 2, 10), Status.REJECTED)
    add_trip(user, fleet[0], local(2026, 11, 2, 11), local(2026, 11, 2, 12), Status.EXPIRED)
    report = ReportService.utilization(date(2026, 11, 2), date(2026, 11, 2))
    assert report["requests_by_status"]["REJECTED"] == 1 and report["requests_by_status"]["EXPIRED"] == 1
    assert report["has_data"] is False  # neither used a vehicle


def test_empty_period_reports_no_data(fleet):
    report = ReportService.utilization(date(2026, 1, 1), date(2026, 1, 31))
    assert report["has_data"] is False
    assert report["totals"]["trips"] == 0 and report["totals"]["hours"] == 0
    assert all(r["trips"] == 0 for r in report["vehicles"])


@pytest.mark.parametrize("start, end", [(date(2026, 3, 2), date(2026, 3, 1)), (date(2025, 1, 1), date(2026, 1, 2))])
def test_bad_ranges(start, end):
    with pytest.raises(ReservationValidationError):
        ReportService.utilization(start, end)


@pytest.mark.parametrize("staff", ["admin_user", "scheduler_user"])
def test_report_api_for_staff(request, client_for, fleet, staff):
    response = client_for(request.getfixturevalue(staff)).get(REPORT_URL, {"start": "2026-11-01", "end": "2026-11-30"})
    assert response.status_code == 200
    assert response.data["period_display"] == "Nov 1, 2026 – Nov 30, 2026"


def test_report_api_is_staff_only(api_client):
    assert api_client.get(REPORT_URL, {"start": "2026-11-01", "end": "2026-11-30"}).status_code == 403


@pytest.mark.parametrize("params", [{}, {"start": "2026-11-01"}, {"start": "nope", "end": "2026-11-30"},
                                    {"start": "2026-11-30", "end": "2026-11-01"}])
def test_report_api_bad_input(client_for, admin_user, params):
    assert client_for(admin_user).get(REPORT_URL, params).status_code == 400


# --- Pages --------------------------------------------------------------------------

def signed_in(user):
    client = Client()
    client.force_login(user)
    return client


def test_reports_page_is_staff_only(user, scheduler_user):
    assert signed_in(user).get(reverse("reservations:reports")).status_code == 403
    page = signed_in(scheduler_user).get(reverse("reservations:reports")).content.decode()
    assert "jspdf-4.2.1/jspdf.umd.min.js" in page and "reservations/pdf.js" in page


def test_reports_link_in_menu_for_staff_only(user, scheduler_user):
    url = reverse("reservations:reports")
    assert url not in signed_in(user).get(reverse("reservations:calendar")).content.decode()
    assert url in signed_in(scheduler_user).get(reverse("reservations:calendar")).content.decode()


def test_request_pages_load_the_pdf_library(user, scheduler_user):
    for client, name in ((signed_in(user), "reservations:my-requests"), (signed_in(scheduler_user), "reservations:review")):
        page = client.get(reverse(name)).content.decode()
        assert "jspdf.umd.min.js" in page and "data-ticket-url-template" in page


def test_vendored_jspdf_is_present():
    from django.contrib.staticfiles import finders

    path = finders.find("reservations/vendor/jspdf-4.2.1/jspdf.umd.min.js")
    assert path, "jsPDF must be served locally"
    with open(path, encoding="utf-8") as fh:
        assert "jsPDF - PDF Document creation from JavaScript" in fh.read(400)
