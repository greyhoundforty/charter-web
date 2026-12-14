"""Domain errors. Raised by helpers and services; the web layer maps them to HTTP responses."""


class DomainError(Exception):
    """Base class. ``status`` is the HTTP status the web layer should answer with."""

    status = 400

    def __init__(self, message=None):
        super().__init__(message or '')
        self.message = message


class ValidationError(DomainError):
    status = 400


class Unauthorized(DomainError):
    status = 401


class Forbidden(DomainError):
    status = 403


class NotFound(DomainError):
    status = 404


class Conflict(DomainError):
    status = 409


class ServiceUnavailable(DomainError):
    """Something this request depends on, such as the sign-in provider, could not be reached."""

    status = 503


class TrackerUnavailable(DomainError):
    status = 503


class StorageError(DomainError):
    """The data directory could not be changed as requested."""

    status = 500


class ConfigError(Exception):
    """The server was started with missing or conflicting settings. Not a web error: it stops startup."""
