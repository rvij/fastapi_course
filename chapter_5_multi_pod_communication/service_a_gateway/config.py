"""
Service A — API Gateway Configuration
======================================

This module centralizes all configuration for the API Gateway service.
In Kubernetes, these values come from:
  - ConfigMaps (non-sensitive settings)
  - Secrets (sensitive settings like API keys)
  - Environment variables injected by K8s

The defaults use Kubernetes DNS names, which follow the pattern:
  <service-name>.<namespace>.svc.cluster.local

Within the SAME namespace, you can use just the service name (e.g., "service-b").
Kubernetes' internal DNS (CoreDNS) resolves these names to the ClusterIP of the Service.

For local development (Docker Compose), we override these with container names.
"""

import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    """
    Application settings loaded from environment variables.

    In Kubernetes, these are set via:
    1. ConfigMap → env vars in the Deployment spec
    2. Secrets → env vars (for sensitive data)
    3. Default values → fallback for local development

    The SERVICE_B_URL and SERVICE_C_GRPC_HOST defaults use Kubernetes-style
    DNS names. When running in K8s, the DNS resolver (CoreDNS) maps these
    names to the corresponding ClusterIP Service addresses.

    Example resolution chain:
      "service-b" → Service "service-b" → ClusterIP 10.96.0.5 → Pod(s)
    """

    # ─────────────────────────────────────────────────────────────────
    # Service B (Orders) — REST / HTTP communication
    # ─────────────────────────────────────────────────────────────────
    # Default: Kubernetes DNS name for Service B within the same namespace.
    # In Docker Compose, we override this to "http://service-b:8000".
    # In production, this could also be a fully-qualified domain:
    #   "http://service-b.fastapi-mastery.svc.cluster.local:8000"
    SERVICE_B_URL: str = field(
        default_factory=lambda: os.getenv("SERVICE_B_URL", "http://service-b:8000")
    )

    # ─────────────────────────────────────────────────────────────────
    # Service C (Inventory) — gRPC communication
    # ─────────────────────────────────────────────────────────────────
    # gRPC uses host:port format (no http:// prefix).
    # Default: Kubernetes DNS name for the gRPC service.
    # Port 50051 is the conventional gRPC port.
    SERVICE_C_GRPC_HOST: str = field(
        default_factory=lambda: os.getenv("SERVICE_C_GRPC_HOST", "service-c-grpc")
    )
    SERVICE_C_GRPC_PORT: int = field(
        default_factory=lambda: int(os.getenv("SERVICE_C_GRPC_PORT", "50051"))
    )

    # ─────────────────────────────────────────────────────────────────
    # HTTP Client Settings
    # ─────────────────────────────────────────────────────────────────
    # Timeout for REST calls to downstream services (in seconds).
    # In microservices, always set timeouts to prevent cascading failures.
    # If Service B is slow, we don't want to hold connections forever.
    HTTP_TIMEOUT: float = field(
        default_factory=lambda: float(os.getenv("HTTP_TIMEOUT", "10.0"))
    )

    # Maximum number of connections to keep alive in the connection pool.
    # httpx uses connection pooling to reuse TCP connections, reducing
    # latency from the TCP handshake on repeated requests.
    HTTP_MAX_CONNECTIONS: int = field(
        default_factory=lambda: int(os.getenv("HTTP_MAX_CONNECTIONS", "100"))
    )

    # Maximum keepalive connections (idle connections kept open for reuse).
    HTTP_MAX_KEEPALIVE: int = field(
        default_factory=lambda: int(os.getenv("HTTP_MAX_KEEPALIVE", "20"))
    )

    # ─────────────────────────────────────────────────────────────────
    # Retry Settings
    # ─────────────────────────────────────────────────────────────────
    # Number of retry attempts for failed HTTP requests.
    # Uses exponential backoff: wait 0.5s, 1s, 2s between retries.
    HTTP_MAX_RETRIES: int = field(
        default_factory=lambda: int(os.getenv("HTTP_MAX_RETRIES", "3"))
    )

    # Base delay (in seconds) for exponential backoff between retries.
    # Actual delay = base_delay * (2 ^ attempt_number)
    # Attempt 0: 0.5s, Attempt 1: 1.0s, Attempt 2: 2.0s
    HTTP_RETRY_BASE_DELAY: float = field(
        default_factory=lambda: float(os.getenv("HTTP_RETRY_BASE_DELAY", "0.5"))
    )

    # ─────────────────────────────────────────────────────────────────
    # Circuit Breaker Settings
    # ─────────────────────────────────────────────────────────────────
    # The circuit breaker pattern prevents cascading failures.
    # If a downstream service is failing repeatedly, stop sending requests
    # and return errors immediately (fail fast) until the service recovers.
    #
    # States:
    #   CLOSED  → Normal operation, requests flow through
    #   OPEN    → Service is failing, reject requests immediately
    #   HALF_OPEN → Test with a few requests to see if service recovered
    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = field(
        default_factory=lambda: int(os.getenv("CIRCUIT_BREAKER_FAILURE_THRESHOLD", "5"))
    )

    # How long to wait (seconds) before transitioning from OPEN → HALF_OPEN.
    CIRCUIT_BREAKER_RECOVERY_TIMEOUT: float = field(
        default_factory=lambda: float(os.getenv("CIRCUIT_BREAKER_RECOVERY_TIMEOUT", "30.0"))
    )

    # ─────────────────────────────────────────────────────────────────
    # Application Settings
    # ─────────────────────────────────────────────────────────────────
    APP_NAME: str = field(
        default_factory=lambda: os.getenv("APP_NAME", "Service A - API Gateway")
    )
    APP_VERSION: str = field(
        default_factory=lambda: os.getenv("APP_VERSION", "1.0.0")
    )
    LOG_LEVEL: str = field(
        default_factory=lambda: os.getenv("LOG_LEVEL", "INFO")
    )
    DEBUG: bool = field(
        default_factory=lambda: os.getenv("DEBUG", "false").lower() == "true"
    )

    @property
    def service_c_grpc_address(self) -> str:
        """
        Construct the full gRPC address string.

        gRPC channels use "host:port" format (no scheme prefix).
        In Kubernetes, the host is resolved via CoreDNS to the ClusterIP
        of the Service, which then load-balances across backend Pods.

        Note: gRPC uses HTTP/2, which supports connection multiplexing.
        A single gRPC channel can handle many concurrent RPCs.
        """
        return f"{self.SERVICE_C_GRPC_HOST}:{self.SERVICE_C_GRPC_PORT}"


# ─────────────────────────────────────────────────────────────────────
# Singleton instance — import this from other modules.
#
# Usage:
#   from config import settings
#   url = settings.SERVICE_B_URL
# ─────────────────────────────────────────────────────────────────────
settings = Settings()
