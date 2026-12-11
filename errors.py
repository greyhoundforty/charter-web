"""Domain errors. Raised by helpers and services; the web layer maps them to HTTP responses."""


class DomainError(Exception):
    """Base class. ``status`` is the HTTP status the web layer should answer with."""

    status = 400

    def __init__(self, message=None):
        super().__init__(message or '')
        self.message = message


class ValidationError(DomainError):
    status = 400


class Forbidden(DomainError):
    status = 403


class NotFound(DomainError):
    status = 404


class Conflict(DomainError):
    status = 409


class TrackerUnavailable(DomainError):
    status = 503


class AssistantError(Exception):
    """The assistant could not produce a reply. The message is safe to show to the user."""


class StorageError(DomainError):
    """The data directory could not be changed as requested."""

    status = 500
