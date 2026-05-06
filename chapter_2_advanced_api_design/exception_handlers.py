"""
exception_handlers.py — Structured Exception Handling
=====================================================

Why Custom Exception Handlers?
------------------------------
FastAPI's built-in error responses look like this:

    {"detail": "Not found"}               # for HTTPException
    {"detail": [{"loc": [...], ...}]}      # for RequestValidationError

These are fine for prototyping, but production APIs need:

1. A **consistent error envelope** across all error types so clients can
   write a single error-handling path.
2. **Machine-readable error codes** (e.g., ``ITEM_NOT_FOUND``) that are
   stable across API versions, unlike human-readable messages.
3. **Request correlation** via request IDs for debugging.
4. **Controlled information leakage** — never expose stack traces or
   internal details in production.

Our Error Envelope
------------------
Every error response from this API follows this schema::

    {
        "error_code": "ITEM_NOT_FOUND",        # stable, machine-readable
        "message": "Item with ID 42 not found", # human-readable summary
        "detail": null | {...} | [...]          # optional extra context
        "request_id": "abc-123"                 # from RequestIDMiddleware
    }

Architecture
------------
We define a base ``AppException`` and subclasses for common HTTP error
categories.  Each subclass sets sensible defaults for ``status_code`` and
``error_code``, but callers can override them.

Then we register *handler functions* with the FastAPI app that catch these
exceptions and render them into our envelope format.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


# ===========================================================================
# Exception Hierarchy
# ===========================================================================


class AppException(Exception):
    """
    Base exception for all application-level errors.

    Every AppException carries three pieces of information:
    - ``status_code``: The HTTP status code to return (e.g., 404, 422).
    - ``error_code``: A short, uppercase, snake_case string that clients
      can switch on (e.g., ``"ITEM_NOT_FOUND"``).  This is more stable
      than messages, which might be localised or reworded.
    - ``message``: A human-readable description of what went wrong.
    - ``detail``: Optional additional context (dict, list, string, etc.).

    Subclasses set sensible defaults so callers can write::

        raise NotFoundException(message="Item 42 not found")

    instead of specifying status_code and error_code every time.
    """

    def __init__(
        self,
        status_code: int = 500,
        error_code: str = "INTERNAL_ERROR",
        message: str = "An unexpected error occurred.",
        detail: Any = None,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.detail = detail
        super().__init__(message)


class NotFoundException(AppException):
    """
    Raised when a requested resource does not exist.

    Maps to HTTP 404.

    Usage::

        raise NotFoundException(
            message="Item with ID 42 not found",
            error_code="ITEM_NOT_FOUND",  # optional override
        )
    """

    def __init__(
        self,
        message: str = "The requested resource was not found.",
        error_code: str = "NOT_FOUND",
        detail: Any = None,
    ) -> None:
        super().__init__(
            status_code=404,
            error_code=error_code,
            message=message,
            detail=detail,
        )


class ValidationException(AppException):
    """
    Raised when business-logic validation fails (as opposed to Pydantic
    schema validation, which is handled separately).

    Maps to HTTP 422 (Unprocessable Entity).

    Example: "Price must be positive" — the JSON is valid, the types are
    correct, but the *business rule* is violated.

    Usage::

        if item.price < 0:
            raise ValidationException(
                message="Price must be a positive number.",
                error_code="INVALID_PRICE",
                detail={"field": "price", "value": item.price},
            )
    """

    def __init__(
        self,
        message: str = "Validation failed.",
        error_code: str = "VALIDATION_ERROR",
        detail: Any = None,
    ) -> None:
        super().__init__(
            status_code=422,
            error_code=error_code,
            message=message,
            detail=detail,
        )


class RateLimitException(AppException):
    """
    Raised when a client exceeds their rate limit.

    Maps to HTTP 429 (Too Many Requests).

    In a real application, rate limiting is typically handled by a
    middleware or a reverse proxy (NGINX, Envoy, Cloudflare), but
    having an application-level exception is useful for per-resource
    rate limits (e.g., "max 10 password reset emails per hour").

    Usage::

        raise RateLimitException(
            message="Too many requests. Try again in 60 seconds.",
            detail={"retry_after": 60},
        )
    """

    def __init__(
        self,
        message: str = "Rate limit exceeded. Please try again later.",
        error_code: str = "RATE_LIMIT_EXCEEDED",
        detail: Any = None,
    ) -> None:
        super().__init__(
            status_code=429,
            error_code=error_code,
            message=message,
            detail=detail,
        )


class ConflictException(AppException):
    """
    Raised when the request conflicts with the current state of the
    resource (e.g., trying to create a resource that already exists).

    Maps to HTTP 409 (Conflict).
    """

    def __init__(
        self,
        message: str = "The request conflicts with the current resource state.",
        error_code: str = "CONFLICT",
        detail: Any = None,
    ) -> None:
        super().__init__(
            status_code=409,
            error_code=error_code,
            message=message,
            detail=detail,
        )


# ===========================================================================
# Handler Functions
# ===========================================================================
# These are async callables with the signature:
#     async def handler(request: Request, exc: SomeException) -> Response
#
# They are registered via app.add_exception_handler() or the
# @app.exception_handler() decorator in main.py.
# ===========================================================================


def _get_request_id(request: Request) -> str:
    """
    Safely extract the request ID set by RequestIDMiddleware.

    Falls back to "unknown" if the middleware hasn't run (e.g., the error
    occurred before middleware execution, which is rare but possible).
    """
    return getattr(request.state, "request_id", "unknown")


async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    """
    Handle all AppException subclasses (NotFoundException, etc.).

    Returns our standard error envelope with the appropriate HTTP status.
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error_code": exc.error_code,
            "message": exc.message,
            "detail": exc.detail,
            "request_id": _get_request_id(request),
        },
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """
    Override Starlette/FastAPI's default HTTPException handler.

    This catches ``raise HTTPException(status_code=403, detail="Forbidden")``
    and wraps it in our standard envelope.  Without this override, FastAPI
    returns ``{"detail": "Forbidden"}`` which doesn't match our format.
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error_code": "HTTP_ERROR",
            "message": str(exc.detail),
            "detail": None,
            "request_id": _get_request_id(request),
        },
    )


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """
    Override FastAPI's default Pydantic validation error handler.

    By default, FastAPI returns 422 with::

        {"detail": [{"loc": [...], "msg": "...", "type": "..."}]}

    We wrap this in our envelope for consistency, and simplify the error
    details into a more client-friendly format.
    """
    # Transform Pydantic's error list into a simpler format.
    simplified_errors = []
    for error in exc.errors():
        simplified_errors.append(
            {
                "field": " → ".join(str(loc) for loc in error["loc"]),
                "message": error["msg"],
                "type": error["type"],
            }
        )

    return JSONResponse(
        status_code=422,
        content={
            "error_code": "REQUEST_VALIDATION_ERROR",
            "message": "The request body or parameters failed validation.",
            "detail": simplified_errors,
            "request_id": _get_request_id(request),
        },
    )


async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """
    Catch-all for any exception that isn't handled by the above handlers.

    In production, this prevents stack traces from leaking to clients.
    Always log the full exception server-side for debugging.

    IMPORTANT: Register this handler carefully — it catches EVERYTHING,
    so make sure it's the last one registered and that it logs properly.
    """
    import logging
    import traceback

    logger = logging.getLogger("fastapi_mastery.exceptions")
    logger.error(
        "Unhandled exception on %s %s: %s\n%s",
        request.method,
        request.url.path,
        str(exc),
        traceback.format_exc(),
    )

    return JSONResponse(
        status_code=500,
        content={
            "error_code": "INTERNAL_ERROR",
            "message": "An unexpected error occurred. Please try again later.",
            "detail": None,
            "request_id": _get_request_id(request),
        },
    )


# ===========================================================================
# Registration Helper
# ===========================================================================


def register_exception_handlers(app: FastAPI) -> None:
    """
    Register all exception handlers on the FastAPI app instance.

    Call this from ``main.py``::

        from exception_handlers import register_exception_handlers
        register_exception_handlers(app)

    Order matters here:
    - More specific handlers (AppException) must be registered before
      more general ones (Exception).
    - FastAPI matches handlers from most-specific to least-specific
      based on the exception class hierarchy.
    """
    # Our custom application exceptions (most specific).
    app.add_exception_handler(AppException, app_exception_handler)

    # Override FastAPI's built-in HTTPException handler.
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)

    # Override FastAPI's built-in request validation handler.
    app.add_exception_handler(RequestValidationError, validation_exception_handler)

    # Catch-all for unhandled exceptions (least specific).
    # Comment this out during development if you want to see tracebacks.
    app.add_exception_handler(Exception, unhandled_exception_handler)
