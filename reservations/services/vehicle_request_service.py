"""Business logic for vehicle requests: a user asks the Admins to add a kind
of vehicle the fleet doesn't have (e.g. a 50-seat bus). The Admin finds one
and registers it; approving creates that new vehicle and links it.

    PENDING ──approve──► APPROVED      (Admin; registers the new vehicle)
       │  └──reject───► REJECTED       (Admin; reason required)
       └──cancel───────► CANCELLED     (the requester, while still pending)

Who may call approve/reject is enforced by the HTTP layer (IsAdminRole);
cancel checks ownership here. Each command locks the request row so two
Admins acting at once can't both change it.
"""

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import Vehicle, VehicleRequest
from .exceptions import InvalidStatusTransition, ReservationNotFound, ReservationValidationError
from .notification_service import NotificationService

Status = VehicleRequest.Status
MAX_TYPE_LENGTH = 50
MAX_PLATE_LENGTH = 20
MAX_NAME_LENGTH = 100
MAX_TEXT_LENGTH = 500
MAX_CAPACITY = 60
# One person can have at most this many requests waiting at once.
MAX_OPEN_PER_USER = 5
REVIEW_FILTERS = ("PENDING", "APPROVED", "REJECTED", "CANCELLED", "ALL")
LIST_LIMIT = 200


class VehicleRequestNotFound(ReservationNotFound):
    def __init__(self, message="Vehicle request not found."):
        super().__init__(message)


class VehicleRequestService:
    # --- Commands -----------------------------------------------------------

    @classmethod
    def submit(cls, *, requester, vehicle_type, capacity, reason):
        vehicle_type = (vehicle_type or "").strip()
        reason = (reason or "").strip()
        if not vehicle_type:
            raise ReservationValidationError("Say what kind of vehicle is needed.", field="vehicle_type")
        if len(vehicle_type) > MAX_TYPE_LENGTH:
            raise ReservationValidationError(
                f"The vehicle type can be at most {MAX_TYPE_LENGTH} characters.", field="vehicle_type"
            )
        if not isinstance(capacity, int) or isinstance(capacity, bool) or not 1 <= capacity <= MAX_CAPACITY:
            raise ReservationValidationError(f"Seats must be between 1 and {MAX_CAPACITY}.", field="capacity")
        if not reason:
            raise ReservationValidationError("Please explain why the fleet needs this vehicle.", field="reason")
        if len(reason) > MAX_TEXT_LENGTH:
            raise ReservationValidationError(
                f"The reason can be at most {MAX_TEXT_LENGTH} characters.", field="reason"
            )

        with transaction.atomic():
            # Lock the requester's user row so two submits at once are
            # serialized and can't both slip under the limit.
            get_user_model().objects.select_for_update().filter(pk=requester.pk).first()
            open_count = VehicleRequest.objects.filter(requester=requester, status=Status.PENDING).count()
            if open_count >= MAX_OPEN_PER_USER:
                raise ReservationValidationError(
                    f"You already have {MAX_OPEN_PER_USER} pending vehicle requests. "
                    "Wait for a decision or cancel one first."
                )
            return VehicleRequest.objects.create(
                requester=requester, vehicle_type=vehicle_type, capacity=capacity, reason=reason
            )

    @classmethod
    def approve(cls, *, request_id, reviewer, plate_number, name, vehicle_type, capacity):
        """Register the new vehicle the Admin found and link it to the request,
        in one transaction: either both happen or neither does.

        Fewer seats than requested is allowed (the page warns the Admin first).
        """
        plate_number = " ".join((plate_number or "").split()).upper()
        name = (name or "").strip()
        vehicle_type = (vehicle_type or "").strip()
        if not plate_number:
            raise ReservationValidationError("Enter the vehicle's plate number.", field="plate_number")
        if len(plate_number) > MAX_PLATE_LENGTH:
            raise ReservationValidationError(
                f"The plate number can be at most {MAX_PLATE_LENGTH} characters.", field="plate_number"
            )
        if not name:
            raise ReservationValidationError("Enter the make and model, e.g. 'Hino RK1J'.", field="name")
        if len(name) > MAX_NAME_LENGTH:
            raise ReservationValidationError(
                f"The make and model can be at most {MAX_NAME_LENGTH} characters.", field="name"
            )
        if not vehicle_type:
            raise ReservationValidationError("Enter the vehicle type.", field="vehicle_type")
        if len(vehicle_type) > MAX_TYPE_LENGTH:
            raise ReservationValidationError(
                f"The vehicle type can be at most {MAX_TYPE_LENGTH} characters.", field="vehicle_type"
            )
        if not isinstance(capacity, int) or isinstance(capacity, bool) or not 1 <= capacity <= MAX_CAPACITY:
            raise ReservationValidationError(f"Seats must be between 1 and {MAX_CAPACITY}.", field="capacity")

        with transaction.atomic():
            vehicle_request = cls._lock(request_id)
            cls._require_pending(vehicle_request, "approved")
            if Vehicle.objects.filter(plate_number__iexact=plate_number).exists():
                raise ReservationValidationError(
                    f"A vehicle with plate number {plate_number} is already registered. "
                    "Vehicle requests are fulfilled with a newly registered vehicle.",
                    field="plate_number",
                )
            try:
                with transaction.atomic():
                    vehicle = Vehicle.objects.create(
                        plate_number=plate_number, name=name, vehicle_type=vehicle_type, capacity=capacity
                    )
            except IntegrityError as exc:
                # Another Admin registered the same plate a moment ago.
                raise ReservationValidationError(
                    f"A vehicle with plate number {plate_number} is already registered.", field="plate_number"
                ) from exc
            vehicle_request.status = Status.APPROVED
            vehicle_request.fulfilled_by = vehicle
            vehicle_request.reviewed_by = reviewer
            vehicle_request.reviewed_at = timezone.now()
            vehicle_request.rejection_reason = ""
            vehicle_request.save(
                update_fields=[
                    "status", "fulfilled_by", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at",
                ]
            )
            NotificationService.notify_vehicle_request_decided(vehicle_request)
            return vehicle_request

    @classmethod
    def reject(cls, *, request_id, reviewer, reason):
        reason = (reason or "").strip()
        if not reason:
            raise ReservationValidationError("A reason is required to reject a request.", field="reason")
        if len(reason) > MAX_TEXT_LENGTH:
            raise ReservationValidationError(
                f"The reason can be at most {MAX_TEXT_LENGTH} characters.", field="reason"
            )
        with transaction.atomic():
            vehicle_request = cls._lock(request_id)
            cls._require_pending(vehicle_request, "rejected")
            vehicle_request.status = Status.REJECTED
            vehicle_request.reviewed_by = reviewer
            vehicle_request.reviewed_at = timezone.now()
            vehicle_request.rejection_reason = reason
            vehicle_request.save(
                update_fields=["status", "reviewed_by", "reviewed_at", "rejection_reason", "updated_at"]
            )
            NotificationService.notify_vehicle_request_decided(vehicle_request)
            return vehicle_request

    @classmethod
    def cancel(cls, *, request_id, requester):
        with transaction.atomic():
            vehicle_request = cls._lock(request_id)
            if vehicle_request.requester_id != requester.pk:
                # Same answer as "doesn't exist": don't reveal others' requests.
                raise VehicleRequestNotFound()
            if vehicle_request.status != Status.PENDING:
                raise InvalidStatusTransition(
                    f"This request is {vehicle_request.get_status_display().lower()} and can't be cancelled."
                )
            vehicle_request.status = Status.CANCELLED
            vehicle_request.cancelled_at = timezone.now()
            vehicle_request.save(update_fields=["status", "cancelled_at", "updated_at"])
            return vehicle_request

    # --- Queries ------------------------------------------------------------

    @staticmethod
    def my_requests(user):
        """The user's own vehicle requests, newest first (all statuses)."""
        return (
            VehicleRequest.objects.select_related("fulfilled_by")
            .filter(requester=user)
            .order_by("-created_at")[:LIST_LIMIT]
        )

    @staticmethod
    def review_queue(status_filter="PENDING"):
        """Vehicle requests for Admins. Pending: oldest first (first come,
        first served); other filters: newest first."""
        if status_filter not in REVIEW_FILTERS:
            raise ReservationValidationError("Unknown status filter.", field="status")
        qs = VehicleRequest.objects.select_related("requester", "reviewed_by", "fulfilled_by")
        if status_filter == "PENDING":
            return qs.filter(status=Status.PENDING).order_by("created_at")[:LIST_LIMIT]
        if status_filter != "ALL":
            qs = qs.filter(status=status_filter)
        return qs.order_by("-created_at")[:LIST_LIMIT]

    @staticmethod
    def pending_count():
        return VehicleRequest.objects.filter(status=Status.PENDING).count()

    # --- Internals ----------------------------------------------------------

    @staticmethod
    def _lock(request_id):
        try:
            return VehicleRequest.objects.select_for_update().get(pk=request_id)
        except VehicleRequest.DoesNotExist:
            raise VehicleRequestNotFound()

    @staticmethod
    def _require_pending(vehicle_request, verb):
        if vehicle_request.status != Status.PENDING:
            raise InvalidStatusTransition(
                f"Only pending requests can be {verb}; this one is "
                f"{vehicle_request.get_status_display().lower()}."
            )
