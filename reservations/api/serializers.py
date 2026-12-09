"""Input parsing / output shaping only. Business rules live in services/."""

from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from accounts.services.names import full_name, person_label

from ..models import Notification, Reservation, Vehicle, VehicleRequest
from ..services.report_service import format_datetime, format_duration


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ["id", "display_id", "plate_number", "name", "vehicle_type", "capacity"]


class TimeRangeSerializer(serializers.Serializer):
    start_time = serializers.DateTimeField()
    end_time = serializers.DateTimeField()

    def validate(self, attrs):
        if attrs["end_time"] <= attrs["start_time"]:
            raise serializers.ValidationError({"end_time": "End time must be after start time."})
        return attrs


class ReservationCreateSerializer(TimeRangeSerializer):
    vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all())
    purpose = serializers.CharField(max_length=500, trim_whitespace=True)


class ReservationSerializer(serializers.ModelSerializer):
    vehicle = VehicleSerializer(read_only=True)

    class Meta:
        model = Reservation
        fields = ["id", "display_id", "vehicle", "start_time", "end_time", "purpose", "status", "created_at"]


class MyReservationSerializer(ReservationSerializer):
    """A requester's own request: status, the reason if rejected, and whether
    they can still cancel it. Reviewer identity is not shown."""

    can_cancel = serializers.SerializerMethodField()

    class Meta(ReservationSerializer.Meta):
        fields = ReservationSerializer.Meta.fields + ["rejection_reason", "reviewed_at", "cancelled_at", "can_cancel"]

    def get_can_cancel(self, obj):
        return obj.status in (Reservation.Status.PENDING, Reservation.Status.APPROVED) and obj.start_time > timezone.now()


class ReviewSerializer(ReservationSerializer):
    """A request as Admins/Schedulers see it on the Requests page: who asked
    (name and email) and who reviewed it. Staff only."""

    requester = serializers.SerializerMethodField()
    requester_name = serializers.SerializerMethodField()
    reviewed_by = serializers.SerializerMethodField()
    has_approved_conflict = serializers.BooleanField(read_only=True)
    competing_pending = serializers.IntegerField(read_only=True)
    has_started = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()

    class Meta(ReservationSerializer.Meta):
        fields = ReservationSerializer.Meta.fields + [
            "requester",
            "requester_name",
            "reviewed_by",
            "reviewed_at",
            "rejection_reason",
            "cancelled_at",
            "has_approved_conflict",
            "competing_pending",
            "has_started",
            "can_review",
        ]

    def get_requester(self, obj):
        return obj.requester.email or obj.requester.get_username()

    def get_requester_name(self, obj):
        return full_name(obj.requester)

    def get_reviewed_by(self, obj):
        return person_label(obj.reviewed_by) or None

    def get_has_started(self, obj):
        return obj.start_time <= timezone.now()

    def get_can_review(self, obj):
        return obj.status == Reservation.Status.PENDING


class RejectSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)


class ReviewQuerySerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=["PENDING", "APPROVED", "REJECTED", "CANCELLED", "ALL"], required=False, default="PENDING"
    )


class ReservationReviewQuerySerializer(serializers.Serializer):
    """Requests page filter. Reservations also have the time-driven statuses
    (ongoing, completed, expired); vehicle requests don't."""

    status = serializers.ChoiceField(
        choices=["PENDING", "APPROVED", "ONGOING", "COMPLETED", "REJECTED", "CANCELLED", "EXPIRED", "ALL"],
        required=False,
        default="PENDING",
    )


class ConflictSerializer(serializers.ModelSerializer):
    """Conflict info safe to show any user: no requester or purpose."""

    class Meta:
        model = Reservation
        fields = ["start_time", "end_time", "status"]


class StaffConflictSerializer(serializers.ModelSerializer):
    """Conflict info for Admins/Schedulers: which request holds the slot."""

    requester = serializers.SerializerMethodField()
    requester_name = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = ["id", "display_id", "requester", "requester_name", "start_time", "end_time", "status"]

    def get_requester(self, obj):
        return obj.requester.email or obj.requester.get_username()

    def get_requester_name(self, obj):
        return full_name(obj.requester)


class CalendarQuerySerializer(serializers.Serializer):
    # FullCalendar sends `start` and `end` query params automatically.
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    vehicle = serializers.IntegerField(required=False, min_value=1)

    def validate(self, attrs):
        if attrs["end"] <= attrs["start"]:
            raise serializers.ValidationError({"end": "End must be after start."})
        if (attrs["end"] - attrs["start"]).days > 62:
            raise serializers.ValidationError({"end": "Calendar window cannot exceed 62 days."})
        return attrs


class AvailabilityRangeSerializer(serializers.Serializer):
    # Local dates; `end` is exclusive (same convention as FullCalendar).
    start = serializers.DateField()
    end = serializers.DateField()

    def validate(self, attrs):
        if attrs["end"] <= attrs["start"]:
            raise serializers.ValidationError({"end": "End must be after start."})
        return attrs


class DayQuerySerializer(serializers.Serializer):
    date = serializers.DateField()


# --- Vehicle requests (ask the Admins to add a vehicle to the fleet) ---------

class VehicleRequestCreateSerializer(serializers.Serializer):
    # Shape checks only; the limits are enforced by VehicleRequestService.
    vehicle_type = serializers.CharField(max_length=50, trim_whitespace=True)
    capacity = serializers.IntegerField()
    reason = serializers.CharField(max_length=500, trim_whitespace=True)


class VehicleRequestSerializer(serializers.ModelSerializer):
    """A vehicle request as its requester sees it. Reviewer identity is not shown."""

    fulfilled_by = VehicleSerializer(read_only=True)
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = VehicleRequest
        fields = [
            "id", "display_id", "vehicle_type", "capacity", "reason", "status", "created_at",
            "reviewed_at", "rejection_reason", "fulfilled_by", "cancelled_at", "can_cancel",
        ]

    def get_can_cancel(self, obj):
        return obj.status == VehicleRequest.Status.PENDING


class VehicleRequestReviewSerializer(VehicleRequestSerializer):
    """A vehicle request as Admins see it on the Vehicle requests page."""

    requester = serializers.SerializerMethodField()
    requester_name = serializers.SerializerMethodField()
    reviewed_by = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()

    class Meta(VehicleRequestSerializer.Meta):
        fields = [f for f in VehicleRequestSerializer.Meta.fields if f != "can_cancel"] + [
            "requester", "requester_name", "reviewed_by", "can_review",
        ]

    def get_requester(self, obj):
        return obj.requester.email or obj.requester.get_username()

    def get_requester_name(self, obj):
        return full_name(obj.requester)

    def get_reviewed_by(self, obj):
        return person_label(obj.reviewed_by) or None

    def get_can_review(self, obj):
        return obj.status == VehicleRequest.Status.PENDING


class VehicleRequestApproveSerializer(serializers.Serializer):
    """The new vehicle the Admin registers to fulfil the request. Shape checks
    only; the rules (unique plate, seat range) live in VehicleRequestService."""

    plate_number = serializers.CharField(max_length=20, trim_whitespace=True)
    name = serializers.CharField(max_length=100, trim_whitespace=True)
    vehicle_type = serializers.CharField(max_length=50, trim_whitespace=True)
    capacity = serializers.IntegerField()


def day_summary(day):
    """{date, total, available}: counts only, never who or when."""
    return {"date": day.day.isoformat(), "total": day.total, "available": day.available}


def to_calendar_event(reservation, viewer, *, show_details):
    """FullCalendar event object.

    Users only ever receive their own reservations. Admins/Schedulers
    (`show_details=True`) see everyone's, including requester and purpose.
    """
    is_own = reservation.requester_id == viewer.pk
    if is_own:
        who = "My reservation"
    else:
        # Only staff ever receive other people's reservations (the caller filters).
        who = person_label(reservation.requester)
    title = f"{reservation.vehicle.plate_number} — {who}"
    if reservation.status == Reservation.Status.PENDING:
        title += " (pending)"
    event = {
        "id": reservation.pk,
        "title": title,
        # Local time (Asia/Manila, +08:00), consistent with DRF's DateTimeField
        # output on the other endpoints.
        "start": timezone.localtime(reservation.start_time).isoformat(),
        "end": timezone.localtime(reservation.end_time).isoformat(),
        "classNames": [f"status-{reservation.status.lower()}"] + (["own"] if is_own else []),
        "extendedProps": {
            "kind": "reservation",
            "displayId": reservation.display_id,
            "vehicleId": reservation.vehicle_id,
            "status": reservation.status,
            "isOwn": is_own,
        },
    }
    if is_own or show_details:
        event["extendedProps"]["purpose"] = reservation.purpose
    if show_details:
        event["extendedProps"]["requester"] = reservation.requester.email
        event["extendedProps"]["requesterName"] = full_name(reservation.requester)
    return event


# --- Notifications -------------------------------------------------------------------

_NOTIFICATION_DECISIONS = {
    Notification.Kind.RESERVATION_APPROVED: "APPROVED",
    Notification.Kind.RESERVATION_REJECTED: "REJECTED",
    Notification.Kind.VEHICLE_REQUEST_APPROVED: "APPROVED",
    Notification.Kind.VEHICLE_REQUEST_REJECTED: "REJECTED",
    Notification.Kind.RESERVATION_EXPIRED: "EXPIRED",
    Notification.Kind.TRIP_REMINDER_24H: "REMINDER",
    Notification.Kind.TRIP_REMINDER_6H: "REMINDER",
    Notification.Kind.TRIP_REMINDER_1H: "REMINDER",
}


def _time_until(start, sent_at):
    """'about 6 hours' / '45 minutes': how far off the trip was when the
    reminder was sent (a trip approved late gets its reminder late)."""
    minutes = max(0, round((start - sent_at).total_seconds() / 60))
    if minutes >= 90:
        hours = round(minutes / 60)
        return f"about {hours} hours"
    if minutes >= 55:
        return "about 1 hour"
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


class NotificationSerializer(serializers.ModelSerializer):
    """One bell-menu entry, shown only to its recipient.

    `decision` is what the notification reports: APPROVED, REJECTED,
    EXPIRED, or REMINDER (a trip is coming up). `subject` describes the
    request it is about, with its current status. The reviewer's identity is
    not included, as on My requests.
    """

    decision = serializers.SerializerMethodField()
    title = serializers.SerializerMethodField()
    is_read = serializers.BooleanField(read_only=True)
    link = serializers.SerializerMethodField()
    subject = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "kind", "decision", "title", "is_read", "created_at", "link", "subject"]

    def get_decision(self, obj):
        return _NOTIFICATION_DECISIONS[obj.kind]

    def get_title(self, obj):
        decision = self.get_decision(obj)
        if decision == "REMINDER":
            r = obj.reservation
            return f"Reminder: your trip {r.display_id} starts in {_time_until(r.start_time, obj.created_at)}"
        if decision == "EXPIRED":
            return f"Your request {obj.reservation.display_id} expired before anyone reviewed it"
        verb = "approved" if decision == "APPROVED" else "rejected"
        if obj.reservation_id:
            return f"Your request {obj.reservation.display_id} was {verb}"
        return f"Your vehicle request {obj.vehicle_request.display_id} was {verb}"

    def get_link(self, obj):
        if obj.reservation_id:
            return f"{reverse('reservations:my-requests')}#{obj.reservation.display_id}"
        return f"{reverse('reservations:request-vehicle')}#{obj.vehicle_request.display_id}"

    def get_subject(self, obj):
        if obj.reservation_id:
            r = obj.reservation
            return {
                "type": "reservation",
                "display_id": r.display_id,
                "status": r.status,
                "vehicle": VehicleSerializer(r.vehicle).data,
                "start_time": serializers.DateTimeField().to_representation(r.start_time),
                "end_time": serializers.DateTimeField().to_representation(r.end_time),
                "rejection_reason": r.rejection_reason,
            }
        v = obj.vehicle_request
        return {
            "type": "vehicle_request",
            "display_id": v.display_id,
            "status": v.status,
            "vehicle_type": v.vehicle_type,
            "capacity": v.capacity,
            "fulfilled_by": VehicleSerializer(v.fulfilled_by).data if v.fulfilled_by_id else None,
            "rejection_reason": v.rejection_reason,
        }


class MarkNotificationsReadSerializer(serializers.Serializer):
    """{"ids": [1, 2]} marks those; {} or {"ids": null} marks all as read."""

    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, allow_null=True, max_length=100
    )


# --- Reports (Phase 5) ----------------------------------------------------------------

class TripTicketSerializer(serializers.ModelSerializer):
    """Everything printed on a trip ticket. Times come pre-formatted in the
    agency's time zone. `approved_by` is only filled in for Admins/
    Schedulers (context["show_reviewer"]): requesters never see who
    reviewed their request."""

    vehicle = VehicleSerializer(read_only=True)
    requester = serializers.SerializerMethodField()
    start_display = serializers.SerializerMethodField()
    end_display = serializers.SerializerMethodField()
    duration_display = serializers.SerializerMethodField()
    approved_at_display = serializers.SerializerMethodField()
    approved_by = serializers.SerializerMethodField()
    generated_at_display = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = [
            "id", "display_id", "status", "vehicle", "requester", "purpose", "start_time", "end_time",
            "start_display", "end_display", "duration_display", "approved_at_display", "approved_by",
            "generated_at_display",
        ]

    def get_requester(self, obj):
        return {"name": full_name(obj.requester), "email": obj.requester.email}

    def get_start_display(self, obj):

        return format_datetime(obj.start_time)

    def get_end_display(self, obj):

        return format_datetime(obj.end_time)

    def get_duration_display(self, obj):

        return format_duration(obj.end_time - obj.start_time)

    def get_approved_at_display(self, obj):

        return format_datetime(obj.reviewed_at) if obj.reviewed_at else ""

    def get_approved_by(self, obj):
        if not self.context.get("show_reviewer"):
            return None
        return person_label(obj.reviewed_by) or None

    def get_generated_at_display(self, obj):

        return format_datetime(timezone.now())


class UtilizationQuerySerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()
