# =============================================================================
# Chapter 6: Observability — OpenTelemetry Setup
# =============================================================================
#
# This module initializes the OpenTelemetry SDK for distributed tracing and
# metrics collection. It's called once at application startup.
#
# WHAT IS OPENTELEMETRY?
# ----------------------
# OpenTelemetry (OTel) is a vendor-neutral observability framework. It provides:
#   - A standard API for creating spans (trace segments) and metrics
#   - An SDK that implements the API with configurable exporters
#   - Auto-instrumentation libraries that trace popular frameworks automatically
#   - A wire protocol (OTLP) for sending data to backends
#
# WHY VENDOR-NEUTRAL MATTERS:
# ---------------------------
# If you instrument with Datadog's SDK, switching to New Relic requires rewriting
# all instrumentation. With OTel, you instrument once and switch backends by
# changing the exporter configuration. Your code never changes.
#
# THIS MODULE CONFIGURES:
# -----------------------
#   1. TracerProvider — creates and manages spans (trace segments)
#   2. MeterProvider — creates and manages metrics (counters, histograms, gauges)
#   3. OTLP Exporter — sends telemetry to the OTel Collector
#   4. Auto-instrumentation — automatic tracing for FastAPI and httpx
#   5. Custom metrics — application-specific counters, histograms, gauges
#
# ARCHITECTURE:
#
#   Your Code                          OTel SDK                    Backend
#   ─────────                          ────────                    ───────
#   tracer.start_span("op")  ──▶  TracerProvider  ──▶  BatchSpanProcessor
#                                                            │
#   meter.create_counter()   ──▶  MeterProvider   ──▶  PeriodicExportingMetricReader
#                                                            │
#                                                     OTLPExporter (gRPC)
#                                                            │
#                                                     OTel Collector
#                                                       │      │
#                                                    Jaeger  Prometheus
# =============================================================================

from __future__ import annotations

import os
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
    OTLPMetricExporter,
)
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
    OTLPSpanExporter,
)
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.metrics import (
    Counter,
    Histogram,
    UpDownCounter,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.logging_config import get_logger

log = get_logger(__name__)


# =============================================================================
# RESOURCE ATTRIBUTES
# =============================================================================
# A "Resource" in OTel describes the entity producing telemetry. These attributes
# appear on EVERY span and metric, so you can filter by service, version, or
# environment in Jaeger/Grafana.
#
# Standard attributes (from OTel semantic conventions):
#   - service.name: The logical name of your service (e.g., "order-service")
#   - service.version: The deployed version (e.g., "1.2.3" or a git SHA)
#   - deployment.environment: "production", "staging", "development"
#
# These are CRITICAL for multi-service systems. When you have 20 services sending
# traces to Jaeger, service.name is how you filter to just your service.
# =============================================================================


def _build_resource() -> Resource:
    """
    Build an OTel Resource with service metadata.

    The resource is attached to every span and metric. It answers the question:
    "Which service, version, and environment produced this telemetry?"

    These values come from environment variables so they can be set differently
    per deployment (dev, staging, prod) without code changes.
    """
    return Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "fastapi-observability-demo"),
            "service.version": os.getenv("SERVICE_VERSION", "0.1.0"),
            "deployment.environment": os.getenv("ENVIRONMENT", "development"),
            # Optional: helps identify the specific instance in a scaled-out deployment.
            "service.instance.id": os.getenv("HOSTNAME", "local"),
        }
    )


# =============================================================================
# TRACER PROVIDER SETUP
# =============================================================================
# The TracerProvider is the factory for Tracer instances. A Tracer creates spans.
#
# Key decision: BatchSpanProcessor vs SimpleSpanProcessor
#
#   SimpleSpanProcessor:
#     - Exports each span immediately when it ends
#     - Blocks the application thread until the export completes
#     - Good for: debugging, tests, CLI tools
#     - Bad for: production (adds latency to every request)
#
#   BatchSpanProcessor:
#     - Buffers spans and exports them in batches on a background thread
#     - NEVER blocks the application thread
#     - Configurable: batch size, export interval, queue size
#     - Good for: production (near-zero latency impact)
#     - Tradeoff: If the process crashes, buffered spans may be lost
#
# We use BatchSpanProcessor because in production, you NEVER want telemetry
# collection to add latency to user-facing requests.
# =============================================================================


def _create_tracer_provider(resource: Resource) -> TracerProvider:
    """
    Create and configure the TracerProvider with OTLP export.

    The OTLP exporter sends spans to the OpenTelemetry Collector using gRPC.
    The Collector then forwards them to Jaeger (or any other trace backend).

    Why export to a Collector instead of directly to Jaeger?
      1. Decoupling: Switch backends without code changes
      2. Buffering: Collector can retry if the backend is down
      3. Processing: Collector can sample, filter, and enrich spans
      4. Fan-out: Send to multiple backends from one pipeline
    """
    # Where to send spans. In Docker, this is the Collector container.
    # Locally, it defaults to localhost:4317 (standard OTLP gRPC port).
    otlp_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    # Create the gRPC exporter. We set insecure=True for local development.
    # In production, you'd use TLS (the default) or mTLS.
    exporter = OTLPSpanExporter(
        endpoint=otlp_endpoint,
        insecure=True,  # No TLS for local dev. Use TLS in production!
    )

    # Create the TracerProvider with the resource metadata.
    provider = TracerProvider(resource=resource)

    # Add the BatchSpanProcessor — this is the production-grade choice.
    provider.add_span_processor(
        BatchSpanProcessor(
            exporter,
            # Maximum number of spans buffered before forcing an export.
            # Default is 2048. If your service handles bursts, increase this.
            max_queue_size=2048,
            # Export buffered spans every 5 seconds (default).
            # Lower = faster visibility in Jaeger. Higher = fewer export calls.
            schedule_delay_millis=5000,
            # Maximum number of spans per export batch.
            # Larger batches are more efficient (fewer gRPC calls) but use more memory.
            max_export_batch_size=512,
            # Timeout for each export call. If the Collector is slow, we don't
            # want to buffer indefinitely.
            export_timeout_millis=30000,
        )
    )

    return provider


# =============================================================================
# METER PROVIDER SETUP
# =============================================================================
# The MeterProvider is the factory for Meter instances. A Meter creates metrics
# instruments (counters, histograms, gauges).
#
# Metrics are exported periodically (e.g., every 60 seconds) via OTLP to the
# Collector, which can forward them to Prometheus.
#
# Alternatively, you can use the Prometheus exporter to expose a /metrics
# endpoint that Prometheus scrapes directly.
# =============================================================================


def _create_meter_provider(resource: Resource) -> MeterProvider:
    """
    Create and configure the MeterProvider with OTLP export.

    Metrics are exported periodically to the OTel Collector. The Collector
    can then expose them to Prometheus via its Prometheus exporter.
    """
    otlp_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    metric_exporter = OTLPMetricExporter(
        endpoint=otlp_endpoint,
        insecure=True,
    )

    # PeriodicExportingMetricReader collects metrics and exports them on a timer.
    # The export_interval is how often metrics are pushed to the Collector.
    metric_reader = PeriodicExportingMetricReader(
        metric_exporter,
        # Export every 60 seconds. This is a reasonable default.
        # Lower = more granularity but more network traffic.
        # Higher = less traffic but coarser time resolution.
        export_interval_millis=60000,
    )

    return MeterProvider(
        resource=resource,
        metric_readers=[metric_reader],
    )


# =============================================================================
# APPLICATION METRICS
# =============================================================================
# These are the core metrics that every HTTP service should track.
# They implement the RED method:
#   - Rate: http_requests_total (counter)
#   - Errors: http_requests_total filtered by status >= 400 (same counter)
#   - Duration: http_request_duration_seconds (histogram)
#
# Plus an operational metric:
#   - active_requests (gauge via UpDownCounter)
#
# METRIC NAMING CONVENTIONS (from Prometheus best practices):
#   - Use snake_case
#   - Include the unit as a suffix: _seconds, _bytes, _total
#   - Counters should end with _total (e.g., http_requests_total)
#   - Use base units (seconds not milliseconds, bytes not kilobytes)
# =============================================================================


class AppMetrics:
    """
    Container for application-level metrics instruments.

    Why a class instead of module-level globals?
      - Testability: You can create a fresh instance for each test
      - Explicit initialization: Metrics are created when the telemetry system
        is set up, not at module import time
      - Grouping: All metrics are in one place, easy to review and maintain

    Usage:
        metrics = AppMetrics()
        metrics.request_counter.add(1, {"method": "GET", "path": "/api/orders"})
        metrics.request_duration.record(0.150, {"method": "GET", "status": 200})
    """

    def __init__(self) -> None:
        # Get a Meter — this is the factory for metric instruments.
        # The meter name typically matches the instrumentation scope.
        meter = metrics.get_meter("fastapi-observability-demo", "0.1.0")

        # =====================================================================
        # COUNTER: http_requests_total
        # =====================================================================
        # Counts the total number of HTTP requests handled.
        # Counters ONLY go up (monotonically increasing). They reset to zero
        # when the process restarts, and Prometheus handles this gracefully.
        #
        # To get the request RATE, use: rate(http_requests_total[5m])
        # To get error RATE: rate(http_requests_total{status="5xx"}[5m])
        # =====================================================================
        self.request_counter: Counter = meter.create_counter(
            name="http_requests_total",
            description="Total number of HTTP requests handled",
            unit="requests",
        )

        # =====================================================================
        # HISTOGRAM: http_request_duration_seconds
        # =====================================================================
        # Records the distribution of request durations.
        # Histograms bucket values into ranges, allowing you to compute
        # percentiles (p50, p95, p99) without storing every individual value.
        #
        # To get p99 latency: histogram_quantile(0.99, http_request_duration_seconds)
        #
        # UNIT: Always use seconds (not milliseconds). Prometheus conventions
        # use base units, and seconds with decimal precision is standard.
        # =====================================================================
        self.request_duration: Histogram = meter.create_histogram(
            name="http_request_duration_seconds",
            description="Duration of HTTP requests in seconds",
            unit="s",
        )

        # =====================================================================
        # UP-DOWN COUNTER (Gauge): active_requests
        # =====================================================================
        # Tracks the number of requests currently being processed.
        # Unlike a Counter, this can go UP and DOWN.
        #
        # OTel calls this an "UpDownCounter" rather than a "Gauge" because
        # OTel Gauges are for values you observe (like CPU temperature),
        # while UpDownCounters are for values you increment/decrement.
        #
        # Useful for:
        #   - Detecting request queuing (if active_requests > thread_pool_size)
        #   - Capacity planning (peak concurrent requests)
        #   - Circuit breaker triggers
        # =====================================================================
        self.active_requests: UpDownCounter = meter.create_up_down_counter(
            name="http_active_requests",
            description="Number of HTTP requests currently being processed",
            unit="requests",
        )

        # =====================================================================
        # BUSINESS METRIC: orders_processed_total
        # =====================================================================
        # Not all metrics are about HTTP requests. Business metrics track
        # domain-specific events. These are often the most valuable metrics
        # because they directly measure what the business cares about.
        #
        # Examples: orders placed, payments processed, users signed up,
        # emails sent, jobs completed
        # =====================================================================
        self.orders_processed: Counter = meter.create_counter(
            name="orders_processed_total",
            description="Total number of orders processed",
            unit="orders",
        )

        # =====================================================================
        # BUSINESS METRIC: order_amount_dollars
        # =====================================================================
        # Track the distribution of order amounts — useful for detecting
        # anomalies (sudden spike in $0 orders might indicate a pricing bug).
        # =====================================================================
        self.order_amount: Histogram = meter.create_histogram(
            name="order_amount_dollars",
            description="Distribution of order amounts in dollars",
            unit="dollars",
        )


# Module-level singleton — initialized by setup_telemetry().
# This is None until telemetry is set up, so code that accesses it before
# startup will get a clear error instead of silently using no-op metrics.
app_metrics: AppMetrics | None = None


# =============================================================================
# CUSTOM SPAN HELPER
# =============================================================================
# While auto-instrumentation handles HTTP spans, you'll often want to create
# spans for specific business operations to understand WHERE time is spent
# within a request handler.
# =============================================================================


def get_tracer(name: str = __name__) -> trace.Tracer:
    """
    Get an OpenTelemetry Tracer for creating custom spans.

    Args:
        name: Instrumentation scope name — typically __name__ (module path).
              This helps identify which module created a span, useful for
              debugging instrumentation issues.

    Usage:
        tracer = get_tracer(__name__)

        with tracer.start_as_current_span("process_order") as span:
            span.set_attribute("order.id", order_id)
            # ... do work ...
            span.add_event("validation_complete")
            # ... more work ...

    How spans nest:
        Spans automatically form a parent-child tree based on the call stack.
        If you create a span inside another span, the inner one becomes a child:

        with tracer.start_as_current_span("handle_request"):      # root
            with tracer.start_as_current_span("validate"):         #   child
                pass
            with tracer.start_as_current_span("process"):          #   child
                with tracer.start_as_current_span("db_query"):     #     grandchild
                    pass
    """
    return trace.get_tracer(name)


# =============================================================================
# AUTO-INSTRUMENTATION
# =============================================================================
# Auto-instrumentation automatically creates spans for supported libraries
# WITHOUT changing your application code. For FastAPI, this means every
# HTTP request gets a span with method, route, status code, etc.
#
# For httpx, every outbound HTTP call gets a span and propagates the
# trace context (traceparent header) to the downstream service. This is
# how distributed tracing works across service boundaries.
# =============================================================================


def _instrument_fastapi(app: Any) -> None:
    """
    Auto-instrument FastAPI for tracing.

    This wraps every route handler with a span. The span includes:
      - HTTP method (GET, POST, etc.)
      - Route pattern (/api/orders/{order_id})
      - Status code (200, 404, 500)
      - Client IP address
      - User-Agent header

    You get all of this for FREE — no code changes to your route handlers.
    """
    FastAPIInstrumentor.instrument_app(app)
    log.info("fastapi_instrumented", _always_log=True)


def _instrument_httpx() -> None:
    """
    Auto-instrument httpx for tracing outbound HTTP calls.

    When your service calls another service via httpx, this instrumentation:
      1. Creates a span for the outbound call
      2. Injects the trace context (traceparent header) into the request
      3. Records the response status code on the span

    Step 2 is the magic of distributed tracing: the downstream service
    extracts the traceparent header and creates child spans under the
    SAME trace. In Jaeger, you see the full call chain across services.
    """
    HTTPXClientInstrumentor().instrument()
    log.info("httpx_instrumented", _always_log=True)


# =============================================================================
# MAIN SETUP FUNCTION
# =============================================================================


def setup_telemetry(app: Any | None = None) -> AppMetrics:
    """
    Initialize the complete OpenTelemetry telemetry stack.

    Call this ONCE during application startup (in your lifespan handler).
    It sets up:
      1. Resource with service metadata
      2. TracerProvider with OTLP export (for distributed tracing)
      3. MeterProvider with OTLP export (for metrics)
      4. Auto-instrumentation for FastAPI and httpx
      5. Application metrics instruments

    Args:
        app: The FastAPI application instance. If provided, FastAPI will
             be auto-instrumented for tracing. Pass None for unit tests.

    Returns:
        AppMetrics instance with all metric instruments.

    Why this is a function and not module-level init:
        Module-level initialization runs at import time, which is unpredictable.
        Explicit initialization in the lifespan handler ensures:
          1. Configuration (env vars) is available
          2. The app instance exists for instrumentation
          3. Startup order is deterministic
          4. Tests can control when/if telemetry is initialized
    """
    global app_metrics

    resource = _build_resource()

    # =========================================================================
    # Set up tracing
    # =========================================================================
    tracer_provider = _create_tracer_provider(resource)

    # Register as the global TracerProvider.
    # After this, trace.get_tracer() anywhere in the codebase will use this provider.
    trace.set_tracer_provider(tracer_provider)

    log.info(
        "tracer_provider_initialized",
        exporter="otlp",
        endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"),
        _always_log=True,
    )

    # =========================================================================
    # Set up metrics
    # =========================================================================
    meter_provider = _create_meter_provider(resource)

    # Register as the global MeterProvider.
    metrics.set_meter_provider(meter_provider)

    log.info("meter_provider_initialized", exporter="otlp", _always_log=True)

    # =========================================================================
    # Auto-instrument libraries
    # =========================================================================
    if app is not None:
        _instrument_fastapi(app)

    _instrument_httpx()

    # =========================================================================
    # Create application metrics
    # =========================================================================
    app_metrics = AppMetrics()

    log.info("telemetry_setup_complete", _always_log=True)

    return app_metrics


def shutdown_telemetry() -> None:
    """
    Gracefully shut down telemetry providers.

    This flushes any buffered spans/metrics before the process exits.
    Without this, you may lose the last few seconds of telemetry data.

    Call this in your lifespan handler's shutdown phase.
    """
    tracer_provider = trace.get_tracer_provider()
    if isinstance(tracer_provider, TracerProvider):
        tracer_provider.shutdown()
        log.info("tracer_provider_shutdown", _always_log=True)

    meter_provider = metrics.get_meter_provider()
    if isinstance(meter_provider, MeterProvider):
        meter_provider.shutdown()
        log.info("meter_provider_shutdown", _always_log=True)
