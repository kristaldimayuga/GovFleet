"""Data layer for F-01 Vehicle Reservation Request."""

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeBoundary, RangeOperators
from django.db import models
from django.db.models import F, Func, Q


class TsTzRange(Func):
    """SQL `tstzrange(start, end, '[)')` used by the overlap exclusion constraint."""

    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


def format_display_id(prefix, pk):
    """'RES', 7 -> 'RES-007'. At least three digits; larger numbers just grow."""
    return f"{prefix}-{pk:03d}" if pk is not None else f"{prefix}-new"


class Vehicle(models.Model):
    plate_number = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100, help_text="Make/model, e.g. 'Toyota Hiace'.")
    vehicle_type = models.CharField(max_length=50, blank=True)
    capacity = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(
        default=True, help_text="Inactive vehicles cannot be reserved."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["plate_number"]

    def __str__(self):
        return f"{self.display_id} {self.plate_number} ({self.name})"

    @property
    def display_id(self):
        """Human-friendly ID, e.g. VEH-007. Display only; the key stays numeric."""
        return format_display_id("VEH", self.pk)


class Reservation(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        # Still pending when its start time came: nobody approved or rejected
        # it in time. Set by the background job (reservations/tasks.py).
        EXPIRED = "EXPIRED", "Expired"

    # Statuses that occupy the vehicle's time slot. Pending requests do NOT:
    # several people may request the same vehicle and time, and a Scheduler
    # approves one. Rejected/cancelled/completed reservations free the slot.
    BLOCKING_STATUSES = (Status.APPROVED, Status.ONGOING)
    # Statuses still "alive" (shown on the calendar).
    ACTIVE_STATUSES = (Status.PENDING, Status.APPROVED, Status.ONGOING)
    # Shown on the calendar: live requests plus finished trips (history).
    CALENDAR_STATUSES = ACTIVE_STATUSES + (Status.COMPLETED,)

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reservations"
    )
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="reservations")
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    purpose = models.TextField(max_length=500)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    # Review (approve/reject) by an Admin or Scheduler.
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_reservations",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(max_length=500, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_time"]
        indexes = [
            models.Index(fields=["vehicle", "start_time", "end_time"], name="resv_vehicle_time_idx"),
            models.Index(fields=["start_time"], name="resv_start_idx"),
            models.Index(fields=["end_time"], name="resv_end_idx"),
            models.Index(fields=["status"], name="resv_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="reservation_end_after_start",
            ),
            # Database-level guarantee against double-booking: no two
            # approved/ongoing reservations for the same vehicle may overlap.
            # Pending requests may overlap freely. Half-open ranges '[)' let
            # back-to-back bookings touch.
            ExclusionConstraint(
                name="reservation_no_overlap",
                expressions=[
                    (TsTzRange("start_time", "end_time", RangeBoundary()), RangeOperators.OVERLAPS),
                    ("vehicle", RangeOperators.EQUAL),
                ],
                condition=Q(status__in=["APPROVED", "ONGOING"]),
            ),
        ]

    def __str__(self):
        return f"{self.display_id} {self.vehicle.plate_number} {self.start_time:%Y-%m-%d %H:%M} [{self.status}]"

    @property
    def display_id(self):
        """Human-friendly ID, e.g. RES-007. Display only; the key stays numeric."""
        return format_display_id("RES", self.pk)


class VehicleRequest(models.Model):
    """A user's request that the agency add a kind of vehicle the fleet lacks.

    Only Admins review these. The Admin finds a matching vehicle and approving
    registers it as a new Vehicle linked here, so the requester can see which
    vehicle is now available to reserve.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="vehicle_requests"
    )
    vehicle_type = models.CharField(max_length=50, help_text="Kind of vehicle, e.g. 'Van' or 'Pickup truck'.")
    capacity = models.PositiveSmallIntegerField(help_text="Seats needed, including the driver.")
    reason = models.TextField(max_length=500, help_text="Why the fleet needs this vehicle.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_vehicle_requests",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(max_length=500, blank=True)
    # The vehicle that fulfils an approved request. PROTECT keeps the history:
    # retire a vehicle by deactivating it, not by deleting it.
    fulfilled_by = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fulfilled_requests",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status"], name="vreq_status_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(capacity__gte=1), name="vehicle_request_capacity_positive"),
            # An approved request always names the vehicle that fulfils it.
            models.CheckConstraint(
                condition=~Q(status="APPROVED") | Q(fulfilled_by__isnull=False),
                name="vehicle_request_approved_has_vehicle",
            ),
        ]

    def __str__(self):
        return f"{self.display_id} {self.vehicle_type} ({self.capacity} seats) [{self.status}]"

    @property
    def display_id(self):
        """Human-friendly ID, e.g. VRQ-007. Display only; the key stays numeric."""
        return format_display_id("VRQ", self.pk)


class Notification(models.Model):
    """An in-app message for a requester, shown in the bell menu: a decision on
    one of their requests (approved or rejected), a request that expired, or a
    reminder before an approved trip.

    Created in the same transaction as the change it reports, so the change
    and its notification are saved together or not at all. Each notification
    is about exactly one reservation or vehicle request.
    """

    class Kind(models.TextChoices):
        RESERVATION_APPROVED = "RESERVATION_APPROVED", "Reservation approved"
        RESERVATION_REJECTED = "RESERVATION_REJECTED", "Reservation rejected"
        VEHICLE_REQUEST_APPROVED = "VEHICLE_REQUEST_APPROVED", "Vehicle request approved"
        VEHICLE_REQUEST_REJECTED = "VEHICLE_REQUEST_REJECTED", "Vehicle request rejected"
        # Sent by the background jobs (reservations/tasks.py).
        RESERVATION_EXPIRED = "RESERVATION_EXPIRED", "Reservation expired"
        TRIP_REMINDER_24H = "TRIP_REMINDER_24H", "Trip reminder (24 hours)"
        TRIP_REMINDER_6H = "TRIP_REMINDER_6H", "Trip reminder (6 hours)"
        TRIP_REMINDER_1H = "TRIP_REMINDER_1H", "Trip reminder (1 hour)"

    # At most one of each of these per reservation, enforced by the database,
    # so a job that runs twice (retry, two workers) never sends a duplicate.
    ONCE_PER_RESERVATION_KINDS = (
        Kind.RESERVATION_EXPIRED, Kind.TRIP_REMINDER_24H, Kind.TRIP_REMINDER_6H, Kind.TRIP_REMINDER_1H,
    )

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    kind = models.CharField(max_length=30, choices=Kind.choices)
    reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, null=True, blank=True, related_name="notifications"
    )
    vehicle_request = models.ForeignKey(
        VehicleRequest, on_delete=models.CASCADE, null=True, blank=True, related_name="notifications"
    )
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["recipient", "-created_at"], name="notif_recipient_recent_idx"),
            # Unread count for the bell badge.
            models.Index(
                fields=["recipient"], condition=Q(read_at__isnull=True), name="notif_recipient_unread_idx"
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(reservation__isnull=False, vehicle_request__isnull=True)
                    | Q(reservation__isnull=True, vehicle_request__isnull=False)
                ),
                name="notification_about_exactly_one_request",
            ),
            models.UniqueConstraint(
                fields=["reservation", "kind"],
                condition=Q(
                    kind__in=[
                        "RESERVATION_EXPIRED", "TRIP_REMINDER_24H", "TRIP_REMINDER_6H", "TRIP_REMINDER_1H",
                    ]
                ),
                name="notification_once_per_reservation",
            ),
        ]

    def __str__(self):
        subject = self.reservation or self.vehicle_request
        return f"{self.get_kind_display()}: {subject.display_id if subject else '?'} → {self.recipient}"

    @property
    def is_read(self):
        return self.read_at is not None
