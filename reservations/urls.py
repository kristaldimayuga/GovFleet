from django.urls import path

from . import views

app_name = "reservations"

urlpatterns = [
    path("calendar/", views.calendar_page, name="calendar"),
    path("my-requests/", views.my_requests_page, name="my-requests"),
    path("review/", views.review_page, name="review"),
]
