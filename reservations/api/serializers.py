"""Input parsing / output shaping only. Business rules live in services/."""

from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from ..models import Notification, Reservation, Vehicle, VehicleRequest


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
    """A request as Admins/Schedulers see it on the Requests page."""

    requester = serializers.SerializerMethodField()
    reviewed_by = serializers.SerializerMethodField()
    has_approved_conflict = serializers.BooleanField(read_only=True)
    competing_pending = serializers.IntegerField(read_only=True)
    has_started = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()

    class Meta(ReservationSerializer.Meta):
        fields = ReservationSerializer.Meta.fields + [
            "requester",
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

    def get_reviewed_by(self, obj):
        return obj.reviewed_by.email if obj.reviewed_by else None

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


class ConflictSerializer(serializers.ModelSerializer):
    """Conflict info safe to show any user: no requester or purpose."""

    class Meta:
        model = Reservation
        fields = ["start_time", "end_time", "status"]


class StaffConflictSerializer(serializers.ModelSerializer):
    """Conflict info for Admins/Schedulers: which request holds the slot."""

    requester = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = ["id", "display_id", "requester", "start_time", "end_time", "status"]

    def get_requester(self, obj):
        return obj.requester.email or obj.requester.get_username()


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
    reviewed_by = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()

    class Meta(VehicleRequestSerializer.Meta):
        fields = [f for f in VehicleRequestSerializer.Meta.fields if f != "can_cancel"] + [
            "requester", "reviewed_by", "can_review",
        ]

    def get_requester(self, obj):
        return obj.requester.email or obj.requester.get_username()

    def get_reviewed_by(self, obj):
        return obj.reviewed_by.email if obj.reviewed_by else None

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
        who = reservation.requester.email or reservation.requester.get_username()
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
    return event


# --- Notifications -------------------------------------------------------------------

_NOTIFICATION_DECISIONS = {
    Notification.Kind.RESERVATION_APPROVED: "APPROVED",
    Notification.Kind.RESERVATION_REJECTED: "REJECTED",
    Notification.Kind.VEHICLE_REQUEST_APPROVED: "APPROVED",
    Notification.Kind.VEHICLE_REQUEST_REJECTED: "REJECTED",
}


class NotificationSerializer(serializers.ModelSerializer):
    """One bell-menu entry, shown only to its recipient.

    `decision` is what happened when the notification was sent (APPROVED or
    REJECTED); `subject` describes the request it is about, with its current
    status. The reviewer's identity is not included, as on My requests.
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
        verb = "approved" if self.get_decision(obj) == "APPROVED" else "rejected"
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
