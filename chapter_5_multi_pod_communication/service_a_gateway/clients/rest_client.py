"""
REST Client — HTTP Communication with Service B (Orders)
=========================================================

This module implements an async HTTP client for communicating with Service B
(the Order Service) over REST/HTTP. In Kubernetes, this is the most common
pattern for synchronous inter-service communication.

Key concepts demonstrated:
1. Connection Pooling — Reuse TCP connections to reduce latency.
2. Timeout Configuration — Prevent cascading failures from slow services.
3. Retry with Exponential Backoff — Handle transient failures gracefully.
4. Circuit Breaker Pattern — Stop sending requests to a failing service.

Architecture in Kubernetes:
  ┌──────────────┐    HTTP/1.1     ┌───────────────┐
  │  Service A   │ ──────────────→ │  Service B    │
  │  (Gateway)   │    JSON body    │  (Orders)     │
  │  This client │ ←────────────── │  ClusterIP    │
  └──────────────┘    JSON resp    └───────────────┘

  The request flow in K8s:
  1. Client sends HTTP request to "http://service-b:8000/orders"
  2. CoreDNS resolves "service-b" to the ClusterIP (e.g., 10.96.0.5)
  3. kube-proxy routes the request to one of Service B's Pods (load balancing)
  4. The Pod processes the request and returns a response
"""

import asyncio
import logging
import time
from enum import Enum
from typing import Any, Optional

import httpx

# ─────────────────────────────────────────────────────────────────────
# We import settings lazily (at client init) to allow environment
# variables to be set before the config is read. This is important
# in K8s because env vars from ConfigMaps/Secrets are injected at
# container start time.
# ─────────────────────────────────────────────────────────────────────

logger = logging.getLogger(__name__)


# =====================================================================
# Circuit Breaker Implementation
# =====================================================================
# The circuit breaker pattern prevents a service from repeatedly
# calling a downstream service that is known to be failing.
#
# Without a circuit breaker:
#   Client → (timeout 10s) → Failing Service → Repeat 100 times
#   = 1000 seconds of wasted time + resources
#
# With a circuit breaker:
#   Client → (5 failures detected) → Circuit OPENS → Fail immediately
#   → Wait 30s → Try one request → If success: circuit CLOSES
#
# State transitions:
#   CLOSED → (failures >= threshold) → OPEN
#   OPEN → (recovery_timeout elapsed) → HALF_OPEN
#   HALF_OPEN → (success) → CLOSED
#   HALF_OPEN → (failure) → OPEN
# =====================================================================


class CircuitState(str, Enum):
    """
    Circuit breaker states.

    CLOSED:    Normal operation. Requests flow through to the downstream service.
    OPEN:      The downstream service is considered unhealthy. Requests are
               rejected immediately without attempting the call.
    HALF_OPEN: A probe state. One request is allowed through to test if the
               service has recovered. Success → CLOSED, Failure → OPEN.
    """
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """
    A simplified circuit breaker for HTTP clients.

    In production, consider using libraries like:
    - pybreaker (Python circuit breaker)
    - resilience4j patterns (if coming from Java)
    - Istio/Linkerd service mesh (circuit breaking at the infrastructure level)

    This implementation is intentionally simple for educational purposes.
    """

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 30.0):
        # Number of consecutive failures before opening the circuit.
        self.failure_threshold = failure_threshold

        # Seconds to wait before trying again after the circuit opens.
        self.recovery_timeout = recovery_timeout

        # Current state of the circuit.
        self._state = CircuitState.CLOSED

        # Counter for consecutive failures.
        self._failure_count = 0

        # Timestamp when the circuit was opened (for recovery timeout).
        self._last_failure_time: float = 0.0

        # Lock for thread-safe state transitions in async context.
        self._lock = asyncio.Lock()

    @property
    def state(self) -> CircuitState:
        """Get the current circuit state, checking for recovery timeout."""
        if self._state == CircuitState.OPEN:
            # Check if enough time has passed to transition to HALF_OPEN.
            elapsed = time.monotonic() - self._last_failure_time
            if elapsed >= self.recovery_timeout:
                # Don't change state here — we'll do it in the allow_request check.
                return CircuitState.HALF_OPEN
        return self._state

    async def allow_request(self) -> bool:
        """
        Check if a request should be allowed through.

        Returns True if the request can proceed, False if it should be rejected.
        """
        async with self._lock:
            current_state = self.state

            if current_state == CircuitState.CLOSED:
                # Normal operation — allow all requests.
                return True

            elif current_state == CircuitState.HALF_OPEN:
                # Recovery timeout has elapsed — allow ONE request through
                # to test if the service has recovered.
                self._state = CircuitState.HALF_OPEN
                logger.info("Circuit breaker HALF_OPEN: allowing probe request")
                return True

            else:
                # Circuit is OPEN — reject the request immediately.
                logger.warning(
                    f"Circuit breaker OPEN: rejecting request "
                    f"(failures={self._failure_count}, "
                    f"retry in {self.recovery_timeout - (time.monotonic() - self._last_failure_time):.1f}s)"
                )
                return False

    async def record_success(self) -> None:
        """Record a successful request. Resets the circuit to CLOSED."""
        async with self._lock:
            if self._state in (CircuitState.HALF_OPEN, CircuitState.CLOSED):
                self._failure_count = 0
                if self._state != CircuitState.CLOSED:
                    logger.info("Circuit breaker → CLOSED (service recovered)")
                self._state = CircuitState.CLOSED

    async def record_failure(self) -> None:
        """Record a failed request. May transition to OPEN state."""
        async with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.monotonic()

            if self._state == CircuitState.HALF_OPEN:
                # Recovery attempt failed — go back to OPEN.
                self._state = CircuitState.OPEN
                logger.warning("Circuit breaker → OPEN (recovery probe failed)")

            elif self._failure_count >= self.failure_threshold:
                # Too many consecutive failures — open the circuit.
                self._state = CircuitState.OPEN
                logger.warning(
                    f"Circuit breaker → OPEN (threshold reached: "
                    f"{self._failure_count}/{self.failure_threshold})"
                )


# =====================================================================
# REST Client with Retry Logic
# =====================================================================


class ServiceBClient:
    """
    HTTP client for communicating with Service B (Order Service).

    Features:
    - Connection pooling via httpx.AsyncClient
    - Configurable timeouts
    - Automatic retry with exponential backoff
    - Circuit breaker pattern
    - Structured logging

    Usage:
        client = ServiceBClient()
        await client.start()    # Create the connection pool
        orders = await client.list_orders()
        await client.close()    # Clean up connections
    """

    def __init__(self) -> None:
        # Lazy import to ensure env vars are loaded first.
        from config import settings

        self._settings = settings
        self._client: Optional[httpx.AsyncClient] = None

        # Each downstream service gets its own circuit breaker.
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=settings.CIRCUIT_BREAKER_FAILURE_THRESHOLD,
            recovery_timeout=settings.CIRCUIT_BREAKER_RECOVERY_TIMEOUT,
        )

    async def start(self) -> None:
        """
        Initialize the HTTP client with connection pooling.

        httpx.AsyncClient creates a connection pool that reuses TCP
        connections across requests. This is CRITICAL for performance
        in microservices because:

        1. TCP Handshake: ~1-3ms per new connection (adds up at 1000 RPS)
        2. TLS Handshake: ~5-10ms per new connection (if using HTTPS)
        3. Connection reuse: Eliminates both handshakes for subsequent requests

        The pool limits prevent resource exhaustion:
        - max_connections: Total connections across all hosts
        - max_keepalive_connections: Idle connections kept open
        """
        # Configure connection pool limits.
        pool_limits = httpx.Limits(
            max_connections=self._settings.HTTP_MAX_CONNECTIONS,
            max_keepalive_connections=self._settings.HTTP_MAX_KEEPALIVE,
        )

        # Configure timeouts.
        # In microservices, ALWAYS set timeouts. Without them, a slow
        # downstream service can exhaust your connection pool and cause
        # cascading failures across the entire system.
        timeout = httpx.Timeout(
            connect=5.0,                           # Time to establish TCP connection
            read=self._settings.HTTP_TIMEOUT,      # Time to read response body
            write=5.0,                             # Time to send request body
            pool=10.0,                             # Time to acquire a connection from pool
        )

        # Create the async HTTP client.
        # base_url: All requests will be relative to this URL.
        # In K8s: "http://service-b:8000" resolves via CoreDNS.
        self._client = httpx.AsyncClient(
            base_url=self._settings.SERVICE_B_URL,
            limits=pool_limits,
            timeout=timeout,
            # HTTP/2 is not used here (httpx defaults to HTTP/1.1).
            # For HTTP/2, you'd need: http2=True (requires h2 package).
            # gRPC uses HTTP/2, but REST typically uses HTTP/1.1.
        )
        logger.info(f"REST client initialized → {self._settings.SERVICE_B_URL}")

    async def close(self) -> None:
        """
        Close the HTTP client and release all connections.

        Always call this during application shutdown to prevent
        resource leaks (orphaned TCP connections).
        """
        if self._client:
            await self._client.aclose()
            logger.info("REST client closed")

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> httpx.Response:
        """
        Execute an HTTP request with retry logic and circuit breaker.

        Retry Strategy: Exponential Backoff
        ────────────────────────────────────
        When a request fails due to a transient error (network hiccup,
        temporary overload), we retry with increasing delays:

          Attempt 1: Immediate
          Attempt 2: Wait 0.5s  (base_delay * 2^0)
          Attempt 3: Wait 1.0s  (base_delay * 2^1)
          Attempt 4: Wait 2.0s  (base_delay * 2^2)

        This prevents "thundering herd" — if many clients retry
        immediately, they overwhelm the recovering service.

        Which errors to retry:
        - 502 Bad Gateway: Upstream server returned an invalid response
        - 503 Service Unavailable: Server temporarily overloaded
        - 504 Gateway Timeout: Upstream server didn't respond in time
        - Connection errors: Network unreachable, connection refused
        - Timeout errors: Read timeout, connect timeout

        Which errors NOT to retry:
        - 400 Bad Request: Client sent invalid data (retrying won't help)
        - 401/403: Authentication/authorization failure
        - 404 Not Found: Resource doesn't exist
        - 422 Validation Error: Request body failed validation
        """
        # ── Step 1: Check circuit breaker ──
        if not await self._circuit_breaker.allow_request():
            raise ServiceUnavailableError(
                f"Circuit breaker is OPEN for {self._settings.SERVICE_B_URL}. "
                f"Service B appears to be down."
            )

        last_exception: Optional[Exception] = None
        max_retries = self._settings.HTTP_MAX_RETRIES
        base_delay = self._settings.HTTP_RETRY_BASE_DELAY

        for attempt in range(max_retries + 1):
            try:
                # Execute the HTTP request.
                response = self._client.request(method, path, **kwargs)  # type: ignore[union-attr]
                response = await response if asyncio.iscoroutine(response) else response

                # Check for server errors that are worth retrying.
                if response.status_code in (502, 503, 504) and attempt < max_retries:
                    logger.warning(
                        f"Retryable HTTP {response.status_code} from {method} {path} "
                        f"(attempt {attempt + 1}/{max_retries + 1})"
                    )
                    await self._circuit_breaker.record_failure()
                    await asyncio.sleep(base_delay * (2 ** attempt))
                    continue

                # Non-retryable response (success or client error).
                response.raise_for_status()
                await self._circuit_breaker.record_success()
                return response

            except httpx.HTTPStatusError:
                # 4xx errors — don't retry, just propagate.
                await self._circuit_breaker.record_success()  # Service is reachable.
                raise

            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout) as exc:
                # Network-level errors — worth retrying.
                last_exception = exc
                await self._circuit_breaker.record_failure()

                if attempt < max_retries:
                    delay = base_delay * (2 ** attempt)
                    logger.warning(
                        f"Connection error on {method} {path}: {exc}. "
                        f"Retrying in {delay:.1f}s (attempt {attempt + 1}/{max_retries + 1})"
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(
                        f"All {max_retries + 1} attempts failed for {method} {path}: {exc}"
                    )

        # All retries exhausted.
        raise ServiceUnavailableError(
            f"Service B ({self._settings.SERVICE_B_URL}) is unreachable "
            f"after {max_retries + 1} attempts: {last_exception}"
        )

    # ─────────────────────────────────────────────────────────────────
    # Public API Methods
    # ─────────────────────────────────────────────────────────────────
    # These methods provide a clean interface for the gateway to call
    # Service B. Each method maps to a specific REST endpoint.
    # ─────────────────────────────────────────────────────────────────

    async def create_order(self, order_data: dict) -> dict:
        """
        Create a new order via Service B.

        Maps to: POST http://service-b:8000/orders
        """
        response = await self._request_with_retry("POST", "/orders", json=order_data)
        return response.json()

    async def get_order(self, order_id: str) -> dict:
        """
        Retrieve an order by ID from Service B.

        Maps to: GET http://service-b:8000/orders/{order_id}
        """
        response = await self._request_with_retry("GET", f"/orders/{order_id}")
        return response.json()

    async def list_orders(self) -> list[dict]:
        """
        List all orders from Service B.

        Maps to: GET http://service-b:8000/orders
        """
        response = await self._request_with_retry("GET", "/orders")
        return response.json()

    @property
    def circuit_state(self) -> str:
        """Get the current circuit breaker state (for health checks)."""
        return self._circuit_breaker.state.value


# =====================================================================
# Custom Exceptions
# =====================================================================

class ServiceUnavailableError(Exception):
    """
    Raised when a downstream service is unreachable.

    This exception is caught by the gateway's error handlers and
    translated into an appropriate HTTP response (503 Service Unavailable).
    """
    pass
