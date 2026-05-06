# =============================================================================
# Chapter 6: Observability — Observability Middleware
# =============================================================================
#
# This middleware sits in the request pipeline and handles the cross-cutting
# concerns of observability for EVERY request:
#
#   1. REQUEST ID: Generate/extract a unique ID for each request, bind it to
#      the log context so every log line from this request includes it.
#
#   2. TRACE CONTEXT: Extract the W3C traceparent header from incoming requests
#      (for distributed tracing) and inject it into responses.
#
#   3. STRUCTURED LOGGING: Log the start and completion of every request with
#      method, path, status code, duration, and trace correlation IDs.
#
#   4. METRICS: Record request count, latency histogram, and active requests
#      gauge for every request.
#
#   5. ERROR TRACKING: If a request fails with an exception, record the error
#      on the current span and log it with full context.
#
# WHY MIDDLEWARE?
# ===============
# These concerns apply to EVERY request. Putting them in middleware means:
#   - You don't need to add logging/metrics to every route handler
#   - It's impossible to forget to instrument a new endpoint
#   - The logic is in one place, tested once, applied everywhere
#
# ORDERING MATTERS:
# =================
# This middleware should be the OUTERMOST layer so it captures the full
# request lifecycle including time spent in other middleware.
#
# In FastAPI/Starlette, middleware is applied in REVERSE order of addition
# (LIFO), so add this FIRST to make it outermost:
#
#   app.add_middleware(ObservabilityMiddleware)   # added first = outermost
#   app.add_middleware(CORSMiddleware, ...)       # added second = inner
#
#   Request → [ObservabilityMiddleware] → [CORSMiddleware] → Route Handler
#   Response ← [ObservabilityMiddleware] ← [CORSMiddleware] ← Route Handler
# =============================================================================

from __future__ import annotations

import time
import uuid

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.logging_config import get_logger
from app.telemetry import app_metrics

# We import trace to access the current span for adding custom attributes
# and recording errors. The span itself is created by OTel's FastAPI
# auto-instrumentation — we just enrich it.
from opentelemetry import trace

log = get_logger(__name__)


# =============================================================================
# REQUEST ID HEADER
# =============================================================================
# The request ID tracks a specific request across all log entries in THIS service.
# It's distinct from trace_id:
#   - trace_id: spans multiple services (set by the first service in the chain)
#   - request_id: local to this service (or forwarded from API gateway)
#
# If the caller sends an X-Request-ID header (common in API gateways like
# Kong, Envoy, AWS ALB), we reuse it. Otherwise, we generate a UUID.
#
# We return the request_id in the response headers so the caller can reference
# it in support tickets: "I got an error, my request ID was abc-123."
# =============================================================================

REQUEST_ID_HEADER = "X-Request-ID"


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """
    Middleware that adds comprehensive observability to every HTTP request.

    For each request, it:
        1. Extracts or generates a request ID
        2. Binds request context to structlog (async-safe via contextvars)
        3. Logs request start with method, path, client info
        4. Tracks active request count (gauge)
        5. Delegates to the route handler
        6. Records request count and latency metrics
        7. Enriches the OTel span with custom attributes
        8. Logs request completion with status, duration, trace IDs
        9. Returns the request ID in response headers

    All of this happens transparently — route handlers don't need any changes.

    Usage:
        app = FastAPI()
        app.add_middleware(ObservabilityMiddleware)
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """
        Process a single request through the observability pipeline.

        This method wraps every request with logging, metrics, and trace
        enrichment. The try/except/finally ensures that metrics and logs
        are recorded even if the request handler throws an exception.
        """
        # =================================================================
        # STEP 1: Extract or generate request ID
        # =================================================================
        request_id = request.headers.get(REQUEST_ID_HEADER, str(uuid.uuid4()))

        # =================================================================
        # STEP 2: Bind context to structlog for this request
        # =================================================================
        # structlog.contextvars uses Python's contextvars module, which is
        # async-safe. Each concurrent async request gets its own context,
        # so there's no cross-contamination between requests.
        #
        # After this call, EVERY log.info/warning/error within this request's
        # call stack will automatically include request_id, method, and path.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=str(request.url.path),
            # Client IP for security auditing and debugging.
            # Behind a reverse proxy, use X-Forwarded-For instead.
            client_ip=request.client.host if request.client else "unknown",
        )

        # =================================================================
        # STEP 3: Log request start
        # =================================================================
        log.info(
            "request_started",
            # Include query string for debugging (but NOT in production if it
            # might contain sensitive data like API keys in URL params).
            query_string=str(request.url.query) if request.url.query else None,
            user_agent=request.headers.get("User-Agent"),
        )

        # =================================================================
        # STEP 4-7: Handle request with metrics tracking
        # =================================================================
        start_time = time.monotonic()
        status_code = 500  # Default in case the handler crashes.

        # Build metric attributes. We'll add status_code after the response.
        # Using a dict so we can add to it after the response is received.
        metric_attrs = {
            "http.method": request.method,
            "http.route": str(request.url.path),
        }

        try:
            # Increment active requests gauge.
            if app_metrics:
                app_metrics.active_requests.add(1, metric_attrs)

            # ─── Call the actual route handler ───
            response = await call_next(request)
            status_code = response.status_code

        except Exception as exc:
            # If the handler raises an exception that isn't caught by FastAPI's
            # exception handlers, we catch it here for instrumentation.
            status_code = 500

            # Record the error on the current OTel span.
            # This makes the span appear RED in Jaeger and includes the
            # exception details (type, message, stack trace).
            span = trace.get_current_span()
            if span and span.is_recording():
                span.set_status(
                    trace.StatusCode.ERROR,
                    description=str(exc),
                )
                # record_exception adds a span event with:
                #   - exception.type: "ValueError"
                #   - exception.message: "Invalid order ID"
                #   - exception.stacktrace: full traceback
                span.record_exception(exc)

            log.error(
                "request_exception",
                exception=str(exc),
                exception_type=type(exc).__name__,
                # exc_info=True tells structlog to capture the full traceback.
                exc_info=True,
            )

            # Re-raise so FastAPI's exception handlers can process it
            # (e.g., returning a proper 500 JSON response).
            raise

        finally:
            # =============================================================
            # This block runs whether the request succeeded or failed.
            # It records metrics and logs the request completion.
            # =============================================================
            duration_seconds = time.monotonic() - start_time
            duration_ms = duration_seconds * 1000

            # Compute status class for cardinality control in metrics.
            # Using exact status codes (200, 201, 204, 301, 400, 401, 403, 404, 500...)
            # creates high cardinality, which is expensive in Prometheus.
            # Status classes ("2xx", "4xx", "5xx") keep cardinality low while
            # still being useful for dashboards and alerts.
            status_class = f"{status_code // 100}xx"
            metric_attrs["http.status_code"] = status_code
            metric_attrs["http.status_class"] = status_class

            # Record metrics.
            if app_metrics:
                # Decrement active requests (matches the +1 in the try block).
                app_metrics.active_requests.add(-1, metric_attrs)
                # Increment the total request counter.
                app_metrics.request_counter.add(1, metric_attrs)
                # Record the request duration in the histogram.
                # Using seconds (not milliseconds) per Prometheus conventions.
                app_metrics.request_duration.record(duration_seconds, metric_attrs)

            # ─── Enrich the OTel span with custom attributes ───
            # Auto-instrumentation adds basic HTTP attributes (method, route, status).
            # We add extra attributes that are useful for debugging in Jaeger.
            span = trace.get_current_span()
            if span and span.is_recording():
                span.set_attribute("http.request_id", request_id)
                span.set_attribute("http.status_class", status_class)
                span.set_attribute("http.duration_ms", round(duration_ms, 2))

            # =============================================================
            # Log request completion — the most useful log line in the app
            # =============================================================
            # Choose log level based on status code:
            #   2xx, 3xx → info (normal operation)
            #   4xx → warning (client error, might indicate a bug in the client)
            #   5xx → error (server error, something we need to investigate)
            if status_code >= 500:
                log_fn = log.error
            elif status_code >= 400:
                log_fn = log.warning
            else:
                log_fn = log.info

            log_fn(
                "request_completed",
                status_code=status_code,
                status_class=status_class,
                duration_ms=round(duration_ms, 2),
            )

            # Clear the contextvars to prevent context leaking between requests.
            # Without this, a bound variable from request A could appear in
            # request B's logs if they run on the same async task.
            structlog.contextvars.clear_contextvars()

        # =================================================================
        # STEP 9: Add request_id to response headers
        # =================================================================
        response.headers[REQUEST_ID_HEADER] = request_id

        return response
