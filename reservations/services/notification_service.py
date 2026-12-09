"""In-app notifications: tell requesters when their requests are decided.

    reservation approved / rejected      -> the reservation's requester
    vehicle request approved / rejected  -> the vehicle request's requester

The workflow services call notify_* inside the transaction that records the
decision, so the decision and its notification commit (or roll back)
together. Cancelling your own request sends nothing: you already know.

Visibility: every query is filtered by recipient, so a user can only ever
list or mark their own notifications.
"""

from django.db.models import Q
from django.utils import timezone

from ..models import Notification, Reservation, VehicleRequest

Kind = Notification.Kind
# How many notifications the bell menu shows (newest first).
LIST_LIMIT = 20
# Most IDs accepted in one "mark as read" call.
MAX_MARK_IDS = 100

_RESERVATION_KINDS = {
    Reservation.Status.APPROVED: Kind.RESERVATION_APPROVED,
    Reservation.Status.REJECTED: Kind.RESERVATION_REJECTED,
}
_VEHICLE_REQUEST_KINDS = {
    VehicleRequest.Status.APPROVED: Kind.VEHICLE_REQUEST_APPROVED,
    VehicleRequest.Status.REJECTED: Kind.VEHICLE_REQUEST_REJECTED,
}


class NotificationService:
    # --- Creation (called by the workflow services) -------------------------

    @staticmethod
    def notify_reservation_decided(reservation):
        """Notify the requester that their reservation was approved or rejected."""
        kind = _RESERVATION_KINDS.get(reservation.status)
        if kind is None or reservation.reviewed_by_id == reservation.requester_id:
            # Not a decision, or a Scheduler/Admin deciding their own request.
            return None
        return Notification.objects.create(
            recipient_id=reservation.requester_id, kind=kind, reservation=reservation
        )

    @staticmethod
    def notify_vehicle_request_decided(vehicle_request):
        """Notify the requester that their vehicle request was approved or rejected."""
        kind = _VEHICLE_REQUEST_KINDS.get(vehicle_request.status)
        if kind is None or vehicle_request.reviewed_by_id == vehicle_request.requester_id:
            return None
        return Notification.objects.create(
            recipient_id=vehicle_request.requester_id, kind=kind, vehicle_request=vehicle_request
        )

    # --- Queries ------------------------------------------------------------

    @staticmethod
    def recent(user, limit=LIST_LIMIT):
        """The user's newest notifications, read and unread."""
        return (
            Notification.objects.filter(recipient=user)
            .select_related("reservation__vehicle", "vehicle_request__fulfilled_by")
            .order_by("-created_at", "-pk")[:limit]
        )

    @staticmethod
    def unread_count(user):
        return Notification.objects.filter(recipient=user, read_at__isnull=True).count()

    # --- Commands -----------------------------------------------------------

    @staticmethod
    def mark_read(user, ids=None):
        """Mark the user's notifications as read: the given IDs, or all of them.

        IDs that don't exist or belong to someone else are ignored, so the
        answer never reveals whether another user's notification exists.
        Returns how many were newly marked.
        """
        qs = Notification.objects.filter(recipient=user, read_at__isnull=True)
        if ids is not None:
            qs = qs.filter(Q(pk__in=list(ids)[:MAX_MARK_IDS]))
        return qs.update(read_at=timezone.now())
