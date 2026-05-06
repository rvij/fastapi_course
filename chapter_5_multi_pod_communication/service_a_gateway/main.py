"""
Service A — API Gateway (FastAPI)
==================================

This is the API Gateway — the single entry point for all external traffic.
In a microservices architecture, the gateway pattern provides:

1. **Unified API**: Clients interact with one endpoint instead of many.
2. **Protocol Translation**: REST (external) → gRPC (internal).
3. **Cross-Cutting Concerns**: Auth, rate limiting, logging, circuit breaking.
4. **Service Composition**: Aggregate data from multiple services in one response.

Architecture:
                     ┌─────────────────────────┐
  External Clients ──│  THIS SERVICE (Gateway)  │
  (browsers, apps)   │  Port 8000               │
                     └──────┬──────────┬────────┘
                            │ REST     │ gRPC
                            ▼          ▼
                     ┌──────────┐  ┌──────────┐
                     │Service B │  │Service C  │
                     │(Orders)  │  │(Inventory)│
                     └──────────┘  └──────────┘

Kubernetes Networking:
  - This service is exposed via a LoadBalancer/Ingress (external access).
  - Service B and C are ClusterIP services (internal only).
  - Service discovery uses K8s DNS: "service-b:8000", "service-c-grpc:50051".

Health Checks in Kubernetes:
  - /health → Liveness probe: "Is the process alive?"
    If this fails, K8s RESTARTS the Pod.
  - /ready → Readiness probe: "Can this Pod serve traffic?"
    If this fails, K8s removes the Pod from the Service (no traffic sent).

  Why separate probes?
  - A Pod might be alive but not ready (e.g., still connecting to databases).
  - A Pod might need a restart (deadlock) vs just temporary removal from LB.
"""

import logging
import time
from contextlib import asynccontextmanager
from typing import Optional

import grpc
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from clients.grpc_client import GRPCError, InventoryGRPCClient
from clients.rest_client import ServiceBClient, ServiceUnavailableError
from config import settings

# ─────────────────────────────────────────────────────────────────────
# Logging Configuration
# ─────────────────────────────────────────────────────────────────────
# In Kubernetes, logs go to stdout/stderr and are collected by the
# cluster's logging infrastructure (Fluentd, Fluent Bit, etc.) and
# forwarded to a centralized logging system (ELK, Loki, CloudWatch).
#
# Best practices for K8s logging:
# - Log to stdout (not files) — K8s captures stdout automatically.
# - Use structured logging (JSON) for easy parsing and querying.
# - Include request IDs for distributed tracing.
# ─────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("service_a_gateway")


# ─────────────────────────────────────────────────────────────────────
# Request / Response Models
# ─────────────────────────────────────────────────────────────────────


class CreateOrderRequest(BaseModel):
    """Request body for creating an order through the gateway."""
    product_id: str = Field(..., description="Product ID to order", examples=["prod-1"])
    quantity: int = Field(..., gt=0, description="Quantity to order", examples=[2])
    customer_name: str = Field(
        default="anonymous",
        description="Name of the customer",
        examples=["Alice"],
    )


class OrderResponse(BaseModel):
    """Response from the order service (via gateway)."""
    order_id: str
    product_id: str
    quantity: int
    customer_name: str
    status: str


class InventoryResponse(BaseModel):
    """Response from the inventory service (via gateway)."""
    product_id: str
    product_name: str
    quantity: int
    in_stock: bool


class ProductDetailResponse(BaseModel):
    """Full product details from the inventory service."""
    product_id: str
    product_name: str
    description: str
    price: float
    quantity: int
    in_stock: bool


class HealthResponse(BaseModel):
    """Health check response with dependency status."""
    status: str
    service: str
    version: str
    uptime_seconds: float
    dependencies: dict


class OrderWithStockResponse(BaseModel):
    """
    Composed response: order data + stock check.

    This demonstrates the gateway's ability to aggregate data from
    multiple services into a single response — reducing the number
    of round trips the client needs to make.
    """
    order: dict
    stock_status: dict


# ─────────────────────────────────────────────────────────────────────
# Client Instances (module-level singletons)
# ─────────────────────────────────────────────────────────────────────
# These are initialized during startup and cleaned up during shutdown.
# Using the lifespan pattern ensures proper lifecycle management.
# ─────────────────────────────────────────────────────────────────────

service_b_client = ServiceBClient()
inventory_client = InventoryGRPCClient()

# Track startup time for health checks.
_start_time: float = 0.0


# ─────────────────────────────────────────────────────────────────────
# Application Lifespan (Startup / Shutdown)
# ─────────────────────────────────────────────────────────────────────
# FastAPI's lifespan context manager runs code on startup and shutdown.
# This replaces the older @app.on_event("startup") pattern.
#
# In Kubernetes, this is important because:
# 1. Startup: Initialize connections BEFORE the readiness probe passes.
# 2. Shutdown: Close connections gracefully when K8s sends SIGTERM.
#
# K8s shutdown sequence:
#   1. SIGTERM sent to the container
#   2. Pod removed from Service endpoints (no new traffic)
#   3. terminationGracePeriodSeconds countdown starts (default 30s)
#   4. Application handles SIGTERM and cleans up
#   5. If still running after grace period, SIGKILL is sent
# ─────────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage the application lifecycle.

    The code before 'yield' runs on startup.
    The code after 'yield' runs on shutdown.
    """
    global _start_time
    _start_time = time.monotonic()

    # ── Startup ──
    logger.info(f"Starting {settings.APP_NAME} v{settings.APP_VERSION}")
    logger.info(f"Service B URL: {settings.SERVICE_B_URL}")
    logger.info(f"Service C gRPC: {settings.service_c_grpc_address}")

    # Initialize HTTP client for Service B (REST).
    await service_b_client.start()

    # Initialize gRPC client for Service C.
    try:
        await inventory_client.start()
    except ImportError as exc:
        # gRPC proto files might not be generated yet.
        # Log the error but don't crash — the service can still handle
        # order-related requests that don't need inventory checks.
        logger.warning(f"gRPC client init failed (proto not generated?): {exc}")

    logger.info("All clients initialized. Gateway is ready.")

    yield  # ← Application runs here

    # ── Shutdown ──
    logger.info("Shutting down gateway — closing client connections...")
    await service_b_client.close()
    await inventory_client.close()
    logger.info("Gateway shutdown complete.")


# ─────────────────────────────────────────────────────────────────────
# FastAPI Application
# ─────────────────────────────────────────────────────────────────────

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description=(
        "API Gateway for the FastAPI Mastery microservices architecture. "
        "Routes external requests to internal services via REST and gRPC."
    ),
    lifespan=lifespan,
)

# ── CORS Middleware ──
# In production, restrict origins to your frontend domain(s).
# The gateway is the only service that needs CORS — internal services
# are not accessed directly by browsers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict in production!
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────────────────────────────────────────────────
# Middleware: Request Logging and Timing
# ─────────────────────────────────────────────────────────────────────
# In a microservices architecture, observability is critical.
# This middleware logs every request with its processing time,
# which helps identify slow endpoints and debug issues.
#
# In production, you'd also add:
# - Distributed tracing (OpenTelemetry, Jaeger, Zipkin)
# - Request ID propagation (X-Request-ID header)
# - Metrics collection (Prometheus)
# ─────────────────────────────────────────────────────────────────────


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every request with method, path, status, and duration."""
    start = time.monotonic()
    response = await call_next(request)
    duration = (time.monotonic() - start) * 1000  # Convert to milliseconds.

    logger.info(
        f"{request.method} {request.url.path} → {response.status_code} "
        f"({duration:.1f}ms)"
    )
    # Add timing header so clients can see backend processing time.
    response.headers["X-Process-Time-Ms"] = f"{duration:.1f}"
    return response


# ─────────────────────────────────────────────────────────────────────
# Global Exception Handlers
# ─────────────────────────────────────────────────────────────────────
# These handlers translate internal errors into clean REST responses.
# The gateway shields clients from knowing about the internal
# service architecture (REST vs gRPC, which service failed, etc.).
# ─────────────────────────────────────────────────────────────────────


@app.exception_handler(ServiceUnavailableError)
async def service_unavailable_handler(request: Request, exc: ServiceUnavailableError):
    """
    Handle downstream service unavailability.

    This fires when:
    - Service B is unreachable (all retries exhausted)
    - The circuit breaker is open (too many recent failures)
    """
    logger.error(f"Service unavailable: {exc}")
    return JSONResponse(
        status_code=503,
        content={
            "error": "service_unavailable",
            "message": "A downstream service is currently unavailable. Please retry later.",
            "detail": str(exc),
        },
    )


@app.exception_handler(GRPCError)
async def grpc_error_handler(request: Request, exc: GRPCError):
    """
    Translate gRPC errors to appropriate HTTP status codes.

    This is the protocol translation role of the gateway —
    internal gRPC errors are mapped to REST-friendly responses.
    """
    # Map gRPC status codes to HTTP status codes.
    grpc_to_http = {
        grpc.StatusCode.NOT_FOUND: 404,
        grpc.StatusCode.INVALID_ARGUMENT: 400,
        grpc.StatusCode.UNAVAILABLE: 503,
        grpc.StatusCode.DEADLINE_EXCEEDED: 504,
        grpc.StatusCode.PERMISSION_DENIED: 403,
        grpc.StatusCode.UNAUTHENTICATED: 401,
        grpc.StatusCode.RESOURCE_EXHAUSTED: 429,
        grpc.StatusCode.ALREADY_EXISTS: 409,
    }
    http_status = grpc_to_http.get(exc.code, 500)

    return JSONResponse(
        status_code=http_status,
        content={
            "error": "downstream_error",
            "message": str(exc),
            "grpc_code": exc.code.name if hasattr(exc.code, "name") else str(exc.code),
        },
    )


# =====================================================================
# Health and Readiness Endpoints
# =====================================================================
# Kubernetes uses these probes to manage Pod lifecycle:
#
# Liveness Probe (/health):
#   - "Is the process functioning?"
#   - If it fails → K8s RESTARTS the Pod (kill + recreate).
#   - Should be lightweight — just "am I alive?"
#   - Don't check dependencies here (DB, other services).
#
# Readiness Probe (/ready):
#   - "Can this Pod handle requests?"
#   - If it fails → K8s removes Pod from Service endpoints (no traffic).
#   - The Pod stays alive — it's just not receiving new requests.
#   - Check dependencies here (DB connection, downstream services).
#
# Startup Probe:
#   - "Has the app finished starting up?"
#   - Protects slow-starting apps from being killed by liveness probes.
#   - Only checked during startup.
# =====================================================================


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """
    Liveness probe endpoint.

    K8s configuration in the Deployment:
      livenessProbe:
        httpGet:
          path: /health
          port: 8000
        initialDelaySeconds: 10    # Wait for app to start
        periodSeconds: 15          # Check every 15 seconds
        failureThreshold: 3        # Restart after 3 failures
    """
    return HealthResponse(
        status="healthy",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        uptime_seconds=round(time.monotonic() - _start_time, 1),
        dependencies={
            "service_b_rest": service_b_client.circuit_state,
            "service_c_grpc": "configured",
        },
    )


@app.get("/ready", tags=["Health"])
async def readiness_check():
    """
    Readiness probe endpoint.

    Checks that all downstream services are reachable.
    If any dependency is down, this Pod should not receive traffic.

    K8s configuration:
      readinessProbe:
        httpGet:
          path: /ready
          port: 8000
        initialDelaySeconds: 5
        periodSeconds: 10
        failureThreshold: 3
    """
    issues = []

    # Check Service B circuit breaker state.
    if service_b_client.circuit_state == "open":
        issues.append("Service B circuit breaker is OPEN")

    if issues:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "issues": issues,
            },
        )

    return {"status": "ready"}


# =====================================================================
# Order Endpoints (Proxied to Service B via REST)
# =====================================================================
# These endpoints demonstrate the gateway pattern for REST-to-REST
# communication. The gateway:
# 1. Receives the client request
# 2. Validates the input (Pydantic model)
# 3. Forwards to Service B via httpx
# 4. Returns the response to the client
# =====================================================================


@app.post(
    "/api/orders",
    response_model=OrderResponse,
    status_code=201,
    tags=["Orders"],
    summary="Create a new order",
)
async def create_order(order: CreateOrderRequest):
    """
    Create a new order by forwarding to Service B (Order Service).

    Flow:
    1. Client → POST /api/orders → Gateway (this service)
    2. Gateway → POST /orders → Service B (via REST/httpx)
    3. Service B → Creates order → Returns order data
    4. Gateway → Returns response to client

    In Kubernetes:
    - Step 2 resolves "service-b" via CoreDNS → ClusterIP → Pod
    - The circuit breaker protects against Service B failures
    - Retries handle transient network issues
    """
    order_data = {
        "product_id": order.product_id,
        "quantity": order.quantity,
        "customer_name": order.customer_name,
    }
    result = await service_b_client.create_order(order_data)
    return result


@app.get(
    "/api/orders/{order_id}",
    response_model=OrderResponse,
    tags=["Orders"],
    summary="Get an order by ID",
)
async def get_order(order_id: str):
    """
    Retrieve an order by ID from Service B.

    The gateway passes the order_id to Service B and returns the result.
    If the order is not found, Service B returns 404, which httpx
    raises as an HTTPStatusError, propagated as-is to the client.
    """
    try:
        result = await service_b_client.get_order(order_id)
        return result
    except Exception as exc:
        if "404" in str(exc):
            raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
        raise


@app.get(
    "/api/orders",
    response_model=list[OrderResponse],
    tags=["Orders"],
    summary="List all orders",
)
async def list_orders():
    """List all orders from Service B."""
    return await service_b_client.list_orders()


# =====================================================================
# Inventory Endpoints (Proxied to Service C via gRPC)
# =====================================================================
# These endpoints demonstrate protocol translation:
# - Client sends REST/JSON to the gateway
# - Gateway translates to gRPC/protobuf for Service C
# - Gateway translates the response back to REST/JSON
#
# This is a key benefit of the gateway pattern: clients don't need
# to know that the inventory service uses gRPC internally.
# =====================================================================


@app.get(
    "/api/inventory/{product_id}",
    response_model=InventoryResponse,
    tags=["Inventory"],
    summary="Check stock for a product",
)
async def check_stock(product_id: str):
    """
    Check inventory stock level via gRPC call to Service C.

    Flow:
    1. Client → GET /api/inventory/prod-1 → Gateway (REST)
    2. Gateway → CheckStock(product_id="prod-1") → Service C (gRPC)
    3. Service C → Returns StockResponse (protobuf)
    4. Gateway → Converts to JSON → Returns to client

    The client sees a simple REST API, but internally we're using
    gRPC for the performance benefits:
    - Binary serialization (protobuf) is faster than JSON
    - HTTP/2 multiplexing handles concurrent requests efficiently
    - Strongly-typed contract prevents subtle data bugs
    """
    result = await inventory_client.check_stock(product_id)
    return result


@app.get(
    "/api/products/{product_id}",
    response_model=ProductDetailResponse,
    tags=["Inventory"],
    summary="Get full product details",
)
async def get_product(product_id: str):
    """Get complete product information from the inventory service."""
    result = await inventory_client.get_product(product_id)
    return result


# =====================================================================
# Composed Endpoints (Aggregating Multiple Services)
# =====================================================================
# One of the most powerful gateway patterns: calling multiple services
# and combining their responses into a single API response.
# =====================================================================


@app.post(
    "/api/orders/with-stock-check",
    response_model=OrderWithStockResponse,
    status_code=201,
    tags=["Composed"],
    summary="Create order with stock verification",
)
async def create_order_with_stock_check(order: CreateOrderRequest):
    """
    Create an order AND verify stock in a single API call.

    This demonstrates service composition — the gateway calls both
    Service B (REST) and Service C (gRPC) and returns a unified response.

    Flow:
    1. Check stock via gRPC (Service C)
    2. If in stock → Create order via REST (Service B)
    3. Return combined result

    Without a gateway, the client would need:
    - Call 1: GET /api/inventory/prod-1 (check stock)
    - Call 2: POST /api/orders (create order)
    = 2 round trips + client-side logic

    With the gateway:
    - Call 1: POST /api/orders/with-stock-check (one call does everything)
    = 1 round trip, server-side orchestration
    """
    # Step 1: Check stock via gRPC.
    stock_status = await inventory_client.check_stock(order.product_id)

    # Step 2: Verify sufficient stock.
    if not stock_status.get("in_stock") or stock_status.get("quantity", 0) < order.quantity:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "insufficient_stock",
                "message": (
                    f"Product {order.product_id} has {stock_status.get('quantity', 0)} "
                    f"units available, but {order.quantity} were requested."
                ),
                "stock_status": stock_status,
            },
        )

    # Step 3: Create the order via REST.
    order_data = {
        "product_id": order.product_id,
        "quantity": order.quantity,
        "customer_name": order.customer_name,
    }
    order_result = await service_b_client.create_order(order_data)

    # Step 4: Update stock (decrement) via gRPC.
    try:
        await inventory_client.update_stock(order.product_id, -order.quantity)
    except GRPCError:
        # In a production system, you'd implement a saga pattern here:
        # If stock update fails, compensate by canceling the order.
        # For this example, we log the error and return success.
        logger.warning(
            f"Stock update failed for order {order_result.get('order_id')}. "
            f"Manual reconciliation may be needed."
        )

    return OrderWithStockResponse(
        order=order_result,
        stock_status=stock_status,
    )


# ─────────────────────────────────────────────────────────────────────
# Application Entry Point
# ─────────────────────────────────────────────────────────────────────
# In Kubernetes, the container runs this via the Dockerfile CMD:
#   CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
#
# Why "--host 0.0.0.0"?
#   By default, uvicorn binds to 127.0.0.1 (localhost only).
#   In a container, we need to bind to 0.0.0.0 so the K8s
#   Service can reach the Pod from the cluster network.
# ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
    )
