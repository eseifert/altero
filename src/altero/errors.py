"""Domain errors.

These carry no HTTP vocabulary. The API layer is responsible for mapping them
onto status codes, which keeps the service layer independent of the web
framework.
"""


class AlteroError(Exception):
    """Base class for errors raised by the service layer."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(AlteroError):
    """The requested object does not exist."""


class MissingObjectError(AlteroError):
    """A write names another object it depends on, and that object does not exist.

    A parent item, a parent collection, or a collection an item is filed in.
    Distinct from :class:`NotFoundError`, which is about the object addressed:
    a client holding the dependency can upload it and try again, and ``data``
    names it so that it can. ``data`` uses the property the write named it by.
    """

    def __init__(self, message: str, **data: str) -> None:
        super().__init__(message)
        self.data = data


class InvalidParentError(AlteroError):
    """A note or attachment names a parent it cannot have: a note or attachment.

    Upstream's 409 for it carries the parent in ``data``, as a missing one
    does; the desktop, finding that parent present, leaves it at that.
    """

    def __init__(self, message: str, **data: str) -> None:
        super().__init__(message)
        self.data = data


class ConfirmationRequiredError(AlteroError):
    """A change would throw something away that the request did not agree to.

    ``data`` says what, so that the caller can ask the person and send the
    same request again with their answer.
    """

    def __init__(self, message: str, **data: object) -> None:
        super().__init__(message)
        self.data = data


class ConflictError(AlteroError):
    """The object is in a state that no longer allows the request."""


class ForbiddenError(AlteroError):
    """The credential does not grant the required access."""


class LoginBackoffError(AlteroError):
    """Another credential attempt must wait before it may be checked."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many sign-in attempts. Try again shortly.")
        self.retry_after = retry_after


class InvalidInputError(AlteroError):
    """The request data is malformed or violates the schema."""


class ValueTooLongError(InvalidInputError):
    """A value is longer than the server stores.

    Upstream reports it as 413 rather than 400, with ``data`` naming the field
    and the start of the value; the desktop shows it beside the offending
    object so that someone can shorten it.
    """

    def __init__(self, message: str, **data: str) -> None:
        super().__init__(message)
        self.data = data


class RegistrationLimitError(AlteroError):
    """A durable registration or mailbox budget has been spent."""

    def __init__(
        self, retry_after: int, message: str = "Too many registration requests. Try again shortly."
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PreconditionFailedError(AlteroError):
    """The library changed since the version the client last saw.

    ``version`` is the object's own, when one object was found newer than the
    client said: upstream reports it in ``Last-Modified-Version``.
    """

    def __init__(self, message: str, *, version: int | None = None) -> None:
        super().__init__(message)
        self.version = version


class PreconditionRequiredError(AlteroError):
    """The request needs a version precondition it did not supply."""


class RequestTooLargeError(AlteroError):
    """More objects were submitted than one request may carry."""


class OAuthError(AlteroError):
    """An OAuth 2.0 protocol error, named by the code RFC 6749 §5.2 defines.

    The code is protocol vocabulary rather than HTTP vocabulary: an OAuth client
    branches on ``error``, not on the status carrying it, and the registry of
    codes belongs to the protocol. So it lives here with the other domain
    errors, and :mod:`altero.api.errors` still decides which status reports it.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        #: One of the codes RFC 6749 §5.2 or RFC 6750 §3.1 defines --
        #: ``invalid_request``, ``invalid_client``, ``invalid_grant``,
        #: ``invalid_scope``, ``unauthorized_client``,
        #: ``unsupported_grant_type``, ``unsupported_response_type``.
        self.code = code
