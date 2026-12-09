from django.urls import path

from . import views

app_name = "reservations"

urlpatterns = [
    path("calendar/", views.calendar_page, name="calendar"),
    path("my-requests/", views.my_requests_page, name="my-requests"),
    path("review/", views.review_page, name="review"),
    path("reports/", views.reports_page, name="reports"),
    path("request-vehicle/", views.vehicle_request_page, name="request-vehicle"),
    path("vehicle-requests/", views.vehicle_request_review_page, name="vehicle-requests"),
]
