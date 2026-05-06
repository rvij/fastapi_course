# =============================================================================
# Chapter 6: Observability — Health Check System
# =============================================================================
#
# Health checks are HTTP endpoints that report the operational status of your
# application. Orchestrators (Kubernetes, ECS, Docker Swarm) call these
# endpoints to decide whether to:
#   - Route traffic to this instance (readiness)
#   - Restart this instance (liveness)
#   - Wait for initialization to complete (startup)
#
# THE THREE PROBES — WHEN EACH FIRES:
# ====================================
#
#   STARTUP PROBE:
#     When: During initial boot, before liveness/readiness are checked.
#     Purpose: Allow slow-starting apps time to initialize (DB migrations,
#              cache warming, ML model loading) without being killed.
#     On failure: After failureThreshold × periodSeconds, Kubernetes kills
#                 the pod (assumes startup is stuck/broken).
#     After success: Startup probe stops. Liveness and readiness begin.
#
#   LIVENESS PROBE:
#     When: Continuously, after startup probe succeeds.
#     Purpose: Detect if the process is deadlocked, frozen, or fundamentally
#              broken in a way that only a restart can fix.
#     On failure: Kubernetes KILLS and RESTARTS the pod.
#     CRITICAL RULE: NEVER check external dependencies (DB, Redis) here!
#       If the DB goes down and all pods' liveness checks fail, Kubernetes
#       restarts ALL pods simultaneously → cascading failure.
#
#   READINESS PROBE:
#     When: Continuously, after startup probe succeeds.
#     Purpose: Determine if this instance can currently handle traffic.
#     On failure: Kubernetes REMOVES the pod from the Service (load balancer).
#                 The pod keeps running — it's just not receiving new requests.
#                 When it becomes ready again, it's re-added automatically.
#     This IS where you check dependencies: DB connectivity, Redis, external APIs.
#
# RESPONSE FORMAT:
# ================
# We return a structured JSON response with:
#   - Overall status: "healthy", "degraded", or "unhealthy"
#   - Per-component status: each dependency's individual status
#   - HTTP status code: 200 for healthy/degraded, 503 for unhealthy
#
# Why 200 for "degraded"?
#   A degraded service CAN still handle traffic (maybe the cache is down but
#   the DB is fine). We want Kubernetes to keep sending traffic, but we want
#   alerts to fire. The response body tells operators about the degradation;
#   the 200 status code tells Kubernetes to keep routing.
# =============================================================================

from __future__ import annotations

import asyncio
import time
from enum import Enum
from typing import Any, Callable, Awaitable

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from app.logging_config import get_logger

log = get_logger(__name__)

# Create a dedicated router for health endpoints.
# Using a separate router keeps health checks organized and makes it clear
# these are infrastructure endpoints, not business API endpoints.
router = APIRouter(
    prefix="/health",
    tags=["health"],
)


# =============================================================================
# DATA MODELS
# =============================================================================


class HealthStatus(str, Enum):
    """
    The three possible states of a health check.

    HEALTHY:   Everything is working normally.
    DEGRADED:  The service is operational but some components have issues.
               Example: Redis cache is down, but the DB is fine. Requests
               will be slower (no caching) but will still succeed.
    UNHEALTHY: The service cannot function. Example: Database is unreachable
               and the service can't serve any requests.
    """

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


class ComponentHealth(BaseModel):
    """Status of a single dependency/component."""

    name: str = Field(description="Component name (e.g., 'database', 'redis')")
    status: HealthStatus = Field(description="Component's current status")
    # Response time tells operators if a dependency is slow (even if "healthy").
    response_time_ms: float | None = Field(
        default=None,
        description="Time taken to check this component, in milliseconds",
    )
    details: str | None = Field(
        default=None,
        description="Human-readable details (error message, version, etc.)",
    )


class HealthResponse(BaseModel):
    """
    Aggregated health response returned by the health endpoints.

    The overall status is the WORST status among all components:
      - All healthy → HEALTHY
      - Any degraded (but none unhealthy) → DEGRADED
      - Any unhealthy → UNHEALTHY
    """

    status: HealthStatus = Field(description="Overall application status")
    # ISO 8601 timestamp of when this check was performed.
    timestamp: str = Field(description="When this health check was performed")
    # Version helps operators verify which version is deployed.
    version: str = Field(default="0.1.0", description="Application version")
    # Individual component statuses.
    components: list[ComponentHealth] = Field(
        default_factory=list,
        description="Status of each dependency",
    )
    # Total time for the health check itself (all components checked in parallel).
    total_check_time_ms: float | None = Field(
        default=None,
        description="Total time for all health checks",
    )


# =============================================================================
# HEALTH CHECK REGISTRY
# =============================================================================
# Instead of hardcoding health checks, we use a registry pattern.
# Each health check is a callable that returns a ComponentHealth.
# This makes it easy to:
#   - Add new checks without modifying existing code
#   - Test individual checks in isolation
#   - Configure different checks for different environments
# =============================================================================

# Type alias for a health check function.
# It's async because health checks often involve I/O (DB ping, HTTP call).
HealthCheckFunc = Callable[[], Awaitable[ComponentHealth]]

# Registry of health check functions for the readiness probe.
_readiness_checks: list[HealthCheckFunc] = []


def register_health_check(check: HealthCheckFunc) -> HealthCheckFunc:
    """
    Register a health check function for the readiness probe.

    Usage:
        @register_health_check
        async def check_database() -> ComponentHealth:
            # ... check database connectivity ...
            return ComponentHealth(name="database", status=HealthStatus.HEALTHY)

    Or imperatively:
        register_health_check(check_database)

    Health checks are run in PARALLEL during the readiness probe, so they should
    have individual timeouts to prevent one slow check from blocking all others.
    """
    _readiness_checks.append(check)
    return check


# =============================================================================
# APPLICATION STATE
# =============================================================================
# Track whether the application has completed startup initialization.
# This is used by the startup probe.
# =============================================================================

_startup_complete: bool = False
_startup_error: str | None = None


def mark_startup_complete() -> None:
    """
    Mark the application as having completed startup.

    Call this at the END of your lifespan handler's startup phase, AFTER:
      - Database connections are established
      - Caches are warmed
      - Background tasks are started
      - Telemetry is initialized

    Until this is called, the startup probe will return 503.
    """
    global _startup_complete
    _startup_complete = True
    log.info("startup_marked_complete", _always_log=True)


def mark_startup_failed(error: str) -> None:
    """
    Mark startup as failed with an error message.

    Call this if a critical initialization step fails. The startup probe
    will return 503 with the error details, and Kubernetes will eventually
    restart the pod (after failureThreshold is exceeded).
    """
    global _startup_error
    _startup_error = error
    log.error("startup_failed", error=error, _always_log=True)


# =============================================================================
# EXAMPLE HEALTH CHECKS
# =============================================================================
# These demonstrate the pattern for real health checks. In a production app,
# you'd replace these with actual database pings, Redis PING commands,
# and HTTP calls to required external services.
# =============================================================================

# Configurable timeout for individual health checks (in seconds).
# If a check takes longer than this, it's considered unhealthy.
# This prevents one slow dependency from making the entire health check slow.
HEALTH_CHECK_TIMEOUT = 5.0


@register_health_check
async def check_database() -> ComponentHealth:
    """
    Check database connectivity.

    In a real application, this would execute a simple query like:
        SELECT 1
    or use your ORM's connection health check:
        await database.execute("SELECT 1")

    We simulate this with a sleep to demonstrate the pattern.

    IMPORTANT: Use a dedicated connection for health checks, NOT a connection
    from the main pool. If the pool is exhausted (which is a real problem),
    the health check should still be able to connect and report the issue.
    """
    start = time.monotonic()
    try:
        # Simulate a database ping with a small delay.
        # In production, replace with: await db.execute("SELECT 1")
        await asyncio.sleep(0.01)  # Simulated 10ms query

        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="database",
            status=HealthStatus.HEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details="Connected to PostgreSQL 15.4",
        )
    except asyncio.TimeoutError:
        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="database",
            status=HealthStatus.UNHEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details="Connection timed out",
        )
    except Exception as exc:
        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="database",
            status=HealthStatus.UNHEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details=f"Connection failed: {exc}",
        )


@register_health_check
async def check_redis() -> ComponentHealth:
    """
    Check Redis connectivity.

    Redis is often used as a cache, so if it's down, the service might be
    DEGRADED (slower, but still functional) rather than UNHEALTHY.

    The distinction matters:
      - UNHEALTHY → Kubernetes removes from load balancer
      - DEGRADED → Keep serving traffic, but alert operators

    In production, replace with: await redis.ping()
    """
    start = time.monotonic()
    try:
        # Simulate a Redis PING with a small delay.
        await asyncio.sleep(0.005)  # Simulated 5ms ping

        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="redis",
            status=HealthStatus.HEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details="PONG (Redis 7.2)",
        )
    except Exception as exc:
        elapsed_ms = (time.monotonic() - start) * 1000
        # Redis is a cache — if it's down, we're degraded, not dead.
        return ComponentHealth(
            name="redis",
            status=HealthStatus.DEGRADED,
            response_time_ms=round(elapsed_ms, 2),
            details=f"Redis unavailable: {exc}. Falling back to direct DB queries.",
        )


@register_health_check
async def check_external_api() -> ComponentHealth:
    """
    Check connectivity to a required external API.

    For an external API that your service DEPENDS on (e.g., a payment gateway),
    the check might be an HTTP HEAD request to their health endpoint.

    For an OPTIONAL external API (e.g., an analytics service), use DEGRADED
    instead of UNHEALTHY on failure.

    IMPORTANT: Set aggressive timeouts for external checks. You don't want
    a slow third-party API to make YOUR health check slow (which could cause
    Kubernetes to think YOUR pod is unhealthy).
    """
    start = time.monotonic()
    try:
        # Simulate an HTTP call to an external API health endpoint.
        # In production: response = await httpx_client.head("https://api.example.com/health")
        await asyncio.sleep(0.015)  # Simulated 15ms HTTP call

        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="external_api",
            status=HealthStatus.HEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details="External API reachable (200 OK)",
        )
    except Exception as exc:
        elapsed_ms = (time.monotonic() - start) * 1000
        return ComponentHealth(
            name="external_api",
            status=HealthStatus.UNHEALTHY,
            response_time_ms=round(elapsed_ms, 2),
            details=f"External API unreachable: {exc}",
        )


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def _get_timestamp() -> str:
    """Get current time in ISO 8601 format."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _aggregate_status(components: list[ComponentHealth]) -> HealthStatus:
    """
    Compute the overall status from individual component statuses.

    The overall status is the WORST status among all components:
      - If ANY component is UNHEALTHY → overall is UNHEALTHY
      - If ANY component is DEGRADED (but none unhealthy) → overall is DEGRADED
      - If ALL components are HEALTHY → overall is HEALTHY
      - If no components → HEALTHY (nothing to check = nothing wrong)
    """
    if not components:
        return HealthStatus.HEALTHY

    statuses = {c.status for c in components}

    if HealthStatus.UNHEALTHY in statuses:
        return HealthStatus.UNHEALTHY
    if HealthStatus.DEGRADED in statuses:
        return HealthStatus.DEGRADED
    return HealthStatus.HEALTHY


async def _run_checks_with_timeout(
    checks: list[HealthCheckFunc],
    timeout: float = HEALTH_CHECK_TIMEOUT,
) -> list[ComponentHealth]:
    """
    Run all health checks in parallel with a per-check timeout.

    Running checks in parallel is important because health checks involve I/O.
    If you check DB, Redis, and an external API sequentially, each taking 50ms,
    the total is 150ms. In parallel, it's ~50ms.

    Each check has an individual timeout. If a check takes too long, it's
    marked as unhealthy with a timeout error, rather than blocking all
    other checks.
    """
    results: list[ComponentHealth] = []

    async def run_single_check(check: HealthCheckFunc) -> ComponentHealth:
        """Run a single check with timeout protection."""
        try:
            return await asyncio.wait_for(check(), timeout=timeout)
        except asyncio.TimeoutError:
            return ComponentHealth(
                name=check.__name__.replace("check_", ""),
                status=HealthStatus.UNHEALTHY,
                response_time_ms=timeout * 1000,
                details=f"Health check timed out after {timeout}s",
            )
        except Exception as exc:
            return ComponentHealth(
                name=check.__name__.replace("check_", ""),
                status=HealthStatus.UNHEALTHY,
                details=f"Health check raised exception: {exc}",
            )

    # Run ALL checks concurrently using asyncio.gather.
    results = await asyncio.gather(*[run_single_check(c) for c in checks])

    return list(results)


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.get(
    "/live",
    response_model=HealthResponse,
    summary="Liveness probe",
    description=(
        "Indicates whether the process is running and not deadlocked. "
        "Used by Kubernetes liveness probe. Does NOT check external dependencies. "
        "If this fails, the pod should be restarted."
    ),
)
async def liveness() -> HealthResponse:
    """
    Liveness probe: "Is this process alive?"

    This check is intentionally MINIMAL:
      - No database checks
      - No Redis checks
      - No external API checks
      - No heavy computation

    Why? Because if liveness checks external dependencies and that dependency
    goes down, Kubernetes restarts ALL pods. Restarting doesn't fix the
    dependency — it just causes a cascading failure.

    The only thing this checks is: "Can this process handle an HTTP request
    and return a response?" If it can, the process is alive.

    If the process is truly stuck (deadlocked, out of memory, infinite loop),
    it won't be able to respond to this endpoint, and Kubernetes will restart it.
    """
    return HealthResponse(
        status=HealthStatus.HEALTHY,
        timestamp=_get_timestamp(),
        components=[],  # No components checked — intentionally empty.
    )


@router.get(
    "/ready",
    response_model=HealthResponse,
    summary="Readiness probe",
    description=(
        "Indicates whether the application can serve traffic. "
        "Checks all dependencies (database, cache, external APIs). "
        "If this fails, the pod is removed from the load balancer but NOT restarted."
    ),
)
async def readiness(response: Response) -> HealthResponse:
    """
    Readiness probe: "Can this instance handle traffic right now?"

    This check verifies ALL dependencies:
      - Database connectivity
      - Redis connectivity
      - External API availability

    Checks run in PARALLEL with individual timeouts.

    On failure (503): Kubernetes removes this pod from the Service (load balancer).
    The pod keeps running and will be re-added once it becomes ready again.
    This is SAFE — unlike liveness, readiness failure doesn't cause a restart.

    Use case: During a database failover, pods become un-ready. Kubernetes stops
    sending them traffic. Once the new DB primary is up, pods become ready again
    and traffic resumes. No restarts needed.
    """
    start = time.monotonic()

    # Run all registered health checks in parallel.
    components = await _run_checks_with_timeout(_readiness_checks)

    total_time_ms = (time.monotonic() - start) * 1000
    overall_status = _aggregate_status(components)

    # Set HTTP status code based on overall health.
    # 200 = healthy or degraded (can still serve traffic)
    # 503 = unhealthy (cannot serve traffic → remove from LB)
    if overall_status == HealthStatus.UNHEALTHY:
        response.status_code = 503
        log.warning(
            "readiness_check_unhealthy",
            components=[c.model_dump() for c in components],
            total_check_time_ms=round(total_time_ms, 2),
        )
    else:
        response.status_code = 200

    return HealthResponse(
        status=overall_status,
        timestamp=_get_timestamp(),
        components=components,
        total_check_time_ms=round(total_time_ms, 2),
    )


@router.get(
    "/startup",
    response_model=HealthResponse,
    summary="Startup probe",
    description=(
        "Indicates whether the application has completed initialization. "
        "Kubernetes checks this during startup and won't run liveness/readiness "
        "probes until this succeeds. Allows time for slow startup tasks."
    ),
)
async def startup(response: Response) -> HealthResponse:
    """
    Startup probe: "Has the application finished initializing?"

    This is checked FIRST by Kubernetes, before liveness and readiness probes
    begin. It gives slow-starting applications time to initialize.

    Use cases for slow startup:
      - Database migrations (may take 30+ seconds)
      - Cache warming (loading frequently-accessed data)
      - ML model loading (may take minutes for large models)
      - Connection pool initialization

    After this probe succeeds ONCE, Kubernetes stops checking it and switches
    to the liveness and readiness probes.

    The mark_startup_complete() function should be called at the end of your
    lifespan handler's startup phase.
    """
    if _startup_error:
        response.status_code = 503
        return HealthResponse(
            status=HealthStatus.UNHEALTHY,
            timestamp=_get_timestamp(),
            components=[
                ComponentHealth(
                    name="startup",
                    status=HealthStatus.UNHEALTHY,
                    details=f"Startup failed: {_startup_error}",
                )
            ],
        )

    if not _startup_complete:
        response.status_code = 503
        return HealthResponse(
            status=HealthStatus.UNHEALTHY,
            timestamp=_get_timestamp(),
            components=[
                ComponentHealth(
                    name="startup",
                    status=HealthStatus.UNHEALTHY,
                    details="Application is still initializing...",
                )
            ],
        )

    return HealthResponse(
        status=HealthStatus.HEALTHY,
        timestamp=_get_timestamp(),
        components=[
            ComponentHealth(
                name="startup",
                status=HealthStatus.HEALTHY,
                details="Initialization complete",
            )
        ],
    )
