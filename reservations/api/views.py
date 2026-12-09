"""HTTP layer: parse/validate input, call the service, shape the response.

Status codes: 400 invalid input, 401 not authenticated, 403 wrong role,
404 no such reservation (or not yours to cancel), 409 slot conflict or a
status that doesn't allow the action, 429 rate limited, 503 database
unavailable (see api/exceptions.py).

Visibility (RBAC): Users never receive other people's reservations, times
or conflict details, only daily free-vehicle counts. Admins and Schedulers
see everyone's schedule.
"""

from datetime import timedelta

from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from accounts.permissions import IsAdminRole, IsStaffRole
from accounts.services.account_service import is_staff_role

from ..models import Vehicle
from ..services import (
    InvalidStatusTransition,
    ReportService,
    NotificationService,
    ReservationNotFound,
    ReservationValidationError,
    ReservationWorkflowService,
    VehicleRequestService,
    VehicleReservationService,
    VehicleUnavailableError,
)
from .serializers import (
    AvailabilityRangeSerializer,
    CalendarQuerySerializer,
    ConflictSerializer,
    DayQuerySerializer,
    MarkNotificationsReadSerializer,
    MyReservationSerializer,
    NotificationSerializer,
    RejectSerializer,
    ReservationCreateSerializer,
    ReservationReviewQuerySerializer,
    ReservationSerializer,
    ReviewQuerySerializer,
    ReviewSerializer,
    StaffConflictSerializer,
    TimeRangeSerializer,
    TripTicketSerializer,
    UtilizationQuerySerializer,
    VehicleRequestApproveSerializer,
    VehicleRequestCreateSerializer,
    VehicleRequestReviewSerializer,
    VehicleRequestSerializer,
    VehicleSerializer,
    day_summary,
    to_calendar_event,
)


def _validation_error_response(exc):
    key = exc.field or "non_field_errors"
    return Response({key: [exc.message]}, status=status.HTTP_400_BAD_REQUEST)


def _conflict_response(exc, viewer, *, conflict_serializer=ConflictSerializer):
    body = {"detail": exc.message, "code": "vehicle_unavailable"}
    if is_staff_role(viewer):
        body["conflicts"] = conflict_serializer(exc.conflicts, many=True).data
    return Response(body, status=status.HTTP_409_CONFLICT)


def _workflow_error_response(exc, viewer):
    """Map workflow domain errors to HTTP (400 / 404 / 409)."""
    if isinstance(exc, ReservationValidationError):
        return _validation_error_response(exc)
    if isinstance(exc, ReservationNotFound):
        return Response({"detail": exc.message}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(exc, InvalidStatusTransition):
        return Response({"detail": exc.message, "code": "invalid_status"}, status=status.HTTP_409_CONFLICT)
    return _conflict_response(exc, viewer, conflict_serializer=StaffConflictSerializer)


WORKFLOW_ERRORS = (ReservationValidationError, ReservationNotFound, InvalidStatusTransition, VehicleUnavailableError)


class VehicleListView(generics.ListAPIView):
    """GET /api/vehicles/ — active vehicles that can be reserved."""

    serializer_class = VehicleSerializer
    queryset = Vehicle.objects.filter(is_active=True)
    pagination_class = None


class VehicleAvailabilityView(APIView):
    """GET /api/vehicles/<id>/availability/?start_time=..&end_time=.."""

    def get(self, request, vehicle_id):
        if not Vehicle.objects.filter(pk=vehicle_id, is_active=True).exists():
            return Response({"detail": "Vehicle not found."}, status=status.HTTP_404_NOT_FOUND)

        query = TimeRangeSerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            available, conflicts = VehicleReservationService.check_availability(
                vehicle_id, query.validated_data["start_time"], query.validated_data["end_time"]
            )
        except ReservationValidationError as exc:
            return _validation_error_response(exc)

        body = {"vehicle": vehicle_id, "available": available}
        if is_staff_role(request.user):
            body["conflicts"] = ConflictSerializer(conflicts, many=True).data
        return Response(body)


class ReservationCreateView(APIView):
    """POST /api/reservations/ — book a vehicle (F-01).

    Users submit a request (201, status PENDING) for a Scheduler to review.
    Admins and Schedulers confirm the booking directly (201, status APPROVED):
    they are the ones who approve, so their own bookings skip the queue.

    Rate-limited per user (429 Too Many Requests) to stop request flooding.
    """

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "reservation_create"

    def post(self, request):
        payload = ReservationCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        fields = {
            "vehicle_id": data["vehicle"].pk,
            "start_time": data["start_time"],
            "end_time": data["end_time"],
            "purpose": data["purpose"],
        }
        try:
            if is_staff_role(request.user):
                reservation = ReservationWorkflowService.create_confirmed(booker=request.user, **fields)
            else:
                reservation = VehicleReservationService.create_reservation(requester=request.user, **fields)
        except ReservationValidationError as exc:
            return _validation_error_response(exc)
        except VehicleUnavailableError as exc:
            return _conflict_response(exc, request.user)
        except InvalidStatusTransition as exc:
            # The start time passed between the request's checks and approval.
            return Response({"detail": exc.message, "code": "invalid_status"}, status=status.HTTP_409_CONFLICT)

        return Response(ReservationSerializer(reservation).data, status=status.HTTP_201_CREATED)


class CalendarEventsView(APIView):
    """GET /api/calendar/events/?start=..&end=..[&vehicle=..] — FullCalendar feed.

    Admin/Scheduler: everyone's reservations. User: only their own.
    """

    def get(self, request):
        query = CalendarQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        staff = is_staff_role(request.user)
        reservations = VehicleReservationService.calendar_reservations(
            query.validated_data["start"],
            query.validated_data["end"],
            query.validated_data.get("vehicle"),
            requester=None if staff else request.user,
        )
        # FullCalendar expects a bare JSON array.
        return Response([to_calendar_event(r, request.user, show_details=staff) for r in reservations])


class DailyAvailabilityView(APIView):
    """GET /api/availability/?start=YYYY-MM-DD&end=YYYY-MM-DD (end exclusive).

    [{"date", "total", "available"}] per day: counts only, for every role.
    """

    def get(self, request):
        query = AvailabilityRangeSerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            days = VehicleReservationService.daily_availability(
                query.validated_data["start"], query.validated_data["end"] - timedelta(days=1)
            )
        except ReservationValidationError as exc:
            return _validation_error_response(exc)
        return Response([day_summary(d) for d in days])


class MyReservationsView(APIView):
    """GET /api/reservations/mine/ — the caller's own requests and their status."""

    def get(self, request):
        reservations = ReservationWorkflowService.my_reservations(request.user)
        return Response(MyReservationSerializer(reservations, many=True).data)


class ReviewQueueView(APIView):
    """GET /api/reservations/review/?status=PENDING|APPROVED|ONGOING|COMPLETED|REJECTED|CANCELLED|EXPIRED|ALL

    Admin/Scheduler only (403 otherwise).
    """

    permission_classes = [IsStaffRole]

    def get(self, request):
        query = ReservationReviewQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        reservations = ReservationWorkflowService.review_queue(query.validated_data["status"])
        return Response(ReviewSerializer(reservations, many=True).data)


class ApproveReservationView(APIView):
    """POST /api/reservations/<id>/approve/ — Admin/Scheduler only."""

    permission_classes = [IsStaffRole]

    def post(self, request, reservation_id):
        try:
            reservation = ReservationWorkflowService.approve(reservation_id=reservation_id, reviewer=request.user)
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(ReservationSerializer(reservation).data)


class RejectReservationView(APIView):
    """POST /api/reservations/<id>/reject/ {"reason": "..."} — Admin/Scheduler only."""

    permission_classes = [IsStaffRole]

    def post(self, request, reservation_id):
        payload = RejectSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            reservation = ReservationWorkflowService.reject(
                reservation_id=reservation_id, reviewer=request.user, reason=payload.validated_data["reason"]
            )
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(MyReservationSerializer(reservation).data)


class CancelReservationView(APIView):
    """POST /api/reservations/<id>/cancel/ — the requester cancels their own request."""

    def post(self, request, reservation_id):
        try:
            reservation = ReservationWorkflowService.cancel(reservation_id=reservation_id, requester=request.user)
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(MyReservationSerializer(reservation).data)


class VehicleRequestCreateView(APIView):
    """POST /api/vehicle-requests/ {"vehicle_type", "capacity", "reason"}

    Any signed-in user asks the Admins to add a kind of vehicle to the fleet.
    Rate-limited per user (429).
    """

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "vehicle_request_create"

    def post(self, request):
        payload = VehicleRequestCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            vehicle_request = VehicleRequestService.submit(requester=request.user, **payload.validated_data)
        except ReservationValidationError as exc:
            return _validation_error_response(exc)
        return Response(VehicleRequestSerializer(vehicle_request).data, status=status.HTTP_201_CREATED)


class MyVehicleRequestsView(APIView):
    """GET /api/vehicle-requests/mine/ — the caller's own vehicle requests."""

    def get(self, request):
        return Response(VehicleRequestSerializer(VehicleRequestService.my_requests(request.user), many=True).data)


class VehicleRequestReviewQueueView(APIView):
    """GET /api/vehicle-requests/review/?status=PENDING|APPROVED|REJECTED|CANCELLED|ALL

    Admin only (403 otherwise).
    """

    permission_classes = [IsAdminRole]

    def get(self, request):
        query = ReviewQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        items = VehicleRequestService.review_queue(query.validated_data["status"])
        return Response(VehicleRequestReviewSerializer(items, many=True).data)


class ApproveVehicleRequestView(APIView):
    """POST /api/vehicle-requests/<id>/approve/
    {"plate_number", "name", "vehicle_type", "capacity"} — Admin only.

    Registers the new vehicle and links it to the request; returns the
    updated request with the vehicle in `fulfilled_by`.
    """

    permission_classes = [IsAdminRole]

    def post(self, request, request_id):
        payload = VehicleRequestApproveSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            item = VehicleRequestService.approve(
                request_id=request_id, reviewer=request.user, **payload.validated_data
            )
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(VehicleRequestReviewSerializer(item).data)


class RejectVehicleRequestView(APIView):
    """POST /api/vehicle-requests/<id>/reject/ {"reason": "..."} — Admin only."""

    permission_classes = [IsAdminRole]

    def post(self, request, request_id):
        payload = RejectSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            item = VehicleRequestService.reject(
                request_id=request_id, reviewer=request.user, reason=payload.validated_data["reason"]
            )
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(VehicleRequestReviewSerializer(item).data)


class CancelVehicleRequestView(APIView):
    """POST /api/vehicle-requests/<id>/cancel/ — the requester, while pending."""

    def post(self, request, request_id):
        try:
            item = VehicleRequestService.cancel(request_id=request_id, requester=request.user)
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        return Response(VehicleRequestSerializer(item).data)


class DayAvailabilityView(APIView):
    """GET /api/availability/day/?date=YYYY-MM-DD.

    Count plus the list of vehicles still free that day (no booking details).
    """

    def get(self, request):
        query = DayQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        day = query.validated_data["date"]
        (result,) = VehicleReservationService.daily_availability(day, day)
        return Response(
            {**day_summary(result), "free_vehicles": VehicleSerializer(result.free_vehicles, many=True).data}
        )


class NotificationListView(APIView):
    """GET /api/notifications/ — the caller's newest notifications.

    {"unread": <count>, "results": [...]}. Every signed-in user; only ever
    their own notifications.
    """

    def get(self, request):
        return Response(
            {
                "unread": NotificationService.unread_count(request.user),
                "results": NotificationSerializer(NotificationService.recent(request.user), many=True).data,
            }
        )


class MarkNotificationsReadView(APIView):
    """POST /api/notifications/read/ {"ids": [..]} — mark those as read;
    with no IDs, mark all of the caller's notifications as read.

    IDs that aren't the caller's are ignored. Returns the new unread count.
    """

    def post(self, request):
        payload = MarkNotificationsReadSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        marked = NotificationService.mark_read(request.user, payload.validated_data.get("ids"))
        return Response({"marked": marked, "unread": NotificationService.unread_count(request.user)})


class TripTicketView(APIView):
    """GET /api/reservations/<id>/ticket/ — data for a trip ticket PDF.

    Approved, ongoing or completed trips (409 otherwise). Users: their own
    trips only (404 for anyone else's). Admins/Schedulers: any trip, and
    their copy names who approved it.
    """

    def get(self, request, reservation_id):
        try:
            reservation = ReportService.trip_ticket(reservation_id=reservation_id, viewer=request.user)
        except WORKFLOW_ERRORS as exc:
            return _workflow_error_response(exc, request.user)
        context = {"show_reviewer": is_staff_role(request.user)}
        return Response(TripTicketSerializer(reservation, context=context).data)


class UtilizationReportView(APIView):
    """GET /api/reports/utilization/?start=YYYY-MM-DD&end=YYYY-MM-DD (both
    included, at most 366 days) — per-vehicle trips and booked hours.
    Admin/Scheduler only (403 otherwise)."""

    permission_classes = [IsStaffRole]

    def get(self, request):
        query = UtilizationQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            report = ReportService.utilization(query.validated_data["start"], query.validated_data["end"])
        except ReservationValidationError as exc:
            return _validation_error_response(exc)
        return Response(report)
