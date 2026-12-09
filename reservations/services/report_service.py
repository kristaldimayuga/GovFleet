"""Data for the PDF trip tickets and utilization reports (Phase 5).

The server supplies structured data and the browser draws the PDF (jsPDF,
see static/reservations/pdf.js). Times are formatted here, in the agency's
time zone (settings.TIME_ZONE), so a PDF reads the same on any computer.

    Trip ticket         an approved, ongoing or completed trip. Users: their
                        own trips only. Admins/Schedulers: any trip.
    Utilization report  Admins/Schedulers: per vehicle, how many trips and
                        how many hours it was booked in a date range.

Who may call what is checked by the HTTP layer, except ticket ownership,
which is checked here (a User asking for someone else's ticket gets 404).
"""

from datetime import datetime, time, timedelta

from django.db.models import Count
from django.utils import timezone

from accounts.services.account_service import is_staff_role

from ..models import Reservation, Vehicle
from .exceptions import InvalidStatusTransition, ReservationNotFound, ReservationValidationError

Status = Reservation.Status
# A ticket is for a trip that is (or was) actually going ahead.
TICKET_STATUSES = (Status.APPROVED, Status.ONGOING, Status.COMPLETED)
# Trips that count as using a vehicle in the utilization report.
USAGE_STATUSES = (Status.APPROVED, Status.ONGOING, Status.COMPLETED)
MAX_REPORT_DAYS = 366


def format_datetime(value):
    """'Dec 12, 2026, 9:00 AM' in the agency's time zone."""
    local = timezone.localtime(value)
    return f"{local:%b} {local.day}, {local.year}, {local.hour % 12 or 12}:{local:%M %p}"


def format_date(value):
    return f"{value:%b} {value.day}, {value.year}"


def format_duration(delta):
    minutes = round(delta.total_seconds() / 60)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return f"{hours} h {minutes} min"
    return f"{hours} h" if hours else f"{minutes} min"


class ReportService:
    @staticmethod
    def trip_ticket(*, reservation_id, viewer):
        """The reservation for a trip ticket, or ReservationNotFound /
        InvalidStatusTransition. Users only get their own trips."""
        try:
            reservation = Reservation.objects.select_related("vehicle", "requester", "reviewed_by").get(
                pk=reservation_id
            )
        except Reservation.DoesNotExist:
            raise ReservationNotFound()
        if not is_staff_role(viewer) and reservation.requester_id != viewer.pk:
            raise ReservationNotFound()  # don't reveal other people's trips
        if reservation.status not in TICKET_STATUSES:
            raise InvalidStatusTransition(
                f"Trip tickets are only available for approved trips; this one is "
                f"{reservation.get_status_display().lower()}."
            )
        return reservation

    @staticmethod
    def utilization(first_day, last_day):
        """Per-vehicle usage between two local dates (both included).

        Hours count only the part of each trip inside the period. Utilization
        is booked hours as a share of all hours in the period (24 h a day).
        Every active vehicle is listed, and inactive ones that had trips.
        """
        if last_day < first_day:
            raise ReservationValidationError("The end date can't be before the start date.", field="end")
        days = (last_day - first_day).days + 1
        if days > MAX_REPORT_DAYS:
            raise ReservationValidationError(
                f"A report can cover at most {MAX_REPORT_DAYS} days.", field="end"
            )
        tz = timezone.get_current_timezone()
        period_start = timezone.make_aware(datetime.combine(first_day, time.min), tz)
        period_end = timezone.make_aware(datetime.combine(last_day + timedelta(days=1), time.min), tz)
        period_hours = (period_end - period_start).total_seconds() / 3600

        trips = Reservation.objects.filter(
            status__in=USAGE_STATUSES, start_time__lt=period_end, end_time__gt=period_start
        ).values_list("vehicle_id", "start_time", "end_time")
        usage = {}
        for vehicle_id, start, end in trips:
            booked = (min(end, period_end) - max(start, period_start)).total_seconds() / 3600
            count, hours = usage.get(vehicle_id, (0, 0.0))
            usage[vehicle_id] = (count + 1, hours + booked)

        vehicles = Vehicle.objects.filter(pk__in=usage.keys()) | Vehicle.objects.filter(is_active=True)
        rows = []
        for vehicle in vehicles.distinct().order_by("plate_number"):
            count, hours = usage.get(vehicle.pk, (0, 0.0))
            rows.append(
                {
                    "display_id": vehicle.display_id,
                    "plate_number": vehicle.plate_number,
                    "name": vehicle.name,
                    "is_active": vehicle.is_active,
                    "trips": count,
                    "hours": round(hours, 1),
                    "utilization": round(100 * hours / period_hours, 1) if period_hours else 0.0,
                }
            )
        # Busiest first, so the report leads with what matters.
        rows.sort(key=lambda r: (-r["hours"], r["plate_number"]))

        total_trips = sum(r["trips"] for r in rows)
        total_hours = sum(hours for _, hours in usage.values())
        capacity_hours = period_hours * len(rows)
        requests = dict(
            Reservation.objects.filter(start_time__gte=period_start, start_time__lt=period_end)
            .values_list("status")
            .annotate(n=Count("pk"))
            .values_list("status", "n")
        )
        return {
            "start": first_day.isoformat(),
            "end": last_day.isoformat(),
            "days": days,
            "period_display": f"{format_date(first_day)} – {format_date(last_day)}",
            "generated_at_display": format_datetime(timezone.now()),
            "has_data": total_trips > 0,
            "vehicles": rows,
            "totals": {
                "vehicles": len(rows),
                "trips": total_trips,
                "hours": round(total_hours, 1),
                "utilization": round(100 * total_hours / capacity_hours, 1) if capacity_hours else 0.0,
            },
            # Requests whose trip starts in the period, by status.
            "requests_by_status": {s.value: requests.get(s.value, 0) for s in Status},
        }
