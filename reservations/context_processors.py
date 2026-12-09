"""Values every page template can use (navigation)."""

import logging

from django.db import DatabaseError
from django.utils.functional import SimpleLazyObject

from accounts.models import Role
from accounts.services.account_service import is_staff_role, role_of

logger = logging.getLogger("govfleet")


def navigation(request):
    """`can_review` / `pending_review_count` for the Requests badge, and
    `is_admin` / `pending_vehicle_request_count` for the Vehicle requests badge.

    All are lazy: nothing touches the database unless a template uses them,
    and a database error just hides the badge (the 503 handling elsewhere
    deals with the outage itself).
    """

    def can_review():
        try:
            return is_staff_role(request.user)
        except DatabaseError:
            return False

    def is_admin():
        try:
            return role_of(request.user) == Role.ADMIN
        except DatabaseError:
            return False

    def pending_count():
        if not can_review():
            return 0
        from .services import ReservationWorkflowService

        try:
            return ReservationWorkflowService.pending_count()
        except DatabaseError:
            logger.warning("Could not count pending requests for the navigation badge.")
            return 0

    def pending_vehicle_request_count():
        if not is_admin():
            return 0
        from .services import VehicleRequestService

        try:
            return VehicleRequestService.pending_count()
        except DatabaseError:
            logger.warning("Could not count pending vehicle requests for the navigation badge.")
            return 0

    return {
        "can_review": SimpleLazyObject(can_review),
        "pending_review_count": SimpleLazyObject(pending_count),
        "is_admin": SimpleLazyObject(is_admin),
        "pending_vehicle_request_count": SimpleLazyObject(pending_vehicle_request_count),
    }
