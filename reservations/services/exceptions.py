"""Domain exceptions raised by the service layer.

They are HTTP-agnostic; the API layer maps them to status codes
(ReservationValidationError -> 400, ReservationNotFound -> 404,
VehicleUnavailableError and InvalidStatusTransition -> 409).
"""


class ReservationError(Exception):
    """Base class for reservation business-rule failures."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ReservationValidationError(ReservationError):
    """Request violates a business rule (bad time range, inactive vehicle, ...)."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class VehicleUnavailableError(ReservationError):
    """Vehicle already has an overlapping reservation for the requested slot."""

    def __init__(self, message, conflicts=()):
        super().__init__(message)
        self.conflicts = list(conflicts)


class InvalidStatusTransition(ReservationError):
    """The reservation's current status does not allow this action (409),
    e.g. approving a rejected request or cancelling a trip that has started."""


class ReservationNotFound(ReservationError):
    """No such reservation, or not one the caller may act on (404)."""

    def __init__(self, message="Reservation not found."):
        super().__init__(message)
