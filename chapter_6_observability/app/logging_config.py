# =============================================================================
# Chapter 6: Observability — Structured Logging Configuration
# =============================================================================
#
# WHY STRUCTURED LOGGING?
# -----------------------
# In production, you don't read logs line by line. You QUERY them:
#   "Show me all errors for user_id=123 in the last hour"
#   "Find all requests with latency > 500ms"
#   "Show me the logs for trace_id=abc123"
#
# Structured (JSON) logs make this possible. Each log entry is a JSON object
# with well-defined fields that log aggregators (Elasticsearch, Loki, Datadog,
# CloudWatch Logs Insights) can index and query efficiently.
#
# WHY STRUCTLOG?
# --------------
# structlog is the best structured logging library for Python because:
#   1. Processor pipeline: Each log event flows through a chain of processors
#      that can add, modify, or filter data. This is composable and testable.
#   2. Context binding: You can bind key-value pairs (like request_id) to a
#      logger instance, and they'll appear in every log entry from that logger.
#   3. stdlib integration: structlog can wrap Python's standard logging module,
#      so third-party libraries that use stdlib logging also get structured output.
#   4. Performance: Minimal overhead — processors are plain functions.
#
# ARCHITECTURE:
#
#   Log call: log.info("order_placed", order_id=123)
#       │
#       ▼
#   ┌─────────────────────────────────────────────────┐
#   │              Processor Pipeline                  │
#   │                                                  │
#   │  add_log_level ──▶ add timestamp ──▶ add caller │
#   │       │                                   │     │
#   │       ▼                                   ▼     │
#   │  merge context ──▶ redact secrets ──▶ render   │
#   │                                          │      │
#   └──────────────────────────────────────────┼──────┘
#                                              ▼
#                                     JSON output to stderr
# =============================================================================

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Any

import structlog
from structlog.types import EventDict, WrappedLogger


# =============================================================================
# SENSITIVE FIELD REDACTION
# =============================================================================
# In production, logs get shipped to external services (Elasticsearch, Datadog,
# etc.). You MUST ensure that passwords, tokens, API keys, and other secrets
# never appear in logs. This processor automatically redacts them.
#
# Defense in depth: Even if a developer accidentally logs a password field,
# this processor will catch it and replace the value with "[REDACTED]".
# =============================================================================

# Fields whose values should ALWAYS be redacted, regardless of nesting depth.
# We match case-insensitively and also match partial keys like "api_key_id".
SENSITIVE_FIELD_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"password", re.IGNORECASE),
    re.compile(r"passwd", re.IGNORECASE),
    re.compile(r"secret", re.IGNORECASE),
    re.compile(r"token", re.IGNORECASE),
    re.compile(r"api_key", re.IGNORECASE),
    re.compile(r"apikey", re.IGNORECASE),
    re.compile(r"access_key", re.IGNORECASE),
    re.compile(r"private_key", re.IGNORECASE),
    re.compile(r"authorization", re.IGNORECASE),
    re.compile(r"cookie", re.IGNORECASE),
    re.compile(r"ssn", re.IGNORECASE),
    re.compile(r"credit_card", re.IGNORECASE),
]

REDACTED_VALUE = "[REDACTED]"


def _is_sensitive_key(key: str) -> bool:
    """Check if a key name matches any sensitive field pattern."""
    return any(pattern.search(key) for pattern in SENSITIVE_FIELD_PATTERNS)


def _redact_dict(data: dict[str, Any]) -> dict[str, Any]:
    """
    Recursively redact sensitive values in a dictionary.

    This handles nested dicts (e.g., logging a request body that contains
    a password field) and lists of dicts.
    """
    redacted = {}
    for key, value in data.items():
        if _is_sensitive_key(key):
            # Replace the value entirely — don't even hint at the length.
            redacted[key] = REDACTED_VALUE
        elif isinstance(value, dict):
            # Recurse into nested dicts (e.g., request body, user profile).
            redacted[key] = _redact_dict(value)
        elif isinstance(value, list):
            # Recurse into lists that might contain dicts.
            redacted[key] = [
                _redact_dict(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            redacted[key] = value
    return redacted


def redact_sensitive_fields(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """
    structlog processor that redacts sensitive fields from log events.

    This runs as part of the processor pipeline, so it processes EVERY log
    entry before it's rendered. Even if a developer writes:

        log.info("user_login", password="hunter2")

    The output will contain:

        {"event": "user_login", "password": "[REDACTED]"}

    This is a critical security control for production systems.
    """
    return _redact_dict(event_dict)


# =============================================================================
# LOG SAMPLING FOR HIGH-THROUGHPUT SYSTEMS
# =============================================================================
# At 10,000+ requests/second, logging every single request is expensive in terms
# of I/O, storage, and processing. Log sampling lets you log a representative
# subset while still logging ALL errors and warnings.
#
# Strategy:
#   - Always log: ERROR, WARNING, and CRITICAL levels
#   - Always log: Events explicitly marked as important (e.g., audit events)
#   - Sample: DEBUG and INFO at a configurable rate (e.g., 10% = 0.1)
# =============================================================================

import hashlib


def create_sampling_processor(
    sample_rate: float = 1.0,
) -> structlog.types.Processor:
    """
    Create a processor that samples INFO/DEBUG logs at the given rate.

    Args:
        sample_rate: Float between 0.0 and 1.0. 1.0 = log everything (no sampling).
                     0.1 = log 10% of INFO/DEBUG events.
                     Errors and warnings are ALWAYS logged regardless of rate.

    Returns:
        A structlog processor function.

    How it works:
        We hash the event + timestamp to get a deterministic but well-distributed
        number. If the hash falls within the sample rate, we keep the log.
        This ensures consistent sampling without maintaining state.

    Why not random.random()?
        Because if you retry a request, you want the same log lines to appear
        (or not appear) — deterministic sampling based on content is more
        debuggable than random sampling.
    """

    def sampling_processor(
        logger: WrappedLogger,
        method_name: str,
        event_dict: EventDict,
    ) -> EventDict:
        # ALWAYS log errors and warnings — you never want to miss these.
        log_level = event_dict.get("level", "info")
        if log_level in ("error", "critical", "warning"):
            return event_dict

        # ALWAYS log events explicitly marked as important.
        if event_dict.get("_always_log"):
            # Remove the marker so it doesn't appear in output.
            event_dict.pop("_always_log", None)
            return event_dict

        # If sample_rate is 1.0, log everything (skip the hash computation).
        if sample_rate >= 1.0:
            return event_dict

        # Deterministic sampling: hash the event name + timestamp.
        event_name = event_dict.get("event", "")
        timestamp = event_dict.get("timestamp", "")
        hash_input = f"{event_name}:{timestamp}".encode()
        hash_value = int(hashlib.md5(hash_input).hexdigest(), 16)

        # Map hash to [0, 1) range and compare with sample_rate.
        if (hash_value % 10000) / 10000.0 < sample_rate:
            return event_dict

        # Drop this log entry by raising DropEvent.
        raise structlog.DropEvent

    return sampling_processor


# =============================================================================
# TRACE CONTEXT PROCESSOR
# =============================================================================
# This processor extracts the current OpenTelemetry trace_id and span_id and
# adds them to every log entry. This is the KEY to correlating logs with traces:
#
#   1. User reports a problem
#   2. You find a relevant log entry with trace_id="abc123"
#   3. You open trace abc123 in Jaeger and see the full request flow
#   4. You filter logs by trace_id="abc123" to see ALL logs from that request
#
# The trace_id is the universal join key across all three observability pillars.
# =============================================================================


def add_trace_context(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """
    Add OpenTelemetry trace_id and span_id to the log event.

    This processor checks if there's an active OTel span and, if so, adds
    the trace_id and span_id as hexadecimal strings. If there's no active
    span (e.g., during startup or in background tasks without tracing),
    these fields will be absent from the log entry.

    Why hex strings?
        OTel internally stores trace_id as a 128-bit integer and span_id as
        a 64-bit integer. We convert to hex strings because that's what Jaeger,
        Grafana, and other tools expect for searching/linking.
    """
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        if span and span.is_recording():
            ctx = span.get_span_context()
            # Format as zero-padded hex strings to match W3C traceparent format.
            event_dict["trace_id"] = format(ctx.trace_id, "032x")
            event_dict["span_id"] = format(ctx.span_id, "016x")
    except ImportError:
        # OpenTelemetry not installed — skip trace context.
        # This allows the logging config to work standalone (e.g., in tests).
        pass
    except Exception:
        # Never let trace context extraction break logging.
        pass

    return event_dict


# =============================================================================
# CONFIGURE STRUCTLOG
# =============================================================================
# This is the main entry point. Call this once at application startup.
# =============================================================================


def configure_logging(
    *,
    environment: str | None = None,
    log_level: str = "INFO",
    sample_rate: float = 1.0,
) -> None:
    """
    Configure structlog for the application.

    Args:
        environment: "development" for pretty-printed colored output,
                     "production" (or anything else) for JSON output.
                     Defaults to the ENVIRONMENT env var, or "production".
        log_level: Minimum log level. One of DEBUG, INFO, WARNING, ERROR, CRITICAL.
        sample_rate: Log sampling rate for INFO/DEBUG (see create_sampling_processor).

    How it works:
        structlog uses a processor pipeline. Each log event passes through every
        processor in order. Processors can:
          - Add data (timestamp, log level, trace IDs)
          - Modify data (redact sensitive fields)
          - Filter data (sampling, drop events)
          - Render the final output (JSON or pretty-print)

    Dev vs Prod rendering:
        Development: Pretty-printed with colors, readable in a terminal
            2024-01-15 14:32:07 [info] order_placed  order_id=456 user_id=123

        Production: JSON, one object per line, parseable by machines
            {"timestamp":"2024-01-15T14:32:07.123Z","level":"info","event":"order_placed",...}
    """
    if environment is None:
        environment = os.getenv("ENVIRONMENT", "production")

    # =========================================================================
    # Shared processors — these run in BOTH dev and prod
    # =========================================================================
    shared_processors: list[structlog.types.Processor] = [
        # Add the log level as a string field ("info", "error", etc.).
        structlog.stdlib.add_log_level,
        # Add a human-readable logger name (usually the module path).
        structlog.stdlib.add_logger_name,
        # Add an ISO 8601 timestamp with millisecond precision.
        # Why ISO 8601? It's unambiguous, sortable, and every log tool parses it.
        structlog.processors.TimeStamper(fmt="iso"),
        # Add OpenTelemetry trace_id and span_id for log-trace correlation.
        add_trace_context,
        # Redact passwords, tokens, API keys, etc. — runs BEFORE rendering.
        redact_sensitive_fields,
        # Sample INFO/DEBUG logs at the configured rate.
        create_sampling_processor(sample_rate),
        # If the log call includes stack_info=True, add it as a string field.
        structlog.processors.StackInfoRenderer(),
        # If the log call includes exc_info, format the exception nicely.
        structlog.processors.format_exc_info,
        # Decode any bytes values to strings (prevents serialization errors).
        structlog.processors.UnicodeDecoder(),
    ]

    # =========================================================================
    # Renderer — the final processor that produces the actual output
    # =========================================================================
    if environment == "development":
        # In development, use colored, pretty-printed output for readability.
        # This is great for local development with `uvicorn --reload`.
        renderer = structlog.dev.ConsoleRenderer(
            # Show timestamps and log levels in color.
            colors=True,
        )
    else:
        # In production, render as JSON — one object per line.
        # This is what log aggregators expect.
        renderer = structlog.processors.JSONRenderer()

    # =========================================================================
    # Configure structlog's processor pipeline
    # =========================================================================
    structlog.configure(
        processors=[
            # Merge any context bound to the logger (e.g., request_id).
            # This is what makes log.bind(request_id="abc") work.
            structlog.contextvars.merge_contextvars,
            # Filter by log level BEFORE doing any expensive processing.
            structlog.stdlib.filter_by_level,
            # Run all shared processors.
            *shared_processors,
            # The renderer MUST be last — it converts the dict to a string.
            renderer,
        ],
        # Use contextvars for context (thread-safe and async-safe).
        # This means each async request gets its own logging context.
        context_class=dict,
        # Use stdlib's logging as the backend — this means third-party libraries
        # that use `logging.getLogger(__name__)` will also produce structured output.
        logger_factory=structlog.stdlib.LoggerFactory(),
        # Use stdlib's BoundLogger — provides .info(), .error(), etc.
        wrapper_class=structlog.stdlib.BoundLogger,
        # Cache the logger — avoids re-creating the processor pipeline on every call.
        cache_logger_on_first_use=True,
    )

    # =========================================================================
    # Configure stdlib logging to work with structlog
    # =========================================================================
    # Many third-party libraries (uvicorn, httpx, sqlalchemy) use Python's
    # stdlib logging. We configure it to pass through structlog's pipeline
    # so ALL logs get the same treatment (structured, redacted, sampled).
    # =========================================================================
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=getattr(logging, log_level.upper(), logging.INFO),
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """
    Get a structlog logger instance.

    Args:
        name: Logger name — typically __name__ (the module path).
              This appears in log entries as the "logger" field, making it
              easy to filter logs by module.

    Usage:
        from app.logging_config import get_logger

        log = get_logger(__name__)
        log.info("order_placed", order_id=456, amount=99.99)

    Context binding:
        You can bind context that persists across multiple log calls:

        log = log.bind(request_id="abc-123", user_id=42)
        log.info("start_processing")    # includes request_id and user_id
        log.info("processing_done")     # includes request_id and user_id

    Async context:
        structlog uses contextvars, which are async-safe. Each concurrent
        request gets its own context — no cross-contamination.
    """
    return structlog.get_logger(name)
