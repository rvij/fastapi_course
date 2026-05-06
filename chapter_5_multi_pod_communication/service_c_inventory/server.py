"""
Service C — Inventory gRPC Server
===================================

This is a gRPC server that provides inventory management operations.
Unlike Service B (REST/FastAPI), this service uses gRPC for high-performance
inter-service communication.

gRPC Server Architecture:
  ┌─────────────────────────────────────────────────┐
  │              gRPC Server (Port 50051)            │
  │                                                  │
  │  ┌──────────────────────────────────────────┐   │
  │  │     InventoryServiceServicer             │   │
  │  │     ├── CheckStock(request) → response   │   │
  │  │     ├── UpdateStock(request) → response  │   │
  │  │     └── GetProduct(request) → response   │   │
  │  └──────────────────────────────────────────┘   │
  │                                                  │
  │  ┌──────────────────────────────────────────┐   │
  │  │     Health Checking Service              │   │
  │  │     (grpc.health.v1.Health)              │   │
  │  └──────────────────────────────────────────┘   │
  │                                                  │
  │  ┌──────────────────────────────────────────┐   │
  │  │     Server Reflection                    │   │
  │  │     (for debugging with grpcurl/grpcui)  │   │
  │  └──────────────────────────────────────────┘   │
  └─────────────────────────────────────────────────┘

Key gRPC Server Concepts:

1. SERVICER: The class that implements the RPC methods defined in the .proto file.
   - You subclass the generated *Servicer class.
   - You implement each RPC method.
   - The framework handles serialization/deserialization.

2. HEALTH CHECKING: gRPC has a standard health checking protocol (grpc.health.v1).
   - K8s can use gRPC health checks (K8s 1.24+) instead of HTTP probes.
   - The health service reports the status of each registered service.

3. REFLECTION: Allows clients to discover available services and methods at runtime.
   - Like Swagger/OpenAPI for gRPC.
   - Used by debugging tools: grpcurl, grpcui, Postman.
   - Should be DISABLED in production (security: don't expose your API schema).

4. GRACEFUL SHUTDOWN: gRPC servers support graceful shutdown:
   - Stop accepting new RPCs.
   - Wait for in-flight RPCs to complete (with a timeout).
   - Close the server and release resources.
   - This is essential in K8s when handling SIGTERM during Pod termination.

Kubernetes Context:
  - Exposed via ClusterIP Service on port 50051.
  - Only accessible within the cluster (no external access).
  - K8s gRPC health probes are used for liveness/readiness checks.
  - Runs with 2 replicas for availability.
"""

import asyncio
import logging
import os
import signal
import sys
from concurrent import futures

import grpc
from grpc_health.v1 import health as grpc_health
from grpc_health.v1 import health_pb2 as health_pb2
from grpc_health.v1 import health_pb2_grpc as health_pb2_grpc
from grpc_reflection.v1alpha import reflection

# ─────────────────────────────────────────────────────────────────────
# Import generated protobuf code.
# These files are created by running generate_proto.sh.
# ─────────────────────────────────────────────────────────────────────
from proto import inventory_pb2
from proto import inventory_pb2_grpc

# ─────────────────────────────────────────────────────────────────────
# Logging Configuration
# ─────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,  # Log to stdout for K8s log collection.
)
logger = logging.getLogger("service_c_inventory")


# ─────────────────────────────────────────────────────────────────────
# In-Memory Product/Inventory Store
# ─────────────────────────────────────────────────────────────────────
# In production, this would be backed by a database.
# The data structure stores product info and stock quantities.
# ─────────────────────────────────────────────────────────────────────

PRODUCTS = {
    "prod-1": {
        "product_id": "prod-1",
        "product_name": "Wireless Keyboard",
        "description": "Ergonomic wireless keyboard with backlit keys and 2.4GHz connectivity",
        "price": 59.99,
        "quantity": 150,
    },
    "prod-2": {
        "product_id": "prod-2",
        "product_name": "USB-C Hub",
        "description": "7-in-1 USB-C hub with HDMI, USB 3.0, SD card reader, and PD charging",
        "price": 34.99,
        "quantity": 75,
    },
    "prod-3": {
        "product_id": "prod-3",
        "product_name": "Mechanical Mouse",
        "description": "High-precision optical mouse with adjustable DPI and 6 programmable buttons",
        "price": 29.99,
        "quantity": 200,
    },
    "prod-4": {
        "product_id": "prod-4",
        "product_name": "Monitor Stand",
        "description": "Adjustable aluminum monitor stand with cable management and storage drawer",
        "price": 44.99,
        "quantity": 0,  # Out of stock — useful for testing!
    },
    "prod-5": {
        "product_id": "prod-5",
        "product_name": "Webcam HD",
        "description": "1080p HD webcam with auto-focus, noise-canceling microphone, and privacy shutter",
        "price": 79.99,
        "quantity": 50,
    },
}


# =====================================================================
# gRPC Servicer Implementation
# =====================================================================
# The servicer is the core of a gRPC server. It implements the RPC
# methods defined in the .proto file.
#
# Generated base class: inventory_pb2_grpc.InventoryServiceServicer
# You subclass it and implement each RPC method.
#
# Method signature:
#   async def MethodName(self, request, context) -> response
#
# Parameters:
#   - request: The deserialized protobuf message (auto-generated class)
#   - context: gRPC context with metadata, deadlines, and error reporting
#
# Return:
#   - A protobuf response message (auto-generated class)
#
# Error Handling:
#   - Use context.abort(code, message) to return gRPC errors
#   - Or context.set_code() + context.set_details() for more control
# =====================================================================


class InventoryServiceServicer(inventory_pb2_grpc.InventoryServiceServicer):
    """
    Implementation of the InventoryService gRPC service.

    Each method corresponds to an RPC defined in inventory.proto.
    The methods receive protobuf request objects and return protobuf
    response objects. Serialization/deserialization is handled
    automatically by the gRPC framework.
    """

    async def CheckStock(
        self,
        request: inventory_pb2.StockRequest,
        context: grpc.aio.ServicerContext,
    ) -> inventory_pb2.StockResponse:
        """
        Check the current stock level for a product.

        This is a unary RPC — the simplest gRPC pattern:
        one request in, one response out.

        Equivalent REST: GET /inventory/{product_id}/stock

        Args:
            request: StockRequest with product_id field.
            context: gRPC context for metadata and error reporting.

        Returns:
            StockResponse with current quantity and availability.

        Error Codes:
            NOT_FOUND: Product doesn't exist in the inventory.
            INVALID_ARGUMENT: product_id is empty.
        """
        product_id = request.product_id
        logger.info(f"CheckStock called for product_id={product_id}")

        # ── Validate input ──
        # In gRPC, input validation uses context.abort() to return
        # an error with a specific status code and message.
        if not product_id:
            # INVALID_ARGUMENT is the gRPC equivalent of HTTP 400.
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                "product_id is required and cannot be empty",
            )

        # ── Look up the product ──
        product = PRODUCTS.get(product_id)
        if product is None:
            # NOT_FOUND is the gRPC equivalent of HTTP 404.
            await context.abort(
                grpc.StatusCode.NOT_FOUND,
                f"Product '{product_id}' not found in inventory",
            )

        # ── Build and return the response ──
        # The response is a protobuf message (generated class).
        # Setting fields is done via constructor kwargs or attribute assignment.
        return inventory_pb2.StockResponse(
            product_id=product["product_id"],
            product_name=product["product_name"],
            quantity=product["quantity"],
            in_stock=product["quantity"] > 0,
        )

    async def UpdateStock(
        self,
        request: inventory_pb2.UpdateStockRequest,
        context: grpc.aio.ServicerContext,
    ) -> inventory_pb2.StockResponse:
        """
        Update the stock quantity for a product.

        Adjusts the stock level by the specified quantity_change:
        - Positive: Add stock (e.g., restocking from supplier)
        - Negative: Remove stock (e.g., units sold)

        In a real system, you'd want:
        - Optimistic locking (prevent race conditions)
        - Audit logging (who changed what, when)
        - Event publishing (notify other services of stock changes)

        Error Codes:
            NOT_FOUND: Product doesn't exist.
            INVALID_ARGUMENT: Empty product_id or invalid quantity.
            FAILED_PRECONDITION: Not enough stock for the deduction.
        """
        product_id = request.product_id
        quantity_change = request.quantity_change

        logger.info(
            f"UpdateStock called: product_id={product_id}, "
            f"quantity_change={quantity_change}"
        )

        # ── Validate input ──
        if not product_id:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                "product_id is required",
            )

        if quantity_change == 0:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                "quantity_change must be non-zero",
            )

        # ── Look up the product ──
        product = PRODUCTS.get(product_id)
        if product is None:
            await context.abort(
                grpc.StatusCode.NOT_FOUND,
                f"Product '{product_id}' not found in inventory",
            )

        # ── Check for sufficient stock (if decrementing) ──
        new_quantity = product["quantity"] + quantity_change
        if new_quantity < 0:
            # FAILED_PRECONDITION: The operation can't be completed
            # given the current state (insufficient stock).
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION,
                f"Insufficient stock for '{product_id}': "
                f"current={product['quantity']}, requested_change={quantity_change}",
            )

        # ── Apply the update ──
        product["quantity"] = new_quantity

        logger.info(
            f"Stock updated: product_id={product_id}, "
            f"new_quantity={new_quantity}"
        )

        return inventory_pb2.StockResponse(
            product_id=product["product_id"],
            product_name=product["product_name"],
            quantity=product["quantity"],
            in_stock=product["quantity"] > 0,
        )

    async def GetProduct(
        self,
        request: inventory_pb2.ProductRequest,
        context: grpc.aio.ServicerContext,
    ) -> inventory_pb2.ProductResponse:
        """
        Get complete product details.

        Returns all product information including name, description,
        price, and current stock level.

        Error Codes:
            NOT_FOUND: Product doesn't exist.
        """
        product_id = request.product_id
        logger.info(f"GetProduct called for product_id={product_id}")

        if not product_id:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                "product_id is required",
            )

        product = PRODUCTS.get(product_id)
        if product is None:
            await context.abort(
                grpc.StatusCode.NOT_FOUND,
                f"Product '{product_id}' not found",
            )

        return inventory_pb2.ProductResponse(
            product_id=product["product_id"],
            product_name=product["product_name"],
            description=product["description"],
            price=product["price"],
            quantity=product["quantity"],
            in_stock=product["quantity"] > 0,
        )


# =====================================================================
# Server Startup and Shutdown
# =====================================================================


async def serve() -> None:
    """
    Start the gRPC server with health checking and reflection.

    Server Configuration:
    ─────────────────────
    - Port: 50051 (conventional gRPC port, configurable via GRPC_PORT env var)
    - Workers: ThreadPoolExecutor for handling concurrent RPCs
    - Health: grpc.health.v1.Health service for K8s probes
    - Reflection: Service discovery for debugging tools
    - Graceful shutdown: Handles SIGTERM from K8s

    In Kubernetes:
    - The server binds to 0.0.0.0 (all interfaces) so the ClusterIP
      Service can reach it from the cluster network.
    - The ClusterIP Service maps port 50051 to this Pod.
    - gRPC health checks (K8s 1.24+) call the Health service directly.
    """
    # ── Get configuration from environment ──
    port = os.getenv("GRPC_PORT", "50051")
    pod_name = os.getenv("HOSTNAME", "unknown")

    # ── Create the gRPC server ──
    # max_workers: Number of threads for handling RPCs.
    # In our case, we use async (grpc.aio), so this is for compatibility.
    server = grpc.aio.server(
        futures.ThreadPoolExecutor(max_workers=10),
        options=[
            # Maximum message sizes (4MB).
            ("grpc.max_receive_message_length", 4 * 1024 * 1024),
            ("grpc.max_send_message_length", 4 * 1024 * 1024),
        ],
    )

    # ── Register the Inventory Service ──
    # This connects our servicer implementation to the gRPC server.
    # The generated function add_InventoryServiceServicer_to_server
    # binds the servicer methods to the server's routing table.
    inventory_servicer = InventoryServiceServicer()
    inventory_pb2_grpc.add_InventoryServiceServicer_to_server(
        inventory_servicer, server
    )

    # ── Register Health Checking Service ──
    # gRPC has a standard health checking protocol defined in:
    #   grpc/health/v1/health.proto
    #
    # It provides:
    #   rpc Check(HealthCheckRequest) returns (HealthCheckResponse);
    #   rpc Watch(HealthCheckRequest) returns (stream HealthCheckResponse);
    #
    # Kubernetes can use gRPC health checks instead of HTTP:
    #   livenessProbe:
    #     grpc:
    #       port: 50051
    #       service: "inventory.InventoryService"
    #
    # Status values:
    #   SERVING     → Service is healthy and can handle requests
    #   NOT_SERVING → Service is unhealthy (K8s will take action)
    #   UNKNOWN     → Service status is unknown
    health_servicer = grpc_health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)

    # Set initial health status for our service.
    # The service name must match the fully-qualified proto service name.
    health_servicer.set(
        "inventory.InventoryService",
        health_pb2.HealthCheckResponse.SERVING,
    )
    # Also set the overall server health (empty string = server-wide).
    health_servicer.set(
        "",
        health_pb2.HealthCheckResponse.SERVING,
    )

    # ── Enable Server Reflection ──
    # Reflection allows clients to discover available services and their
    # methods at runtime, without having the .proto file.
    #
    # Usage with grpcurl (like curl for gRPC):
    #   # List all services:
    #   grpcurl -plaintext localhost:50051 list
    #
    #   # Describe a service:
    #   grpcurl -plaintext localhost:50051 describe inventory.InventoryService
    #
    #   # Call a method:
    #   grpcurl -plaintext -d '{"product_id": "prod-1"}' \
    #     localhost:50051 inventory.InventoryService/CheckStock
    #
    # ⚠️ SECURITY: Disable reflection in production to prevent
    # attackers from discovering your API schema.
    service_names = (
        inventory_pb2.DESCRIPTOR.services_by_name["InventoryService"].full_name,
        reflection.SERVICE_NAME,  # Include the reflection service itself.
    )
    reflection.enable_server_reflection(service_names, server)

    # ── Bind to the port and start serving ──
    listen_addr = f"[::]:{port}"  # [::] is the IPv6 equivalent of 0.0.0.0
    server.add_insecure_port(listen_addr)
    await server.start()

    logger.info(
        f"gRPC Inventory Service started on {listen_addr} "
        f"(pod: {pod_name})"
    )
    logger.info(f"Loaded {len(PRODUCTS)} products into inventory")
    logger.info("Health checking and reflection enabled")

    # ── Graceful Shutdown Handler ──
    # When Kubernetes terminates a Pod, it sends SIGTERM.
    # We need to:
    #   1. Stop accepting new RPCs
    #   2. Wait for in-flight RPCs to complete
    #   3. Shut down cleanly
    #
    # The grace period should be LESS than the K8s
    # terminationGracePeriodSeconds (default 30s) to ensure
    # the server shuts down before K8s sends SIGKILL.
    shutdown_event = asyncio.Event()

    def _signal_handler(sig, frame):
        """Handle SIGTERM/SIGINT for graceful shutdown."""
        logger.info(f"Received signal {sig}. Initiating graceful shutdown...")
        shutdown_event.set()

    # Register signal handlers.
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    # Wait for shutdown signal.
    await shutdown_event.wait()

    # ── Perform graceful shutdown ──
    # Set health status to NOT_SERVING so K8s stops sending traffic.
    health_servicer.set(
        "inventory.InventoryService",
        health_pb2.HealthCheckResponse.NOT_SERVING,
    )
    health_servicer.set(
        "",
        health_pb2.HealthCheckResponse.NOT_SERVING,
    )

    logger.info("Health status set to NOT_SERVING. Draining connections...")

    # Grace period: wait up to 10 seconds for in-flight RPCs.
    # After this, forcefully terminate remaining RPCs.
    await server.stop(grace=10)

    logger.info("gRPC server stopped. Goodbye!")


# ─────────────────────────────────────────────────────────────────────
# Entry Point
# ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    asyncio.run(serve())
