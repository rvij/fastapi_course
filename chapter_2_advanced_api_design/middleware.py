"""
middleware.py — Custom Middleware Implementations
=================================================

Middleware intercepts EVERY HTTP request before it reaches a route handler
and EVERY response before it is sent to the client.  Think of middleware as
layers of an onion:

    Request  ──▶  Outer MW  ──▶  Inner MW  ──▶  Route Handler
    Response ◀──  Outer MW  ◀──  Inner MW  ◀──  Route Handler

IMPORTANT — Execution Order
----------------------------
FastAPI (Starlette) adds middleware to a stack.  The LAST middleware you
register with `app.add_middleware(...)` becomes the OUTERMOST layer.
So if you register them in this order in main.py:

    app.add_middleware(LoggingMiddleware)   # added first  → innermost
    app.add_middleware(RequestIDMiddleware) # added second → middle
    app.add_middleware(TimingMiddleware)    # added third  → outermost

The request flow is:
    TimingMiddleware → RequestIDMiddleware → LoggingMiddleware → route

This means TimingMiddleware captures the TOTAL time including all other
middleware, which is exactly what we want.

Two Styles of Middleware
------------------------
1. BaseHTTPMiddleware  — high-level, Pythonic, easy to write.
   Caveat: it reads the entire response body into memory.  Fine for JSON
   APIs, but avoid for streaming/large file responses.

2. Pure ASGI middleware — lower-level, no overhead, works with streaming.
   You implement the raw ASGI callable interface: (scope, receive, send).

This module demonstrates BOTH styles.
"""

import logging
import time
import uuid
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# ---------------------------------------------------------------------------
# Set up a logger for our middleware.  In production you'd configure this
# via dictConfig or structlog for structured (JSON) logging.
# ---------------------------------------------------------------------------
logger = logging.getLogger("fastapi_mastery.middleware")


# ===========================================================================
# 1. TimingMiddleware (BaseHTTPMiddleware)
# ===========================================================================
class TimingMiddleware(BaseHTTPMiddleware):
    """
    Measures how long the server took to process a request and injects
    the duration into the ``X-Process-Time`` response header (in seconds).

    This is the simplest possible middleware — it only adds a header.
    Using ``time.perf_counter()`` gives us the highest-resolution clock
    available on the platform.

    Usage::

        app.add_middleware(TimingMiddleware)

    Then every response will contain::

        X-Process-Time: 0.001234
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # ── Before the route handler ──
        # Record the time right before we hand off to the next layer.
        start_time: float = time.perf_counter()

        # call_next() passes the request down through any remaining
        # middleware and ultimately to the route handler.  It returns
        # the Response object produced by the handler.
        response: Response = await call_next(request)

        # ── After the route handler ──
        # Calculate elapsed time and attach it as a header.
        process_time: float = time.perf_counter() - start_time
        response.headers["X-Process-Time"] = f"{process_time:.6f}"

        return response


# ===========================================================================
# 2. RequestIDMiddleware (BaseHTTPMiddleware)
# ===========================================================================
class RequestIDMiddleware(BaseHTTPMiddleware):
    """
    Generates a unique UUID-v4 for every request and:

    1. Stores it in ``request.state.request_id`` so route handlers and
       other middleware can access it (e.g., for structured logging).
    2. Returns it in the ``X-Request-ID`` response header so clients can
       reference it when filing support tickets.

    If the client sends an ``X-Request-ID`` header, we honour it instead of
    generating a new one.  This is useful in microservice architectures
    where a gateway assigns the ID and downstream services propagate it.

    Usage::

        app.add_middleware(RequestIDMiddleware)

    In a route handler::

        @app.get("/")
        async def root(request: Request):
            rid = request.state.request_id
            return {"request_id": rid}
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Honour an incoming request ID if provided by the client or
        # an upstream proxy / API gateway.
        request_id: str = request.headers.get(
            "X-Request-ID", str(uuid.uuid4())
        )

        # Attach to request.state — this is Starlette's per-request
        # state bag (like Flask's `g`).  Any downstream code that has
        # access to the request object can read this.
        request.state.request_id = request_id

        # Process the request through the remaining stack.
        response: Response = await call_next(request)

        # Echo the ID back in the response so the client can log it.
        response.headers["X-Request-ID"] = request_id

        return response


# ===========================================================================
# 3. LoggingMiddleware (BaseHTTPMiddleware)
# ===========================================================================
class LoggingMiddleware(BaseHTTPMiddleware):
    """
    Logs a single line per request with:
    - HTTP method (GET, POST, …)
    - Path (e.g., /items/42)
    - Response status code
    - Duration in milliseconds

    Example log line::

        INFO  | GET /items/42 → 200 (12.34 ms)

    In production, swap this for structured JSON logs (e.g., via structlog)
    so they are machine-parseable by your log aggregation system
    (Datadog, ELK, Splunk, etc.).

    Usage::

        app.add_middleware(LoggingMiddleware)
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Capture the start time.
        start_time: float = time.perf_counter()

        # Let the request flow through to the handler.
        response: Response = await call_next(request)

        # Calculate duration in milliseconds for readability.
        duration_ms: float = (time.perf_counter() - start_time) * 1000

        # Pull the request ID if RequestIDMiddleware has already set it.
        request_id: str = getattr(request.state, "request_id", "N/A")

        # Log the request summary.
        logger.info(
            "%s %s → %d (%.2f ms) [rid=%s]",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )

        return response


# ===========================================================================
# 4. RawASGITimingMiddleware (Pure ASGI — no BaseHTTPMiddleware)
# ===========================================================================
class RawASGITimingMiddleware:
    """
    A **pure ASGI middleware** that does the same thing as TimingMiddleware
    but without the overhead of BaseHTTPMiddleware.

    Why would you use this?
    -----------------------
    BaseHTTPMiddleware works by consuming the entire response body into
    memory before returning.  For large streaming responses this is
    wasteful and breaks streaming semantics.  A raw ASGI middleware
    intercepts the ``send`` callable directly, which means:

    * No buffering of the response body.
    * Works correctly with ``StreamingResponse``.
    * Slightly better performance for high-throughput services.

    How ASGI Works (Quick Primer)
    -----------------------------
    An ASGI app is a callable with the signature::

        async def app(scope, receive, send)

    - ``scope``: A dict describing the connection (type, path, headers…).
    - ``receive``: An async callable to receive incoming messages (request body chunks).
    - ``send``: An async callable to send outgoing messages (response start, body chunks).

    A middleware wraps the inner app and can modify scope, receive, and/or
    send before passing them along.

    Usage::

        app.add_middleware(RawASGITimingMiddleware)
    """

    def __init__(self, app: ASGIApp) -> None:
        """Store a reference to the next ASGI application in the chain."""
        self.app: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """
        The ASGI interface.  Called for every connection (HTTP, WebSocket,
        lifespan).  We only inject timing for HTTP requests.
        """
        # Non-HTTP scopes (like "lifespan" or "websocket") should pass
        # through untouched.
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time: float = time.perf_counter()

        async def send_with_timing(message: Message) -> None:
            """
            Intercept the ``http.response.start`` message to inject our
            custom header BEFORE the response headers are sent to the
            client.  The ``http.response.body`` message contains the
            actual body bytes and is sent after.
            """
            if message["type"] == "http.response.start":
                # Calculate process time at the moment headers are sent.
                process_time: float = time.perf_counter() - start_time

                # message["headers"] is a list of [name, value] byte pairs.
                # We need to convert to bytes because ASGI headers are raw.
                headers = list(message.get("headers", []))
                headers.append(
                    (b"x-process-time-asgi", f"{process_time:.6f}".encode())
                )
                message["headers"] = headers

            # Forward the (possibly modified) message to the client.
            await send(message)

        # Hand off to the next ASGI app, but with our custom send wrapper.
        await self.app(scope, receive, send_with_timing)
