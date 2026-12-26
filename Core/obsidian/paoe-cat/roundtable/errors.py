"""Roundtable HTTP error types.

Every failure carries a stable machine code, a human-readable message and the
HTTP status that the sidecar must return. A code identifies one cause, so a
caller can branch on it without parsing the message text.
"""
from __future__ import annotations


class RoundtableError(Exception):
    """Base failure for the roundtable sidecar."""

    def __init__(self, message: str, *, code: str = "internal_error", status: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status

    def as_payload(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


class ValidationError(RoundtableError):
    """The request body or identifier is not usable."""

    def __init__(self, message: str, *, code: str = "invalid_request") -> None:
        super().__init__(message, code=code, status=400)


class NotFoundError(RoundtableError):
    """The room, message or member does not exist."""

    def __init__(self, message: str, *, code: str = "not_found") -> None:
        super().__init__(message, code=code, status=404)


class ConflictError(RoundtableError):
    """The request contradicts stored state."""

    def __init__(self, message: str, *, code: str = "conflict") -> None:
        super().__init__(message, code=code, status=409)


class IdentityResolutionError(RoundtableError):
    """A configured identity resolver could not answer accurately.

    This is a configuration/CLI failure, not an unregistered legacy identity.
    Refusing the write is safer than falling back to the raw string and
    accidentally creating a second seat.
    """

    def __init__(self, message: str, *, code: str = "identity_resolution_failed") -> None:
        super().__init__(message, code=code, status=503)


class IdentityNotRegistered(IdentityResolutionError):
    """The resolver explicitly reports that this id is not registered."""

    def __init__(self, message: str, *, code: str = "identity_not_registered") -> None:
        super().__init__(message, code=code)
        self.status = 409
