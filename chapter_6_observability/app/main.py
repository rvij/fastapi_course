# =============================================================================
# Chapter 6: Observability — Application Entry Point
# =============================================================================
#
# This is where everything comes together. This module:
#
#   1. Creates the FastAPI application
#   2. Configures structured logging (structlog)
#   3. Initializes OpenTelemetry (tracing + metrics)
#   4. Adds the observability middleware
#   5. Registers health check routes
#   6. Defines sample business endpoints that demonstrate all observability features
#
# STARTUP ORDER MATTERS:
# ======================
# We use FastAPI's lifespan handler to control initialization order:
#
#   1. Configure logging FIRST (so all subsequent startup logs are structured)
#   2. Initialize telemetry (TracerProvider, MeterProvider, auto-instrumentation)
#   3. Mark startup as complete (so the startup probe returns 200)
#   4. ... application runs ...
#   5. On shutdown: flush telemetry buffers (so we don't lose the last few spans)
#
# WHY LIFESPAN INSTEAD OF @app.on_event?
# =======================================
# @app.on_event("startup") and @app.on_event("shutdown") are deprecated in
# newer FastAPI. The lifespan context manager is the recommended approach:
#   - Cleaner: startup and shutdown logic in one place
#   - Resource management: use yield to ensure cleanup happens
#   - Type-safe: the lifespan state is available via request.state
# =============================================================================

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.health import mark_startup_complete, router as health_router
from app.logging_config import configure_logging, get_logger
from app.middleware.observability import ObservabilityMiddleware
from app.services.example_service import OrderService
from app.telemetry import get_tracer, setup_telemetry, shutdown_telemetry


# =============================================================================
# LIFESPAN HANDLER
# =============================================================================
# The lifespan handler runs once when the application starts up and once when
# it shuts down. Everything before `yield` is startup; everything after is shutdown.
# =============================================================================

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Application lifespan handler — manages startup and shutdown.

    Startup sequence:
        1. Configure structured logging
        2. Initialize OpenTelemetry (tracing + metrics)
        3. Mark startup as complete (for startup probe)

    Shutdown sequence:
        1. Flush and shut down telemetry providers

    Why this order?
        - Logging must be configured FIRST so that all subsequent operations
          (including telemetry setup) produce structured log output.
        - Telemetry must be initialized BEFORE the app starts handling requests
          so that the first request is traced.
        - Startup must be marked complete LAST so the startup probe only
          succeeds after everything is ready.
    """
    # =========================================================================
    # STARTUP
    # =========================================================================

    # Step 1: Configure structured logging.
    # After this, all log output is structured (JSON in prod, pretty in dev).
    environment = os.getenv("ENVIRONMENT", "development")
    log_level = os.getenv("LOG_LEVEL", "INFO")
    sample_rate = float(os.getenv("LOG_SAMPLE_RATE", "1.0"))

    configure_logging(
        environment=environment,
        log_level=log_level,
        sample_rate=sample_rate,
    )

    log = get_logger(__name__)
    log.info(
        "application_starting",
        environment=environment,
        log_level=log_level,
        log_sample_rate=sample_rate,
        _always_log=True,
    )

    # Step 2: Initialize OpenTelemetry.
    # This sets up TracerProvider, MeterProvider, and auto-instrumentation.
    # We pass the `app` instance so FastAPI gets auto-instrumented.
    try:
        setup_telemetry(app=app)
    except Exception as exc:
        # Telemetry failure should NOT prevent the app from starting.
        # The app can still serve requests — it just won't have tracing/metrics.
        log.error(
            "telemetry_setup_failed",
            error=str(exc),
            _always_log=True,
        )

    # Step 3: Mark startup as complete.
    # The startup probe (/health/startup) will return 200 after this.
    mark_startup_complete()

    log.info("application_started", _always_log=True)

    # ─── The application runs here ───
    yield

    # =========================================================================
    # SHUTDOWN
    # =========================================================================
    log = get_logger(__name__)
    log.info("application_shutting_down", _always_log=True)

    # Flush any buffered telemetry data before the process exits.
    # Without this, the last few seconds of spans/metrics may be lost.
    shutdown_telemetry()

    log.info("application_shutdown_complete", _always_log=True)


# =============================================================================
# CREATE THE APPLICATION
# =============================================================================

app = FastAPI(
    title="FastAPI Observability Demo",
    description=(
        "Chapter 6: Demonstrates structured logging, distributed tracing, "
        "metrics, and health checks using OpenTelemetry, structlog, and Prometheus."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# ─── Add observability middleware ───
# This must be added BEFORE other middleware (Starlette processes middleware in
# reverse order, so the first-added middleware is the outermost wrapper).
# The observability middleware wraps every request with:
#   - Request ID generation/propagation
#   - Structured logging (request start + completion)
#   - Metrics recording (count, latency, active requests)
#   - Span enrichment (custom attributes on the OTel span)
app.add_middleware(ObservabilityMiddleware)

# ─── Register health check routes ───
# These are infrastructure endpoints, not business API endpoints.
# /health/live   → liveness probe (is the process alive?)
# /health/ready  → readiness probe (can it serve traffic?)
# /health/startup → startup probe (has initialization completed?)
app.include_router(health_router)


# =============================================================================
# SERVICE INSTANCES
# =============================================================================
# In a real application, you'd use dependency injection (FastAPI's Depends())
# to provide service instances. For this demo, we use a module-level instance.
# =============================================================================

order_service = OrderService()

# Get a tracer for creating manual spans in the route handlers.
tracer = get_tracer(__name__)


# =============================================================================
# API ENDPOINTS
# =============================================================================
# These endpoints demonstrate how observability features work in practice.
# Each endpoint shows different aspects of instrumentation.
# =============================================================================


@app.get(
    "/",
    summary="Root endpoint",
    description="Simple health check that also demonstrates basic trace creation.",
)
async def root() -> dict[str, str]:
    """
    Root endpoint — returns a welcome message.

    This endpoint is automatically traced by OTel's FastAPI auto-instrumentation.
    You don't need to add any tracing code — just defining a route handler is enough.

    In Jaeger, you'll see a span:
        GET / [200] [~2ms]
    """
    return {
        "message": "FastAPI Observability Demo",
        "docs": "/docs",
        "health": "/health/ready",
    }


@app.get(
    "/api/orders",
    summary="List all orders",
    description="Lists all orders. Demonstrates automatic tracing and structured logging.",
)
async def list_orders() -> dict[str, list]:
    """
    List all orders.

    Observability features demonstrated:
        1. Auto-tracing: OTel creates a span for this HTTP handler automatically
        2. Service tracing: OrderService.list_orders creates its own child span
        3. DB tracing: The simulated DB query creates a grandchild span
        4. Structured logging: All log entries include trace_id, request_id, etc.
        5. Metrics: The middleware records request count and latency

    The trace in Jaeger will look like:
        GET /api/orders                    [0ms ────── 60ms]
          └── OrderService.list_orders     [2ms ── 55ms]
              └── db.query                 [5ms ── 50ms]
    """
    log = get_logger(__name__)
    log.info("listing_all_orders")

    orders = await order_service.list_orders()
    return {"orders": orders}


@app.get(
    "/api/orders/{order_id}",
    summary="Get order by ID",
    description=(
        "Retrieves a specific order. Demonstrates manual span creation, "
        "span events, span attributes, and structured logging."
    ),
)
async def get_order(order_id: int) -> dict:
    """
    Get a specific order by ID.

    Observability features demonstrated:
        1. Manual span creation in OrderService.get_order
        2. Span attributes: order.id, order.user_id, order.total_amount
        3. Span events: "order_retrieved" or "order_not_found"
        4. Structured logging with trace correlation
        5. HTTP 404 with proper logging (not an error, just "not found")

    The trace in Jaeger will look like:
        GET /api/orders/42                   [0ms ────── 80ms]
          └── OrderService.get_order         [2ms ── 75ms]
              └── db.query                   [5ms ── 50ms]
    """
    log = get_logger(__name__)
    log.info("getting_order", order_id=order_id)

    order = await order_service.get_order(order_id)

    if order is None:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

    return order


@app.post(
    "/api/orders/{order_id}/process",
    summary="Process an order",
    description=(
        "Processes an order through the full workflow: validate → check inventory "
        "→ charge payment → confirm. Demonstrates complex multi-span tracing, "
        "distributed tracing with external HTTP calls, business metrics, and "
        "exception handling."
    ),
)
async def process_order(order_id: int) -> dict:
    """
    Process an order through the full workflow.

    This is the most complex endpoint, demonstrating:
        1. Multi-step business workflow with nested spans
        2. Distributed tracing: outbound HTTP call to "inventory service"
        3. Business metrics: orders_processed counter, order_amount histogram
        4. Exception handling: validation errors recorded on spans
        5. Multiple span events marking workflow milestones

    The trace in Jaeger will look like:
        POST /api/orders/1/process                  [0ms ──────────────── 350ms]
          └── OrderService.process_order            [2ms ──────────────── 345ms]
              ├── OrderService.validate_order       [5ms ── 20ms]
              │   └── db.query                      [7ms ── 18ms]
              ├── OrderService.check_inventory      [25ms ──── 220ms]
              │   └── HTTP GET httpbin.org           [30ms ── 215ms]
              ├── OrderService.charge_payment       [225ms ── 310ms]
              └── OrderService.confirm_order        [315ms ── 340ms]
    """
    log = get_logger(__name__)
    log.info("processing_order_request", order_id=order_id)

    try:
        result = await order_service.process_order(order_id)
        return result
    except ValueError as exc:
        # ValueError from validation — this is a client error (400), not a server error.
        raise HTTPException(status_code=400, detail=str(exc))


@app.get(
    "/api/demo/error",
    summary="Trigger a simulated error",
    description=(
        "Intentionally raises an error to demonstrate how errors appear in "
        "traces, logs, and metrics."
    ),
)
async def demo_error() -> dict:
    """
    Intentionally trigger an error to see how it's captured.

    This endpoint demonstrates:
        1. Error recording on the OTel span (red in Jaeger)
        2. Exception details in the span (type, message, stack trace)
        3. Error logging with full traceback
        4. 5xx metrics increment

    Use this to verify your error tracking is working correctly.
    """
    log = get_logger(__name__)
    log.info("demo_error_triggered")

    # Create a manual span to show how errors are recorded.
    with tracer.start_as_current_span("demo_error_operation") as span:
        span.set_attribute("demo.purpose", "error_demonstration")
        raise RuntimeError(
            "This is a simulated error to demonstrate error tracking "
            "in traces, logs, and metrics."
        )


@app.get(
    "/api/demo/slow",
    summary="Simulate a slow endpoint",
    description=(
        "Simulates a slow response to demonstrate how latency appears in "
        "traces and metrics histograms."
    ),
)
async def demo_slow() -> dict:
    """
    Simulate a slow response.

    This endpoint demonstrates:
        1. How slow requests appear in traces (wide span in Jaeger)
        2. How latency is recorded in the histogram metric
        3. How to identify slow operations within a trace
        4. Why p99 latency alerts are more useful than average latency

    The delay is random between 500ms and 2000ms to show distribution in histograms.
    """
    import asyncio
    import random

    log = get_logger(__name__)

    delay = random.uniform(0.5, 2.0)
    log.info("slow_endpoint_called", simulated_delay_seconds=delay)

    with tracer.start_as_current_span("slow_operation") as span:
        span.set_attribute("delay.seconds", delay)
        span.set_attribute("delay.reason", "simulated_for_demo")
        await asyncio.sleep(delay)
        span.add_event("slow_operation_complete")

    return {
        "message": "This response was intentionally slow",
        "delay_seconds": round(delay, 2),
    }


# =============================================================================
# CUSTOM EXCEPTION HANDLER
# =============================================================================
# FastAPI's default exception handler returns JSON errors, but we want to ensure
# that unhandled exceptions are also properly logged and traced.
# =============================================================================


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc: Exception) -> JSONResponse:
    """
    Catch-all exception handler for unhandled errors.

    This ensures that:
        1. The error is logged with full context (trace_id, request_id, etc.)
        2. The user gets a clean JSON error response (not an HTML traceback)
        3. The OTel span is marked as errored (handled by the middleware)

    In production, you'd also send this to an error tracking service
    (Sentry, Bugsnag, etc.).
    """
    log = get_logger(__name__)
    log.error(
        "unhandled_exception",
        exception_type=type(exc).__name__,
        exception_message=str(exc),
        exc_info=True,
    )

    return JSONResponse(
        status_code=500,
        content={
            "detail": "Internal server error",
            # In production, don't leak exception details to the client.
            # Only include this in development/staging.
            "error_type": type(exc).__name__ if os.getenv("ENVIRONMENT") == "development" else None,
        },
    )
