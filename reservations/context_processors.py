"""Values every page template can use (navigation)."""

import logging

from django.db import DatabaseError
from django.utils.functional import SimpleLazyObject

from accounts.services.account_service import is_staff_role

logger = logging.getLogger("govfleet")


def navigation(request):
    """`can_review`, and `pending_review_count` for the Requests badge.

    Both are lazy: nothing touches the database unless a template uses them,
    and a database error just hides the badge (the 503 handling elsewhere
    deals with the outage itself).
    """

    def can_review():
        try:
            return is_staff_role(request.user)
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

    return {"can_review": SimpleLazyObject(can_review), "pending_review_count": SimpleLazyObject(pending_count)}
