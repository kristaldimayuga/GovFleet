"""Business logic for reviewing reservation requests (QA Bugs 01, 03, 04).

    PENDING ──approve──► APPROVED      (Admin/Scheduler; slot must be free)
       │  └──reject───► REJECTED       (Admin/Scheduler; reason required)
       └──────┴─cancel─► CANCELLED     (the requester; before the trip starts)

Several PENDING requests may overlap. Approving one does not touch the
others: they stay pending, and approving any of them is refused (409)
until the approved one is cancelled. Who may call approve/reject is
enforced by the HTTP layer (IsStaffRole); cancel checks ownership here.

Concurrency: approve locks the vehicle row first (the same lock
create_reservation takes) and then the reservation, so two approvals of
overlapping requests are serialized and exactly one wins. The PostgreSQL
exclusion constraint is the final guard.
"""

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from ..models import Reservation, Vehicle
from .exceptions import (
    InvalidStatusTransition,
    ReservationNotFound,
    ReservationValidationError,
    VehicleUnavailableError,
)
from .notification_service import NotificationService
from .reservation_service import OVERLAP_CONSTRAINT, VehicleReservationService, _violated_constraint

Status = Reservation.Status
MAX_REASON_LENGTH = 500
CANCELLABLE_STATUSES = (Status.PENDING, Status.APPROVED)
REVIEW_FILTERS = ("PENDING", "APPROVED", "ONGOING", "COMPLETED", "REJECTED", "CANCELLED", "EXPIRED", "ALL")
LIST_LIMIT = 200


class ReservationWorkflowService:
    # --- Commands -----------------------------------------------------------

    @classmethod
    def create_confirmed(cls, *, booker, vehicle_id, start_time, end_time, purpose):
        """An Admin or Scheduler books a vehicle directly: create the
        reservation and approve it in one transaction, so it is either a
        confirmed (approved) trip or nothing at all. The same rules apply as
        for any request plus approval (time range, vehicle free, no clash).
        Who may call this is enforced by the HTTP layer.
        """
        with transaction.atomic():
            reservation = VehicleReservationService.create_reservation(
                requester=booker, vehicle_id=vehicle_id, start_time=start_time, end_time=end_time, purpose=purpose
            )
            return cls.approve(reservation_id=reservation.pk, reviewer=booker)

    @classmethod
    def approve(cls, *, reservation_id, reviewer):
        with transaction.atomic():
            reservation = cls._lock(reservation_id)
            if reservation.status != Status.PENDING:
                raise InvalidStatusTransition(
                    f"Only pending requests can be approved; this one is {reservation.get_status_display().lower()}."
                )
            if reservation.start_time <= timezone.now():
                raise InvalidStatusTransition("This request's start time has passed. Reject it instead.")
            if not reservation.vehicle.is_active:
                raise VehicleUnavailableError("This vehicle has been deactivated and can't be approved.")

            conflicts = list(
                VehicleReservationService.find_conflicts(
                    reservation.vehicle_id, reservation.start_time, reservation.end_time, exclude_id=reservation.pk
                )
            )
            if conflicts:
                raise VehicleUnavailableError(
                    "This vehicle is already approved for another request at this time.", conflicts
                )

            reservation.status = Status.APPROVED
            reservation.reviewed_by = reviewer
            reservation.reviewed_at = timezone.now()
            reservation.rejection_reason = ""
            try:
                with transaction.atomic():
                    reservation.save(
                        update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"]
                    )
            except IntegrityError as exc:
                if _violated_constraint(exc) == OVERLAP_CONSTRAINT:
                    raise VehicleUnavailableError(
                        "This vehicle is already approved for another request at this time."
                    ) from exc
                raise
            NotificationService.notify_reservation_decided(reservation)
            return reservation

    @classmethod
    def reject(cls, *, reservation_id, reviewer, reason):
        reason = (reason or "").strip()
        if not reason:
            raise ReservationValidationError("A reason is required to reject a request.", field="reason")
        if len(reason) > MAX_REASON_LENGTH:
            raise ReservationValidationError(
                f"The reason can be at most {MAX_REASON_LENGTH} characters.", field="reason"
            )
        with transaction.atomic():
            reservation = cls._lock(reservation_id)
            if reservation.status != Status.PENDING:
                raise InvalidStatusTransition(
                    f"Only pending requests can be rejected; this one is {reservation.get_status_display().lower()}."
                )
            reservation.status = Status.REJECTED
            reservation.reviewed_by = reviewer
            reservation.reviewed_at = timezone.now()
            reservation.rejection_reason = reason
            reservation.save(update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"])
            NotificationService.notify_reservation_decided(reservation)
            return reservation

    @classmethod
    def cancel(cls, *, reservation_id, requester):
        with transaction.atomic():
            reservation = cls._lock(reservation_id)
            if reservation.requester_id != requester.pk:
                # Same answer as "doesn't exist": don't reveal others' requests.
                raise ReservationNotFound()
            if reservation.status not in CANCELLABLE_STATUSES:
                raise InvalidStatusTransition(
                    f"This request is {reservation.get_status_display().lower()} and can't be cancelled."
                )
            if reservation.start_time <= timezone.now():
                raise InvalidStatusTransition("Trips that have already started can't be cancelled.")
            reservation.status = Status.CANCELLED
            reservation.cancelled_at = timezone.now()
            reservation.save(update_fields=["status", "cancelled_at", "updated_at"])
            return reservation

    # --- Queries ------------------------------------------------------------

    @staticmethod
    def my_reservations(user):
        """The user's own requests, newest first (all statuses)."""
        return (
            Reservation.objects.select_related("vehicle")
            .filter(requester=user)
            .order_by("-created_at")[:LIST_LIMIT]
        )

    @staticmethod
    def review_queue(status_filter="PENDING"):
        """Requests for Admins/Schedulers, annotated with what blocks approval.

        has_approved_conflict: the vehicle is already approved for an
            overlapping trip, so this one can't be approved now.
        competing_pending: other pending requests for the same vehicle and
            overlapping time (only one of them can be approved).
        """
        if status_filter not in REVIEW_FILTERS:
            raise ReservationValidationError("Unknown status filter.", field="status")

        overlapping = (
            Reservation.objects.filter(
                vehicle=OuterRef("vehicle"),
                start_time__lt=OuterRef("end_time"),
                end_time__gt=OuterRef("start_time"),
            )
            .exclude(pk=OuterRef("pk"))
            .order_by()
        )
        competing = (
            overlapping.filter(status=Status.PENDING)
            .values("vehicle")
            .annotate(n=Count("pk"))
            .values("n")[:1]
        )
        qs = Reservation.objects.select_related("vehicle", "requester", "reviewed_by").annotate(
            has_approved_conflict=Exists(overlapping.filter(status__in=Reservation.BLOCKING_STATUSES)),
            competing_pending=Coalesce(Subquery(competing, output_field=IntegerField()), Value(0)),
        )
        if status_filter == "PENDING":
            # Soonest trip first: that's the one to decide on first.
            return qs.filter(status=Status.PENDING).order_by("start_time")[:LIST_LIMIT]
        if status_filter != "ALL":
            qs = qs.filter(status=status_filter)
        return qs.order_by("-start_time")[:LIST_LIMIT]

    @staticmethod
    def pending_count():
        return Reservation.objects.filter(status=Status.PENDING).count()

    # --- Internals ----------------------------------------------------------

    @staticmethod
    def _lock(reservation_id):
        """Lock the vehicle row, then the reservation row (same order as
        create_reservation, so the two never deadlock)."""
        vehicle_id = (
            Reservation.objects.filter(pk=reservation_id).values_list("vehicle_id", flat=True).first()
        )
        if vehicle_id is None:
            raise ReservationNotFound()
        Vehicle.objects.select_for_update().filter(pk=vehicle_id).first()
        try:
            return Reservation.objects.select_for_update().select_related("vehicle").get(pk=reservation_id)
        except Reservation.DoesNotExist:
            raise ReservationNotFound()
