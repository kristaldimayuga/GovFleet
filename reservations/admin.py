from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.template.response import TemplateResponse
from django.urls import reverse

from .models import Reservation, Vehicle, VehicleRequest
from .services import ReservationError, ReservationWorkflowService


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ("vehicle_id", "plate_number", "name", "vehicle_type", "capacity", "is_active")
    list_display_links = ("vehicle_id", "plate_number")
    list_filter = ("is_active", "vehicle_type")
    search_fields = ("plate_number", "name")
    ordering = ("pk",)

    @admin.display(description="ID", ordering="pk")
    def vehicle_id(self, obj):
        return obj.display_id


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    """Requests are reviewed with the Approve / Reject actions (or on the
    Requests page), never by editing the status field: the actions go through
    ReservationWorkflowService, which enforces the rules and conflict checks."""

    list_display = ("reservation_id", "vehicle", "requester", "start_time", "end_time", "status", "reviewed_by")
    list_display_links = ("reservation_id",)
    list_filter = ("status", "vehicle")
    search_fields = ("vehicle__plate_number", "requester__username", "purpose")
    date_hierarchy = "start_time"
    list_select_related = ("vehicle", "requester", "reviewed_by")
    ordering = ("-pk",)
    actions = ["approve_selected", "reject_selected"]
    readonly_fields = (
        "reservation_id", "requester", "vehicle", "start_time", "end_time", "purpose", "status",
        "reviewed_by", "reviewed_at", "rejection_reason", "cancelled_at", "created_at", "updated_at",
    )
    fields = readonly_fields

    @admin.display(description="ID", ordering="pk")
    def reservation_id(self, obj):
        return obj.display_id

    def has_add_permission(self, request):
        return False  # requests are made on the calendar page

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["review_page_url"] = reverse("reservations:review")
        return super().changelist_view(request, extra_context=extra_context)

    @admin.action(description="Approve selected pending requests")
    def approve_selected(self, request, queryset):
        approved = []
        for reservation in queryset.order_by("start_time"):
            try:
                ReservationWorkflowService.approve(reservation_id=reservation.pk, reviewer=request.user)
            except ReservationError as exc:
                messages.error(request, f"{reservation.display_id} was not approved: {exc.message}")
            else:
                approved.append(reservation.display_id)
        if approved:
            messages.success(request, f"Approved {', '.join(approved)}.")

    @admin.action(description="Reject selected pending requests…")
    def reject_selected(self, request, queryset):
        """Asks for a reason on an intermediate page, then rejects."""
        reason = request.POST.get("reason", "").strip()
        if "apply" in request.POST and reason:
            rejected = []
            for reservation in queryset:
                try:
                    ReservationWorkflowService.reject(
                        reservation_id=reservation.pk, reviewer=request.user, reason=reason
                    )
                except ReservationError as exc:
                    messages.error(request, f"{reservation.display_id} was not rejected: {exc.message}")
                else:
                    rejected.append(reservation.display_id)
            if rejected:
                messages.success(request, f"Rejected {', '.join(rejected)}.")
            return None  # back to the list
        context = {
            **self.admin_site.each_context(request),
            "title": "Reject requests",
            "opts": self.model._meta,
            "queryset": queryset,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            "reason": reason,
            "missing_reason": "apply" in request.POST,
        }
        return TemplateResponse(request, "admin/reservations/reservation/reject_reason.html", context)


@admin.register(VehicleRequest)
class VehicleRequestAdmin(admin.ModelAdmin):
    """Read-only history. Vehicle requests are approved (by registering the new
    vehicle that fulfils them) or rejected on the Vehicle requests page, which
    goes through VehicleRequestService."""

    list_display = (
        "request_id", "vehicle_type", "capacity", "requester", "status", "fulfilled_by", "reviewed_by", "created_at",
    )
    list_display_links = ("request_id",)
    list_filter = ("status",)
    search_fields = ("vehicle_type", "reason", "requester__username")
    list_select_related = ("requester", "reviewed_by", "fulfilled_by")
    ordering = ("-pk",)
    readonly_fields = (
        "request_id", "requester", "vehicle_type", "capacity", "reason", "status", "fulfilled_by",
        "reviewed_by", "reviewed_at", "rejection_reason", "cancelled_at", "created_at", "updated_at",
    )
    fields = readonly_fields

    @admin.display(description="ID", ordering="pk")
    def request_id(self, obj):
        return obj.display_id

    def has_add_permission(self, request):
        return False  # users file these on the Request a vehicle page

    def has_delete_permission(self, request, obj=None):
        return False  # keep the history
