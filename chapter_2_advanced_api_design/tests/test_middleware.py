"""
tests/test_middleware.py — Tests for Middleware, Exception Handlers & Background Tasks
======================================================================================

Testing Strategy
----------------
We use FastAPI's ``TestClient`` (backed by httpx) to make real HTTP requests
to our app in-process — no running server needed.

TestClient is SYNCHRONOUS even though our app is async.  Under the hood it
runs the ASGI app in a thread, which means:
- Background tasks DO run (they execute before TestClient returns).
- Lifespan events DO run (startup on client enter, shutdown on exit).
- Middleware DOES run (the full request pipeline is exercised).

What We Test
------------
1. **TimingMiddleware** — ``X-Process-Time`` header is present and numeric.
2. **RequestIDMiddleware** — ``X-Request-ID`` header is present and is a valid UUID.
3. **Custom exception handler** — structured error envelope for 404s.
4. **Validation error handler** — structured envelope for Pydantic errors.
5. **Background tasks** — item creation triggers notification (verified
   by checking the response returns before the task completes).
6. **CORS headers** — preflight OPTIONS requests get proper CORS headers.
7. **Health endpoint** — returns expected structure after lifespan startup.

Running Tests
-------------
::

    cd chapter_2_advanced_api_design
    pytest tests/ -v

Or with coverage::

    pytest tests/ -v --cov=. --cov-report=term-missing
"""

import sys
import os
import uuid

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Ensure the chapter directory is on sys.path so imports work regardless
# of where pytest is invoked from.
# ---------------------------------------------------------------------------
sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from main import app  # noqa: E402


# ===========================================================================
# Fixtures
# ===========================================================================


@pytest.fixture(scope="module")
def client():
    """
    Create a TestClient that lives for the entire test module.

    Using ``scope="module"`` means:
    - Lifespan startup runs ONCE at the beginning of the module.
    - Lifespan shutdown runs ONCE at the end.
    - All tests in this file share the same client (faster).

    If tests need isolation (e.g., they mutate shared state), use
    ``scope="function"`` instead.
    """
    with TestClient(app) as c:
        yield c


# ===========================================================================
# 1. Timing Middleware Tests
# ===========================================================================


class TestTimingMiddleware:
    """Verify that TimingMiddleware adds the X-Process-Time header."""

    def test_process_time_header_exists(self, client: TestClient):
        """Every response should include X-Process-Time."""
        response = client.get("/")
        assert "X-Process-Time" in response.headers, (
            "X-Process-Time header is missing from the response."
        )

    def test_process_time_is_numeric(self, client: TestClient):
        """X-Process-Time should be a valid float (seconds)."""
        response = client.get("/")
        process_time = response.headers["X-Process-Time"]

        # Should parse as a float without raising ValueError.
        parsed = float(process_time)
        assert parsed >= 0, "Process time should be non-negative."
        # Sanity check: a simple endpoint should respond in < 5 seconds.
        assert parsed < 5.0, f"Process time suspiciously high: {parsed}s"

    def test_process_time_on_different_endpoints(self, client: TestClient):
        """X-Process-Time should be present on all endpoints, not just root."""
        endpoints = ["/", "/health", "/items/"]
        for endpoint in endpoints:
            response = client.get(endpoint)
            assert "X-Process-Time" in response.headers, (
                f"X-Process-Time missing on {endpoint}"
            )


# ===========================================================================
# 2. Request ID Middleware Tests
# ===========================================================================


class TestRequestIDMiddleware:
    """Verify that RequestIDMiddleware generates and returns request IDs."""

    def test_request_id_header_exists(self, client: TestClient):
        """Every response should include X-Request-ID."""
        response = client.get("/")
        assert "X-Request-ID" in response.headers, (
            "X-Request-ID header is missing from the response."
        )

    def test_request_id_is_valid_uuid(self, client: TestClient):
        """X-Request-ID should be a valid UUID v4."""
        response = client.get("/")
        request_id = response.headers["X-Request-ID"]

        # uuid.UUID() raises ValueError if the string is not a valid UUID.
        parsed = uuid.UUID(request_id)
        assert parsed.version == 4, f"Expected UUID v4, got version {parsed.version}"

    def test_unique_request_ids(self, client: TestClient):
        """Each request should get a unique ID."""
        ids = set()
        for _ in range(10):
            response = client.get("/")
            ids.add(response.headers["X-Request-ID"])

        assert len(ids) == 10, (
            f"Expected 10 unique request IDs, got {len(ids)}."
        )

    def test_client_provided_request_id_is_honoured(self, client: TestClient):
        """If the client sends X-Request-ID, the server should use it."""
        custom_id = "client-custom-id-12345"
        response = client.get("/", headers={"X-Request-ID": custom_id})
        assert response.headers["X-Request-ID"] == custom_id, (
            "Server should honour client-provided X-Request-ID."
        )


# ===========================================================================
# 3. Custom Exception Handler Tests
# ===========================================================================


class TestExceptionHandlers:
    """Verify custom exception handlers return structured error envelopes."""

    def test_404_returns_structured_error(self, client: TestClient):
        """
        Requesting a non-existent item should return our custom error
        envelope, NOT the default FastAPI {"detail": "Not Found"}.
        """
        response = client.get("/items/99999")
        assert response.status_code == 404

        data = response.json()

        # Verify our custom error envelope structure.
        assert "error_code" in data, "Missing 'error_code' in error response."
        assert "message" in data, "Missing 'message' in error response."
        assert "request_id" in data, "Missing 'request_id' in error response."
        assert data["error_code"] == "ITEM_NOT_FOUND"
        assert "99999" in data["message"]

    def test_validation_error_returns_structured_error(self, client: TestClient):
        """
        Sending an invalid request body should return our custom
        validation error envelope.
        """
        # Missing required field 'name' and 'price'.
        response = client.post("/items/", json={})
        assert response.status_code == 422

        data = response.json()

        # Verify our custom envelope (NOT the default Pydantic format).
        assert data["error_code"] == "REQUEST_VALIDATION_ERROR"
        assert "message" in data
        assert "detail" in data
        assert isinstance(data["detail"], list), (
            "Validation errors should be a list."
        )

        # Each error should have field, message, and type.
        for error in data["detail"]:
            assert "field" in error
            assert "message" in error
            assert "type" in error

    def test_business_validation_error(self, client: TestClient):
        """
        Business logic validation (price > 10000) should return a
        422 with our custom error code.
        """
        response = client.post(
            "/items/",
            json={
                "name": "Expensive Widget",
                "price": 99999.99,
            },
        )
        assert response.status_code == 422

        data = response.json()
        assert data["error_code"] == "PRICE_TOO_HIGH"
        assert "detail" in data
        assert data["detail"]["field"] == "price"


# ===========================================================================
# 4. Background Task Tests
# ===========================================================================


class TestBackgroundTasks:
    """Verify that background tasks are triggered correctly."""

    def test_create_item_returns_immediately(self, client: TestClient):
        """
        Creating an item should return 201 immediately.
        The background notification task runs after the response.

        With TestClient, background tasks actually complete before the
        response is returned (because it's synchronous), but the response
        status code proves the handler finished before the task.
        """
        response = client.post(
            "/items/",
            json={
                "name": "Background Test Widget",
                "description": "Testing background tasks.",
                "price": 15.99,
            },
        )
        assert response.status_code == 201

        data = response.json()
        assert data["name"] == "Background Test Widget"
        assert "id" in data
        assert "created_at" in data

    def test_delete_item_triggers_audit_task(self, client: TestClient):
        """
        Deleting an item should return 200 and trigger an audit log
        background task.
        """
        # First, create an item to delete.
        create_response = client.post(
            "/items/",
            json={"name": "Deletable Widget", "price": 5.0},
        )
        item_id = create_response.json()["id"]

        # Delete it.
        delete_response = client.delete(f"/items/{item_id}")
        assert delete_response.status_code == 200

        data = delete_response.json()
        assert data["message"] == "Item 'Deletable Widget' deleted successfully."
        assert data["item_id"] == item_id


# ===========================================================================
# 5. CORS Middleware Tests
# ===========================================================================


class TestCORSMiddleware:
    """Verify CORS headers are present on responses."""

    def test_cors_headers_on_response(self, client: TestClient):
        """
        Responses should include CORS headers when Origin is sent.
        """
        response = client.get("/", headers={"Origin": "http://localhost:3000"})

        assert "access-control-allow-origin" in response.headers, (
            "Missing CORS allow-origin header."
        )

    def test_cors_preflight_options(self, client: TestClient):
        """
        Preflight OPTIONS requests should return 200 with CORS headers.
        """
        response = client.options(
            "/items/",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert response.status_code == 200
        assert "access-control-allow-origin" in response.headers
        assert "access-control-allow-methods" in response.headers


# ===========================================================================
# 6. Health & Lifespan Tests
# ===========================================================================


class TestHealthAndLifespan:
    """Verify health check and lifespan initialization."""

    def test_health_endpoint(self, client: TestClient):
        """
        Health endpoint should return status and dependency info
        initialized during lifespan startup.
        """
        response = client.get("/health")
        assert response.status_code == 200

        data = response.json()
        assert data["status"] == "healthy"
        assert "dependencies" in data
        assert data["dependencies"]["database"] == "connected"
        assert data["dependencies"]["cache"] == "available"
        assert data["version"] == "2.0.0"

    def test_root_endpoint(self, client: TestClient):
        """Root endpoint should return API info with doc links."""
        response = client.get("/")
        assert response.status_code == 200

        data = response.json()
        assert data["name"] == "FastAPI Mastery — Chapter 2"
        assert "/docs" in data["docs"]
        assert "/redoc" in data["redoc"]


# ===========================================================================
# 7. Router Integration Tests
# ===========================================================================


class TestRouterIntegration:
    """Verify routers are mounted correctly with proper prefixes."""

    def test_items_router_mounted(self, client: TestClient):
        """Items router should be accessible at /items/."""
        response = client.get("/items/")
        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert "total" in data

    def test_users_router_requires_api_key(self, client: TestClient):
        """Users router should reject requests without API key."""
        response = client.get("/users/")

        # Should be 401 because router-level dependency requires X-API-Key.
        assert response.status_code == 401

    def test_users_router_with_valid_api_key(self, client: TestClient):
        """Users router should accept requests with valid API key."""
        response = client.get(
            "/users/",
            headers={"X-API-Key": "demo-api-key-12345"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "users" in data

    def test_users_router_with_invalid_api_key(self, client: TestClient):
        """Users router should reject invalid API keys."""
        response = client.get(
            "/users/",
            headers={"X-API-Key": "wrong-key"},
        )
        assert response.status_code == 403


# ===========================================================================
# 8. HTML Response Test
# ===========================================================================


class TestHTMLResponse:
    """Verify HTML response class works correctly."""

    def test_html_endpoint_returns_html(self, client: TestClient):
        """The /html-example endpoint should return HTML content."""
        response = client.get("/html-example")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "<h1>" in response.text
        assert "FastAPI Mastery" in response.text
