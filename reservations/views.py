"""Presentation-layer page views (HTML only; data comes from the JSON API)."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

from accounts.models import Role
from accounts.services.account_service import is_staff_role, role_of

from .services import VehicleReservationService


@login_required
@ensure_csrf_cookie
def calendar_page(request):
    context = {
        # The calendar mirrors the server's booking horizon from this one
        # value, so the UI and the business rule cannot drift apart.
        "max_advance_seconds": int(VehicleReservationService.MAX_ADVANCE.total_seconds()),
        # Only changes what the page shows; the API enforces visibility.
        "role": role_of(request.user),
        "sees_all": is_staff_role(request.user),
    }
    return render(request, "reservations/calendar.html", context)


@login_required
@ensure_csrf_cookie
def my_requests_page(request):
    """Every signed-in user: their own requests, status, and Cancel."""
    return render(request, "reservations/my_requests.html")


@login_required
@ensure_csrf_cookie
def review_page(request):
    """Admins and Schedulers: approve or reject requests."""
    if not is_staff_role(request.user):
        raise PermissionDenied
    return render(request, "reservations/review.html")


@login_required
@ensure_csrf_cookie
def vehicle_request_page(request):
    """Every signed-in user: ask the Admins to add a vehicle, and see their requests."""
    return render(request, "reservations/vehicle_request.html")


@login_required
@ensure_csrf_cookie
def vehicle_request_review_page(request):
    """Admins only: approve (link a vehicle) or reject vehicle requests."""
    if role_of(request.user) != Role.ADMIN:
        raise PermissionDenied
    return render(request, "reservations/vehicle_request_review.html")


@login_required
@ensure_csrf_cookie
def reports_page(request):
    """Admins and Schedulers: vehicle utilization report (PDF)."""
    if not is_staff_role(request.user):
        raise PermissionDenied
    return render(request, "reservations/reports.html")
