from django.urls import path

from . import views

app_name = "api"

urlpatterns = [
    path("vehicles/", views.VehicleListView.as_view(), name="vehicle-list"),
    path(
        "vehicles/<int:vehicle_id>/availability/",
        views.VehicleAvailabilityView.as_view(),
        name="vehicle-availability",
    ),
    path("reservations/", views.ReservationCreateView.as_view(), name="reservation-create"),
    path("reservations/mine/", views.MyReservationsView.as_view(), name="my-reservations"),
    path("reservations/review/", views.ReviewQueueView.as_view(), name="review-queue"),
    path(
        "reservations/<int:reservation_id>/approve/",
        views.ApproveReservationView.as_view(),
        name="reservation-approve",
    ),
    path(
        "reservations/<int:reservation_id>/reject/",
        views.RejectReservationView.as_view(),
        name="reservation-reject",
    ),
    path(
        "reservations/<int:reservation_id>/cancel/",
        views.CancelReservationView.as_view(),
        name="reservation-cancel",
    ),
    path(
        "reservations/<int:reservation_id>/ticket/",
        views.TripTicketView.as_view(),
        name="reservation-ticket",
    ),
    path("reports/utilization/", views.UtilizationReportView.as_view(), name="utilization-report"),
    path("vehicle-requests/", views.VehicleRequestCreateView.as_view(), name="vehicle-request-create"),
    path("vehicle-requests/mine/", views.MyVehicleRequestsView.as_view(), name="my-vehicle-requests"),
    path(
        "vehicle-requests/review/",
        views.VehicleRequestReviewQueueView.as_view(),
        name="vehicle-request-review-queue",
    ),
    path(
        "vehicle-requests/<int:request_id>/approve/",
        views.ApproveVehicleRequestView.as_view(),
        name="vehicle-request-approve",
    ),
    path(
        "vehicle-requests/<int:request_id>/reject/",
        views.RejectVehicleRequestView.as_view(),
        name="vehicle-request-reject",
    ),
    path(
        "vehicle-requests/<int:request_id>/cancel/",
        views.CancelVehicleRequestView.as_view(),
        name="vehicle-request-cancel",
    ),
    path("notifications/", views.NotificationListView.as_view(), name="notifications"),
    path("notifications/read/", views.MarkNotificationsReadView.as_view(), name="notifications-read"),
    path("calendar/events/", views.CalendarEventsView.as_view(), name="calendar-events"),
    path("availability/", views.DailyAvailabilityView.as_view(), name="daily-availability"),
    path("availability/day/", views.DayAvailabilityView.as_view(), name="day-availability"),
]
