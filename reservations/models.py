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

    # Statuses that occupy the vehicle's time slot. Pending requests do NOT:
    # several people may request the same vehicle and time, and a Scheduler
    # approves one. Rejected/cancelled/completed reservations free the slot.
    BLOCKING_STATUSES = (Status.APPROVED, Status.ONGOING)
    # Statuses still "alive" (shown on the calendar).
    ACTIVE_STATUSES = (Status.PENDING, Status.APPROVED, Status.ONGOING)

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
