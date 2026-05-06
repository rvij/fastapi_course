# =============================================================================
# Chapter 6: Observability — Example Service with Full Instrumentation
# =============================================================================
#
# This module demonstrates how to instrument business logic with observability
# tools. It shows the patterns you'll use in EVERY service:
#
#   1. Manual span creation: Wrap important operations in spans so they
#      appear in the trace waterfall in Jaeger.
#
#   2. Span events: Add timestamped annotations to spans (like bookmarks)
#      that mark when important things happen within an operation.
#
#   3. Span attributes: Add key-value metadata to spans for filtering and
#      debugging (e.g., order_id, user_id, item_count).
#
#   4. Exception recording: When an operation fails, record the exception
#      on the span so it shows up in Jaeger with the full stack trace.
#
#   5. Custom business metrics: Track domain-specific numbers like
#      orders processed, revenue, items sold.
#
#   6. Structured logging: Log events with context that correlates to traces.
#
#   7. Outbound HTTP calls: Call external services with propagated trace
#      context so the downstream service's spans appear in the same trace.
#
# IN A REAL APPLICATION:
# =====================
# This module would be your domain service (OrderService, PaymentService, etc.).
# The instrumentation patterns shown here apply to any business logic.
# =============================================================================

from __future__ import annotations

import asyncio
import random
from typing import Any

import httpx
from opentelemetry import trace
from opentelemetry.trace import StatusCode

from app.logging_config import get_logger
from app.telemetry import app_metrics, get_tracer

log = get_logger(__name__)

# Get a tracer for this module. The name appears as the "instrumentation scope"
# in Jaeger, helping you identify which module created each span.
tracer = get_tracer(__name__)


# =============================================================================
# ORDER MODELS
# =============================================================================
# Simple data models for the example. In a real app, these would be Pydantic
# models or database ORM models.
# =============================================================================


class Order:
    """Simple order representation for the example."""

    def __init__(
        self,
        order_id: int,
        user_id: int,
        items: list[dict[str, Any]],
        total_amount: float,
    ) -> None:
        self.order_id = order_id
        self.user_id = user_id
        self.items = items
        self.total_amount = total_amount
        self.status = "pending"

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "user_id": self.user_id,
            "items": self.items,
            "total_amount": self.total_amount,
            "status": self.status,
        }


# =============================================================================
# SIMULATED DATA
# =============================================================================

_SAMPLE_ORDERS: dict[int, Order] = {
    1: Order(
        order_id=1,
        user_id=42,
        items=[
            {"name": "Widget", "quantity": 2, "price": 29.99},
            {"name": "Gadget", "quantity": 1, "price": 49.99},
        ],
        total_amount=109.97,
    ),
    2: Order(
        order_id=2,
        user_id=99,
        items=[
            {"name": "Doohickey", "quantity": 5, "price": 9.99},
        ],
        total_amount=49.95,
    ),
    3: Order(
        order_id=3,
        user_id=42,
        items=[
            {"name": "Thingamajig", "quantity": 1, "price": 199.99},
        ],
        total_amount=199.99,
    ),
}


# =============================================================================
# ORDER SERVICE
# =============================================================================


class OrderService:
    """
    Example service demonstrating production-grade instrumentation.

    Every public method is instrumented with:
      - A manual span (appears in Jaeger trace waterfall)
      - Structured logging (appears in log aggregator)
      - Metrics recording (appears in Prometheus/Grafana)

    This separation of concerns means:
      - Traces show you WHERE time is spent
      - Logs show you WHAT happened in detail
      - Metrics show you HOW MUCH is happening overall
    """

    # =========================================================================
    # GET ORDER BY ID
    # =========================================================================

    async def get_order(self, order_id: int) -> dict[str, Any] | None:
        """
        Retrieve an order by ID.

        This demonstrates:
          1. Manual span creation with tracer.start_as_current_span()
          2. Adding span attributes for filtering in Jaeger
          3. Adding span events as timestamps within the operation
          4. Recording exceptions on the span when things go wrong
          5. Logging with trace correlation
        """
        # ─── Create a span for this operation ───
        # tracer.start_as_current_span() creates a new span and makes it the
        # "current" span. Any child spans created inside this block will
        # automatically become children of this span.
        #
        # The span name should describe the operation, not the method name.
        # Use the format: "module.operation" or "service.operation"
        with tracer.start_as_current_span(
            "OrderService.get_order",
            # kind=SpanKind.INTERNAL is the default for in-process operations.
            # Use SpanKind.CLIENT for outbound calls, SpanKind.SERVER for handlers.
        ) as span:
            # ─── Add span attributes ───
            # Attributes are key-value pairs that describe the operation.
            # You can filter by these in Jaeger: "order.id = 42"
            #
            # Naming convention: Use dot-separated namespaces.
            # "order.id" not "order_id" — this matches OTel semantic conventions.
            span.set_attribute("order.id", order_id)

            # ─── Log the operation start ───
            # Notice we don't need to pass trace_id here — the trace context
            # processor in logging_config.py adds it automatically.
            log.info("fetching_order", order_id=order_id)

            # ─── Simulate database lookup ───
            await self._simulate_db_query(order_id)

            order = _SAMPLE_ORDERS.get(order_id)

            if order is None:
                # ─── Record that we didn't find the order ───
                # This is NOT an error (it's a valid "not found" response),
                # so we use a span event, not an error status.
                span.add_event(
                    "order_not_found",
                    attributes={"order.id": order_id},
                )
                log.info("order_not_found", order_id=order_id)
                return None

            # ─── Add more attributes now that we have the order ───
            span.set_attribute("order.user_id", order.user_id)
            span.set_attribute("order.total_amount", order.total_amount)
            span.set_attribute("order.item_count", len(order.items))

            # ─── Span event: mark a milestone ───
            # Events are like bookmarks within a span. They have a name,
            # a timestamp (automatic), and optional attributes.
            span.add_event(
                "order_retrieved",
                attributes={
                    "order.item_count": len(order.items),
                    "order.total_amount": order.total_amount,
                },
            )

            log.info(
                "order_retrieved",
                order_id=order_id,
                user_id=order.user_id,
                total_amount=order.total_amount,
            )

            return order.to_dict()

    # =========================================================================
    # LIST ORDERS
    # =========================================================================

    async def list_orders(self) -> list[dict[str, Any]]:
        """
        List all orders.

        Demonstrates a simpler span with just attributes and logging.
        """
        with tracer.start_as_current_span("OrderService.list_orders") as span:
            log.info("listing_orders")

            await self._simulate_db_query(query_type="list")

            orders = [order.to_dict() for order in _SAMPLE_ORDERS.values()]

            span.set_attribute("result.count", len(orders))
            span.add_event("orders_listed", attributes={"count": len(orders)})

            log.info("orders_listed", count=len(orders))

            return orders

    # =========================================================================
    # PROCESS ORDER (complex operation with multiple spans)
    # =========================================================================

    async def process_order(self, order_id: int) -> dict[str, Any]:
        """
        Process an order: validate → check inventory → charge → confirm.

        This demonstrates:
          1. Multiple nested spans showing the workflow in Jaeger
          2. Recording business metrics (orders_processed, order_amount)
          3. Exception handling with span error recording
          4. Calling an external service with trace context propagation
          5. How a multi-step business operation appears in a trace

        In Jaeger, this will look like:

          process_order                         [0ms ────────── 300ms]
            ├── validate_order                  [5ms ── 30ms]
            ├── check_inventory (HTTP call)     [35ms ──── 200ms]
            ├── charge_payment                  [205ms ── 270ms]
            └── confirm_order                   [275ms ─ 300ms]
        """
        with tracer.start_as_current_span("OrderService.process_order") as span:
            span.set_attribute("order.id", order_id)
            log.info("processing_order", order_id=order_id)

            # Step 1: Validate the order
            order = await self._validate_order(order_id)

            # Step 2: Check inventory via external service call
            # This demonstrates distributed tracing — the trace context
            # propagates to the downstream service.
            await self._check_inventory(order)

            # Step 3: Charge payment
            await self._charge_payment(order)

            # Step 4: Confirm the order
            order.status = "confirmed"

            with tracer.start_as_current_span("OrderService.confirm_order") as confirm_span:
                confirm_span.set_attribute("order.id", order.order_id)
                confirm_span.add_event("order_confirmed")
                await asyncio.sleep(0.01)  # Simulate DB update

            # ─── Record business metrics ───
            # These metrics track what the BUSINESS cares about, not just
            # HTTP request counts. In Grafana, you might have a dashboard
            # showing: "Orders processed per minute" and "Revenue per hour"
            if app_metrics:
                app_metrics.orders_processed.add(
                    1,
                    {
                        "order.status": "confirmed",
                        "order.user_id": str(order.user_id),
                    },
                )
                app_metrics.order_amount.record(
                    order.total_amount,
                    {"order.currency": "USD"},
                )

            span.set_attribute("order.status", "confirmed")
            span.set_attribute("order.total_amount", order.total_amount)
            span.add_event(
                "order_processing_complete",
                attributes={"order.status": "confirmed"},
            )

            log.info(
                "order_processed",
                order_id=order.order_id,
                status="confirmed",
                total_amount=order.total_amount,
                _always_log=True,  # Always log order completions (never sample these).
            )

            return order.to_dict()

    # =========================================================================
    # PRIVATE HELPER METHODS (each creates its own span)
    # =========================================================================

    async def _validate_order(self, order_id: int) -> Order:
        """
        Validate that the order exists and is in a valid state.

        Demonstrates recording exceptions on spans when validation fails.
        """
        with tracer.start_as_current_span("OrderService.validate_order") as span:
            span.set_attribute("order.id", order_id)

            # Simulate validation time.
            await asyncio.sleep(0.01)

            order = _SAMPLE_ORDERS.get(order_id)
            if order is None:
                # ─── Record the exception on the span ───
                # This makes the span appear RED in Jaeger with the full
                # exception details. It's different from span.set_status(ERROR):
                #   - record_exception: Adds an exception event (visible in span details)
                #   - set_status(ERROR): Marks the span as failed (visible in span summary)
                # You typically want BOTH.
                error = ValueError(f"Order {order_id} not found")
                span.set_status(StatusCode.ERROR, description=str(error))
                span.record_exception(error)
                log.error("order_validation_failed", order_id=order_id, reason="not_found")
                raise error

            span.add_event("validation_passed")
            log.info("order_validated", order_id=order_id)
            return order

    async def _check_inventory(self, order: Order) -> None:
        """
        Check inventory by calling an external service.

        This demonstrates DISTRIBUTED TRACING:
          1. We create a span for the outbound call
          2. httpx auto-instrumentation injects the traceparent header
          3. The downstream service (if instrumented) creates child spans
          4. In Jaeger, you see the full call chain across services

        Even if the external service isn't instrumented with OTel, YOU still
        get a span for the outbound call showing latency and status.
        """
        with tracer.start_as_current_span("OrderService.check_inventory") as span:
            span.set_attribute("order.id", order.order_id)
            span.set_attribute("order.item_count", len(order.items))

            log.info(
                "checking_inventory",
                order_id=order.order_id,
                item_count=len(order.items),
            )

            try:
                # Make an HTTP call to the "inventory service."
                # In reality, this would be a real service URL.
                # httpx auto-instrumentation (set up in telemetry.py) automatically:
                #   1. Creates a span for this HTTP call
                #   2. Injects traceparent header into the request
                #   3. Records the response status on the span
                #
                # We use a public API as a stand-in to demonstrate the pattern.
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(
                        "https://httpbin.org/delay/0",
                        params={"order_id": order.order_id},
                    )
                    span.set_attribute("inventory.status_code", response.status_code)
                    span.add_event("inventory_checked", attributes={"status": "in_stock"})

                    log.info(
                        "inventory_checked",
                        order_id=order.order_id,
                        status_code=response.status_code,
                    )

            except httpx.TimeoutException as exc:
                # ─── Handle timeout gracefully ───
                # The external service is slow, but we might be able to proceed
                # (e.g., with a cached inventory check or optimistic processing).
                span.set_status(StatusCode.ERROR, description="Inventory check timed out")
                span.record_exception(exc)
                log.warning(
                    "inventory_check_timeout",
                    order_id=order.order_id,
                    error=str(exc),
                )
                # In a real app, you might fall back to a cache or proceed optimistically.

            except httpx.HTTPError as exc:
                # ─── Handle HTTP errors ───
                span.set_status(StatusCode.ERROR, description=str(exc))
                span.record_exception(exc)
                log.error(
                    "inventory_check_failed",
                    order_id=order.order_id,
                    error=str(exc),
                )
                # Depending on your business rules, you might still proceed
                # or fail the order. Here we continue (optimistic processing).

    async def _charge_payment(self, order: Order) -> None:
        """
        Simulate charging payment for the order.

        Demonstrates adding span events for each step within a sub-operation
        and recording business-relevant attributes.
        """
        with tracer.start_as_current_span("OrderService.charge_payment") as span:
            span.set_attribute("order.id", order.order_id)
            span.set_attribute("payment.amount", order.total_amount)
            span.set_attribute("payment.currency", "USD")

            log.info(
                "charging_payment",
                order_id=order.order_id,
                amount=order.total_amount,
            )

            # Simulate payment processing steps.
            span.add_event("payment_authorization_started")
            await asyncio.sleep(0.02)  # Simulate auth call

            span.add_event("payment_authorized")
            await asyncio.sleep(0.01)  # Simulate capture call

            span.add_event(
                "payment_captured",
                attributes={
                    "payment.transaction_id": f"txn_{random.randint(100000, 999999)}",
                    "payment.amount": order.total_amount,
                },
            )

            log.info(
                "payment_charged",
                order_id=order.order_id,
                amount=order.total_amount,
            )

    # =========================================================================
    # SIMULATED DATABASE QUERY
    # =========================================================================

    async def _simulate_db_query(
        self,
        order_id: int | None = None,
        query_type: str = "select",
    ) -> None:
        """
        Simulate a database query with its own span.

        In a real app, your ORM (SQLAlchemy, Tortoise) would be auto-instrumented
        by OTel, creating these spans automatically. This shows what they look like.
        """
        with tracer.start_as_current_span("db.query") as span:
            # OTel semantic conventions for database spans:
            span.set_attribute("db.system", "postgresql")
            span.set_attribute("db.operation", query_type.upper())
            span.set_attribute("db.name", "orders")

            if order_id is not None:
                span.set_attribute("db.statement", f"SELECT * FROM orders WHERE id = {order_id}")
            else:
                span.set_attribute("db.statement", "SELECT * FROM orders")

            # Simulate query execution time (10-50ms).
            await asyncio.sleep(random.uniform(0.01, 0.05))

            span.add_event("query_executed")
