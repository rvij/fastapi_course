# =============================================================================
# Chapter 6: Observability — Health Endpoint Tests
# =============================================================================
#
# These tests verify that the health check system works correctly.
#
# TESTING STRATEGY:
# ================
# Health checks are CRITICAL infrastructure. A broken health check can cause:
#   - False liveness failures → Kubernetes restarts healthy pods (outage)
#   - False readiness failures → All pods removed from LB (outage)
#   - Missing unhealthy detection → Traffic routed to broken pods (errors)
#
# We test:
#   1. Liveness endpoint always returns 200 (it checks nothing external)
#   2. Readiness with healthy dependencies returns 200
#   3. Readiness with degraded dependency returns 200 (degraded ≠ unhealthy)
#   4. Readiness with unhealthy dependency returns 503
#   5. Response structure matches the HealthResponse schema
#   6. Startup probe reflects initialization state
#
# TESTING APPROACH:
# ================
# We use FastAPI's TestClient which creates an in-process test server.
# This is fast (no network I/O) and reliable (no port conflicts).
#
# For health checks that depend on external services (DB, Redis), we
# override the health check registry with mock checks that return
# controlled responses. This lets us test each scenario deterministically.
# =============================================================================

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.health import (
    ComponentHealth,
    HealthStatus,
    HealthCheckFunc,
    _readiness_checks,
    mark_startup_complete,
    _startup_complete,
)


# =============================================================================
# FIXTURES
# =============================================================================


@pytest.fixture
def client():
    """
    Create a test client for the FastAPI application.

    We import the app here (not at module level) so that each test can
    modify the app's state independently.

    Note: We configure logging with environment="development" to get readable
    test output, and we mark startup as complete so the startup probe works.
    """
    from app.logging_config import configure_logging

    configure_logging(environment="development", log_level="WARNING")

    from app.main import app

    # Mark startup as complete for tests (normally done in the lifespan handler).
    mark_startup_complete()

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def reset_health_checks():
    """
    Save and restore the health check registry around each test.

    Tests that register mock health checks shouldn't affect other tests.
    This fixture ensures test isolation.
    """
    original_checks = _readiness_checks.copy()
    yield
    _readiness_checks.clear()
    _readiness_checks.extend(original_checks)


# =============================================================================
# MOCK HEALTH CHECKS
# =============================================================================
# These factory functions create mock health checks with controlled responses.
# Using factories (instead of fixed mocks) lets us parameterize the status
# and other fields for different test scenarios.
# =============================================================================


def make_healthy_check(name: str = "test_component") -> HealthCheckFunc:
    """Create a health check that always returns HEALTHY."""

    async def check() -> ComponentHealth:
        return ComponentHealth(
            name=name,
            status=HealthStatus.HEALTHY,
            response_time_ms=1.0,
            details="All systems operational",
        )

    # Set a nice name for the function (used in error messages).
    check.__name__ = f"check_{name}"
    return check


def make_degraded_check(name: str = "test_cache") -> HealthCheckFunc:
    """Create a health check that always returns DEGRADED."""

    async def check() -> ComponentHealth:
        return ComponentHealth(
            name=name,
            status=HealthStatus.DEGRADED,
            response_time_ms=50.0,
            details="Cache unavailable, falling back to direct queries",
        )

    check.__name__ = f"check_{name}"
    return check


def make_unhealthy_check(name: str = "test_database") -> HealthCheckFunc:
    """Create a health check that always returns UNHEALTHY."""

    async def check() -> ComponentHealth:
        return ComponentHealth(
            name=name,
            status=HealthStatus.UNHEALTHY,
            response_time_ms=5000.0,
            details="Connection refused: cannot reach database",
        )

    check.__name__ = f"check_{name}"
    return check


# =============================================================================
# TESTS: LIVENESS PROBE
# =============================================================================


class TestLivenessEndpoint:
    """
    Tests for GET /health/live.

    The liveness probe should ALWAYS return 200 if the process is running.
    It must NOT check external dependencies.
    """

    def test_liveness_returns_200(self, client: TestClient):
        """
        The liveness probe should return 200 OK.

        This is the most basic test: if the process can handle an HTTP request
        and return a response, it's alive. No dependencies are checked.
        """
        response = client.get("/health/live")

        assert response.status_code == 200

    def test_liveness_returns_healthy_status(self, client: TestClient):
        """The liveness response should have status="healthy"."""
        response = client.get("/health/live")
        data = response.json()

        assert data["status"] == "healthy"

    def test_liveness_has_no_components(self, client: TestClient):
        """
        The liveness probe should NOT check any components.

        Components are for readiness checks. Liveness should be as cheap
        as possible — just "am I alive?"
        """
        response = client.get("/health/live")
        data = response.json()

        assert data["components"] == []

    def test_liveness_response_structure(self, client: TestClient):
        """
        Verify the liveness response matches the expected schema.

        This is important because orchestrators parse this response.
        A schema change could break health check integrations.
        """
        response = client.get("/health/live")
        data = response.json()

        # Verify all expected fields are present.
        assert "status" in data
        assert "timestamp" in data
        assert "version" in data
        assert "components" in data

        # Verify field types.
        assert isinstance(data["status"], str)
        assert isinstance(data["timestamp"], str)
        assert isinstance(data["version"], str)
        assert isinstance(data["components"], list)


# =============================================================================
# TESTS: READINESS PROBE
# =============================================================================


class TestReadinessEndpoint:
    """
    Tests for GET /health/ready.

    The readiness probe checks all registered dependencies and aggregates
    their statuses. It returns 200 for healthy/degraded and 503 for unhealthy.
    """

    def test_readiness_with_all_healthy(self, client: TestClient):
        """
        When all dependencies are healthy, readiness should return 200.

        We clear the default checks and register only mock healthy checks
        to test this scenario in isolation.
        """
        # Replace default checks with our mock.
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))
        _readiness_checks.append(make_healthy_check("redis"))

        response = client.get("/health/ready")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert len(data["components"]) == 2
        assert all(c["status"] == "healthy" for c in data["components"])

    def test_readiness_with_degraded_dependency(self, client: TestClient):
        """
        When a dependency is degraded (but none are unhealthy), readiness
        should return 200 with status="degraded".

        DEGRADED means the service CAN still handle traffic, just with reduced
        capability (e.g., no caching). We return 200 so Kubernetes keeps
        routing traffic — the degradation is visible in the response body
        and should trigger a warning alert, not a traffic cutoff.
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))
        _readiness_checks.append(make_degraded_check("redis"))

        response = client.get("/health/ready")

        # 200 — degraded is NOT unhealthy. Keep serving traffic.
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "degraded"

    def test_readiness_with_unhealthy_dependency(self, client: TestClient):
        """
        When any dependency is unhealthy, readiness should return 503.

        503 tells Kubernetes to REMOVE this pod from the load balancer.
        The pod keeps running (not restarted) and will be re-added when
        it becomes ready again.
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_unhealthy_check("database"))
        _readiness_checks.append(make_healthy_check("redis"))

        response = client.get("/health/ready")

        # 503 — unhealthy, remove from load balancer.
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "unhealthy"

    def test_readiness_returns_component_details(self, client: TestClient):
        """
        The readiness response should include details for each component.

        This helps operators quickly identify WHICH dependency is the problem
        without needing to check each one individually.
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))
        _readiness_checks.append(make_degraded_check("redis"))

        response = client.get("/health/ready")
        data = response.json()

        # Each component should have name, status, and details.
        for component in data["components"]:
            assert "name" in component
            assert "status" in component
            assert component["status"] in ("healthy", "degraded", "unhealthy")

    def test_readiness_includes_response_times(self, client: TestClient):
        """
        Component response times should be included in the health response.

        This is useful for detecting slow dependencies. A database that responds
        in 500ms is technically "healthy" but might be indicating a problem
        (e.g., connection pool exhaustion, disk contention).
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))

        response = client.get("/health/ready")
        data = response.json()

        # response_time_ms should be present and be a number.
        for component in data["components"]:
            assert "response_time_ms" in component
            assert isinstance(component["response_time_ms"], (int, float))

    def test_readiness_includes_total_check_time(self, client: TestClient):
        """
        The total time for all health checks should be reported.

        If the overall health check takes too long (e.g., > 5 seconds),
        it might timeout before Kubernetes gets the response, causing
        the pod to be marked unhealthy even though it's fine.
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))

        response = client.get("/health/ready")
        data = response.json()

        assert "total_check_time_ms" in data
        assert isinstance(data["total_check_time_ms"], (int, float))
        # Health checks should be fast (< 1 second for mocks).
        assert data["total_check_time_ms"] < 1000

    def test_readiness_worst_status_wins(self, client: TestClient):
        """
        The overall status should be the WORST among all components.

        healthy + healthy = healthy
        healthy + degraded = degraded
        healthy + unhealthy = unhealthy
        degraded + unhealthy = unhealthy
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))
        _readiness_checks.append(make_degraded_check("redis"))
        _readiness_checks.append(make_unhealthy_check("external_api"))

        response = client.get("/health/ready")
        data = response.json()

        # Unhealthy wins over degraded and healthy.
        assert data["status"] == "unhealthy"
        assert response.status_code == 503


# =============================================================================
# TESTS: STARTUP PROBE
# =============================================================================


class TestStartupEndpoint:
    """
    Tests for GET /health/startup.

    The startup probe indicates whether the application has finished
    initializing. Kubernetes checks this before starting liveness/readiness.
    """

    def test_startup_returns_200_when_complete(self, client: TestClient):
        """
        After mark_startup_complete() is called, the startup probe
        should return 200.
        """
        # mark_startup_complete() is called in the client fixture's setup.
        response = client.get("/health/startup")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"


# =============================================================================
# TESTS: RESPONSE STRUCTURE
# =============================================================================


class TestHealthResponseStructure:
    """
    Tests that verify the health response schema is correct and stable.

    Schema stability matters because:
      1. Kubernetes parses the response body (some setups check specific fields)
      2. Monitoring tools may scrape health endpoints
      3. Other services may check your health programmatically
    """

    def test_liveness_response_has_timestamp(self, client: TestClient):
        """Timestamp should be present and in ISO 8601 format."""
        response = client.get("/health/live")
        data = response.json()

        assert "timestamp" in data
        # Basic ISO 8601 check: contains 'T' and ends with timezone info.
        assert "T" in data["timestamp"]

    def test_readiness_response_has_version(self, client: TestClient):
        """
        Version field helps operators verify which version is deployed.

        During an incident, knowing the exact version running on each pod
        helps determine if a recent deployment caused the issue.
        """
        _readiness_checks.clear()
        _readiness_checks.append(make_healthy_check("database"))

        response = client.get("/health/ready")
        data = response.json()

        assert "version" in data
        assert isinstance(data["version"], str)
        assert len(data["version"]) > 0
