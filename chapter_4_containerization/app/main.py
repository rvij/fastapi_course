"""
Chapter 4: Containerized FastAPI Application
=============================================

This is a realistic FastAPI application designed to demonstrate containerization
best practices. It connects to PostgreSQL (via SQLAlchemy async) and Redis (for
caching), and exposes health/readiness endpoints that container orchestrators
(Docker, Kubernetes) use to manage the application lifecycle.

Key containerization concepts demonstrated:
- Lifespan management: Properly initializing and tearing down external connections
- Health checks: Liveness (/health) and readiness (/ready) endpoints
- Configuration from environment: All settings injected via env vars (see config.py)
- Graceful shutdown: Cleaning up database pools and Redis connections on SIGTERM
"""

from contextlib import asynccontextmanager
from datetime import datetime
from typing import AsyncGenerator

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database import async_engine, AsyncSessionLocal, Base, Item
from cache import redis_client, get_cached, set_cached, delete_cached


# ---------------------------------------------------------------------------
# Lifespan Manager
# ---------------------------------------------------------------------------
# FastAPI's lifespan context manager replaces the older @app.on_event("startup")
# and @app.on_event("shutdown") hooks. It runs ONCE when the application starts
# and provides a clean teardown path when the application shuts down.
#
# In a containerized environment, this is critical because:
# 1. Docker sends SIGTERM to stop containers — we need to close DB pools cleanly
# 2. Kubernetes runs pre-stop hooks — our app must release resources promptly
# 3. Connection pools that aren't closed can cause "too many connections" errors
#    on the database when containers are cycled during deployments
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Manage application startup and shutdown.

    Startup:
      - Create database tables (in dev; use Alembic migrations in production)
      - Verify database connectivity
      - Verify Redis connectivity

    Shutdown:
      - Close database engine (returns all connections to the pool, then closes)
      - Close Redis connection
    """
    # --- Startup ---
    print(f"[startup] Starting application in '{settings.APP_ENV}' environment")

    # Create tables — in production, you'd use Alembic migrations instead.
    # We keep this here for development convenience so `docker compose up`
    # gives you a working app without running migrations manually.
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("[startup] Database tables created/verified")

    # Verify Redis is reachable. If Redis is down at startup, we log a warning
    # but don't crash — the app can still serve requests, just without caching.
    try:
        await redis_client.ping()
        print("[startup] Redis connection verified")
    except Exception as e:
        print(f"[startup] WARNING: Redis not available: {e}")

    # Yield control to the application. Everything after yield runs on shutdown.
    yield

    # --- Shutdown ---
    print("[shutdown] Shutting down application...")

    # Dispose of the SQLAlchemy engine. This closes all connections in the pool.
    # Without this, connections may linger and exhaust the database's connection
    # limit, especially during rolling deployments where old and new containers
    # overlap.
    await async_engine.dispose()
    print("[shutdown] Database connections closed")

    # Close Redis connection gracefully.
    await redis_client.close()
    print("[shutdown] Redis connection closed")


# ---------------------------------------------------------------------------
# Application Factory
# ---------------------------------------------------------------------------
# We create the FastAPI app with metadata that shows up in the auto-generated
# OpenAPI docs (Swagger UI). In production, you might conditionally disable
# the docs endpoints for security.
# ---------------------------------------------------------------------------

app = FastAPI(
    title="FastAPI Containerization Demo",
    description="A production-ready FastAPI app demonstrating Docker best practices",
    version="1.0.0",
    lifespan=lifespan,
    # In production, you might want to disable docs:
    # docs_url=None if settings.APP_ENV == "production" else "/docs",
    # redoc_url=None if settings.APP_ENV == "production" else "/redoc",
)


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------
# These define the shape of request/response data. Keeping them in main.py
# for simplicity — in a larger app, they'd live in a schemas/ directory.
# ---------------------------------------------------------------------------

class ItemCreate(BaseModel):
    """Schema for creating a new item."""
    name: str
    description: str | None = None
    price: float

    model_config = {"json_schema_extra": {
        "examples": [
            {
                "name": "Widget",
                "description": "A high-quality widget",
                "price": 29.99,
            }
        ]
    }}


class ItemResponse(BaseModel):
    """Schema for item responses. Maps directly from the ORM model."""
    id: int
    name: str
    description: str | None
    price: float
    created_at: datetime

    model_config = {"from_attributes": True}


class HealthResponse(BaseModel):
    """Schema for health check responses."""
    status: str
    timestamp: datetime
    database: str
    redis: str
    environment: str


# ---------------------------------------------------------------------------
# Dependency: Database Session
# ---------------------------------------------------------------------------
# This dependency creates a new database session for each request and ensures
# it's properly closed when the request completes. FastAPI's Depends() system
# handles the generator lifecycle automatically.
# ---------------------------------------------------------------------------

async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Provide a transactional database session for a single request.

    The session is committed if the request handler succeeds, or rolled back
    if an exception occurs. This ensures database consistency.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ---------------------------------------------------------------------------
# Health Check Endpoints
# ---------------------------------------------------------------------------
# These endpoints are CRITICAL for containerized deployments.
#
# /health (Liveness Probe):
#   - "Is this process alive and able to handle HTTP requests?"
#   - If this fails, the container should be RESTARTED.
#   - Docker: HEALTHCHECK directive in Dockerfile
#   - Kubernetes: livenessProbe
#
# /ready (Readiness Probe):
#   - "Can this instance handle traffic right now?"
#   - Checks actual connectivity to dependencies (DB, Redis)
#   - If this fails, the container should be REMOVED from the load balancer
#     but NOT restarted (the dependency might recover on its own).
#   - Kubernetes: readinessProbe
#
# Why two endpoints?
#   Imagine your database is temporarily down. The API process is alive (liveness=ok)
#   but can't serve user requests (readiness=fail). You want the load balancer to
#   stop sending traffic, but you DON'T want to restart the container — the DB
#   will come back, and restarting won't help.
# ---------------------------------------------------------------------------

@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Infrastructure"],
    summary="Liveness and health check",
)
async def health_check():
    """
    Health check endpoint for container orchestrators.

    Checks connectivity to PostgreSQL and Redis. Returns the status of each
    dependency so operators can quickly identify which component is failing.

    This endpoint is called by:
    - Docker HEALTHCHECK instruction (every 30s by default)
    - Kubernetes liveness/readiness probes
    - Load balancer health checks
    - Monitoring systems (Prometheus, Datadog, etc.)
    """
    db_status = "healthy"
    redis_status = "healthy"

    # Check database connectivity by executing a simple query.
    # We use "SELECT 1" because it's the lightest possible query — it doesn't
    # touch any tables and returns immediately.
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as e:
        db_status = f"unhealthy: {str(e)}"

    # Check Redis connectivity with a PING command.
    # Redis PING returns PONG if the server is alive and accepting commands.
    try:
        await redis_client.ping()
    except Exception as e:
        redis_status = f"unhealthy: {str(e)}"

    # Determine overall status. If any dependency is down, the overall status
    # reflects that. The HTTP status code remains 200 for liveness (the process
    # IS alive), but the body indicates which dependencies are failing.
    overall = "healthy" if db_status == "healthy" and redis_status == "healthy" else "degraded"

    return HealthResponse(
        status=overall,
        timestamp=datetime.utcnow(),
        database=db_status,
        redis=redis_status,
        environment=settings.APP_ENV,
    )


@app.get(
    "/ready",
    tags=["Infrastructure"],
    summary="Readiness check",
)
async def readiness_check():
    """
    Readiness probe — checks if this instance can serve traffic.

    Unlike /health, this returns HTTP 503 if dependencies are unavailable,
    signaling to load balancers and orchestrators that this instance should
    not receive traffic.
    """
    errors = []

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as e:
        errors.append(f"database: {str(e)}")

    try:
        await redis_client.ping()
    except Exception as e:
        errors.append(f"redis: {str(e)}")

    if errors:
        # Return 503 Service Unavailable — the standard HTTP status for
        # "I'm alive but can't handle requests right now."
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "not ready",
                "errors": errors,
                "timestamp": datetime.utcnow().isoformat(),
            },
        )

    return {"status": "ready", "timestamp": datetime.utcnow().isoformat()}


# ---------------------------------------------------------------------------
# CRUD Endpoints
# ---------------------------------------------------------------------------
# These are sample endpoints demonstrating a typical FastAPI pattern with:
# - SQLAlchemy async for database operations
# - Redis caching for read-heavy endpoints
# - Proper error handling and HTTP status codes
# - Pydantic models for request validation and response serialization
# ---------------------------------------------------------------------------

@app.post(
    "/items",
    response_model=ItemResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Items"],
    summary="Create a new item",
)
async def create_item(
    item: ItemCreate,
    session: AsyncSession = Depends(get_session),
):
    """
    Create a new item in the database.

    After creating, we invalidate the items list cache so subsequent GET /items
    requests reflect the new item. This is a simple cache invalidation strategy;
    in production you might use more sophisticated patterns (cache-aside,
    write-through, event-driven invalidation).
    """
    db_item = Item(
        name=item.name,
        description=item.description,
        price=item.price,
    )
    session.add(db_item)
    await session.flush()  # Flush to get the generated ID without committing
    await session.refresh(db_item)  # Refresh to load all fields (like created_at)

    # Invalidate the list cache since we've added a new item.
    # We don't update the cache (write-through) because the list might be
    # paginated or filtered, making selective invalidation complex.
    await delete_cached("items:all")

    return db_item


@app.get(
    "/items",
    response_model=list[ItemResponse],
    tags=["Items"],
    summary="List all items",
)
async def list_items(
    session: AsyncSession = Depends(get_session),
):
    """
    Retrieve all items, with Redis caching.

    This endpoint demonstrates the cache-aside pattern:
    1. Check Redis for cached data
    2. If cache hit → return cached data (fast path, ~1ms)
    3. If cache miss → query database, store in cache, return data

    The cache TTL (60 seconds) balances freshness vs. performance. For a
    high-traffic API, even a short TTL dramatically reduces database load.
    """
    import json

    # Try to get from cache first.
    cached = await get_cached("items:all")
    if cached:
        # Cache hit — parse the JSON string back into a list of dicts.
        # This avoids a database round-trip entirely.
        return json.loads(cached)

    # Cache miss — query the database.
    result = await session.execute(select(Item).order_by(Item.created_at.desc()))
    items = result.scalars().all()

    # Serialize and cache the result for 60 seconds.
    # We serialize to JSON because Redis stores strings (or bytes), not Python objects.
    items_data = [
        {
            "id": item.id,
            "name": item.name,
            "description": item.description,
            "price": item.price,
            "created_at": item.created_at.isoformat(),
        }
        for item in items
    ]
    await set_cached("items:all", json.dumps(items_data), ttl=60)

    return items


@app.get(
    "/items/{item_id}",
    response_model=ItemResponse,
    tags=["Items"],
    summary="Get a specific item",
)
async def get_item(
    item_id: int,
    session: AsyncSession = Depends(get_session),
):
    """
    Retrieve a single item by ID, with per-item caching.

    Individual item caching is useful when specific items are accessed frequently
    (e.g., a popular product page). The cache key includes the item ID for
    uniqueness.
    """
    import json

    cache_key = f"items:{item_id}"

    # Try cache first.
    cached = await get_cached(cache_key)
    if cached:
        return json.loads(cached)

    # Query database.
    result = await session.execute(select(Item).where(Item.id == item_id))
    item = result.scalar_one_or_none()

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )

    # Cache for 5 minutes — individual items change less frequently.
    item_data = {
        "id": item.id,
        "name": item.name,
        "description": item.description,
        "price": item.price,
        "created_at": item.created_at.isoformat(),
    }
    await set_cached(cache_key, json.dumps(item_data), ttl=300)

    return item


@app.delete(
    "/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Items"],
    summary="Delete an item",
)
async def delete_item(
    item_id: int,
    session: AsyncSession = Depends(get_session),
):
    """
    Delete an item by ID.

    Invalidates both the individual item cache and the list cache to ensure
    consistency. In a distributed system, cache invalidation is one of the
    hardest problems — this simple approach works for single-service deployments.
    """
    result = await session.execute(select(Item).where(Item.id == item_id))
    item = result.scalar_one_or_none()

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )

    await session.delete(item)

    # Invalidate caches — both the specific item and the list.
    await delete_cached(f"items:{item_id}")
    await delete_cached("items:all")


# ---------------------------------------------------------------------------
# Root Endpoint
# ---------------------------------------------------------------------------

@app.get("/", tags=["Root"])
async def root():
    """
    Root endpoint — useful for quick smoke tests.

    In production, this might redirect to /docs or return API metadata.
    """
    return {
        "service": "FastAPI Containerization Demo",
        "version": "1.0.0",
        "environment": settings.APP_ENV,
        "docs": "/docs",
    }
