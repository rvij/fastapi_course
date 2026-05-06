"""
main.py — Application Factory & Wiring
=======================================

This is the entry point for the FastAPI application.  It wires together:
1. **Lifespan** — startup/shutdown lifecycle management.
2. **Routers** — modular route registration (items, users).
3. **Middleware** — request processing pipeline.
4. **Exception handlers** — structured error responses.
5. **OpenAPI customization** — branded docs and schema extensions.

Run with::

    uvicorn main:app --reload --port 8000

Architecture Overview
---------------------
::

    main.py (this file)
    ├── lifespan()              → startup/shutdown lifecycle
    ├── app = FastAPI(...)      → core application
    ├── include_router(items)   → /items/* routes
    ├── include_router(users)   → /users/* routes
    ├── add_middleware(...)      → request pipeline
    ├── exception_handlers      → error formatting
    └── openapi customization   → /docs, /redoc, /openapi.json
"""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, ORJSONResponse

# Our modules.
from exception_handlers import register_exception_handlers
from middleware import LoggingMiddleware, RequestIDMiddleware, TimingMiddleware
from openapi_config import TAGS_METADATA, create_custom_openapi, custom_swagger_ui_html
from routers import items, users

# ---------------------------------------------------------------------------
# Logging Configuration
# ---------------------------------------------------------------------------
# Configure basic logging so our middleware and background tasks produce
# visible output.  In production, use structured logging (structlog)
# with JSON output piped to your log aggregator.
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("fastapi_mastery.main")


# ===========================================================================
# Lifespan Context Manager
# ===========================================================================
# The lifespan function replaces the deprecated @app.on_event("startup")
# and @app.on_event("shutdown") decorators.  It uses Python's async
# context manager protocol:
#
#   - Code BEFORE ``yield`` runs on startup.
#   - Code AFTER ``yield`` runs on shutdown.
#   - The ``yield`` itself is where the application runs and serves requests.
#
# The context manager receives the FastAPI ``app`` instance, so you can
# attach resources to ``app.state`` for access throughout the application.
#
# Common Use Cases:
# -----------------
# Startup:
#   - Create database connection pools (asyncpg, databases, SQLAlchemy)
#   - Load ML models into memory
#   - Warm up caches (Redis, Memcached)
#   - Start background schedulers
#   - Validate configuration / environment variables
#
# Shutdown:
#   - Close database connections gracefully
#   - Flush log buffers
#   - Cancel background tasks
#   - Release file handles
#   - Send "going offline" notifications
# ===========================================================================


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Manage application startup and shutdown lifecycle.

    Everything before ``yield`` runs during startup.
    Everything after ``yield`` runs during shutdown.
    """
    # ── STARTUP ──
    logger.info("🚀 Application starting up...")

    # Simulate initializing a database connection pool.
    # In production: app.state.db = await asyncpg.create_pool(DSN)
    app.state.db_pool = {"status": "connected", "pool_size": 10}
    logger.info("📦 Database connection pool initialized (simulated).")

    # Simulate loading a configuration or feature flags.
    app.state.config = {
        "max_items_per_page": 100,
        "enable_notifications": True,
        "api_version": "2.0.0",
    }
    logger.info("⚙️  Configuration loaded.")

    # Simulate warming up a cache.
    app.state.cache = {}
    logger.info("🔥 Cache warmed up (simulated).")

    logger.info("✅ Application startup complete. Ready to serve requests.")

    # ── YIELD — Application is running and serving requests ──
    yield

    # ── SHUTDOWN ──
    logger.info("🛑 Application shutting down...")

    # Close database connections.
    app.state.db_pool = None
    logger.info("📦 Database connection pool closed (simulated).")

    # Flush any remaining cache entries.
    app.state.cache = None
    logger.info("🧹 Cache flushed.")

    logger.info("👋 Application shutdown complete. Goodbye!")


# ===========================================================================
# Application Instance
# ===========================================================================
# The FastAPI constructor accepts many parameters that control the app's
# behavior and documentation.  Here we set the most important ones.
# ===========================================================================

app = FastAPI(
    # ── Documentation Metadata ──
    title="FastAPI Mastery — Chapter 2",
    description=(
        "## Advanced API Design & Configuration\n\n"
        "This API demonstrates production-grade FastAPI patterns including "
        "custom middleware, structured error handling, background tasks, "
        "and OpenAPI schema customization.\n\n"
        "### Features\n"
        "- 🔧 Custom middleware (timing, request ID, logging)\n"
        "- 📋 Structured error responses with error codes\n"
        "- 📦 Background tasks for async operations\n"
        "- 🔒 API key authentication\n"
        "- 📖 Customized OpenAPI documentation\n"
    ),
    version="2.0.0",
    # ── OpenAPI Tag Metadata ──
    # Controls grouping and ordering in Swagger UI.
    openapi_tags=TAGS_METADATA,
    # ── Default Response Class ──
    # ORJSONResponse uses the orjson library, which is 2-10x faster than
    # Python's built-in json module.  This is a free performance win for
    # JSON-heavy APIs.
    default_response_class=ORJSONResponse,
    # ── Lifecycle ──
    lifespan=lifespan,
    # ── Disable default docs (we'll add custom ones) ──
    # Setting docs_url=None disables the default /docs endpoint so we
    # can replace it with our custom Swagger UI HTML.
    docs_url=None,
    # ReDoc is served at /redoc by default — we keep it.
    redoc_url="/redoc",
)


# ===========================================================================
# Router Registration
# ===========================================================================
# include_router() merges a router's routes into the main application.
# The router's prefix, tags, dependencies, and responses are preserved.
#
# You CAN override prefix and tags here if needed:
#   app.include_router(items.router, prefix="/v2/items")
# But it's better to define them on the router for single-source-of-truth.
# ===========================================================================

app.include_router(items.router)
app.include_router(users.router)


# ===========================================================================
# Middleware Registration
# ===========================================================================
# CRITICAL: Middleware execution order follows the ONION MODEL.
# The LAST middleware added is the OUTERMOST layer (runs first on request,
# last on response).
#
# We want the execution order to be:
#   Request  → Timing → RequestID → CORS → Logging → Route Handler
#   Response ← Timing ← RequestID ← CORS ← Logging ← Route Handler
#
# So we register them in REVERSE order (innermost first):
# ===========================================================================

# 1. Logging (innermost — closest to route handler).
#    Runs last before the handler, first after the handler.
#    By this point, RequestID has already been set, so logging can use it.
app.add_middleware(LoggingMiddleware)

# 2. CORS — Cross-Origin Resource Sharing.
#    Handles preflight OPTIONS requests and adds CORS headers.
#    In production, restrict origins to your frontend domain(s).
app.add_middleware(
    CORSMiddleware,
    # Allow all origins for development. In production, set this to
    # your frontend URL(s): ["https://app.example.com"]
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Expose custom headers so JavaScript in browsers can read them.
    expose_headers=["X-Process-Time", "X-Request-ID"],
)

# 3. RequestID (middle — generates ID for logging and response).
app.add_middleware(RequestIDMiddleware)

# 4. Timing (outermost — captures total time including all middleware).
app.add_middleware(TimingMiddleware)


# ===========================================================================
# Exception Handler Registration
# ===========================================================================
# Register our custom exception handlers so ALL errors return a consistent
# JSON envelope: {error_code, message, detail, request_id}.
# ===========================================================================

register_exception_handlers(app)


# ===========================================================================
# Custom OpenAPI Schema
# ===========================================================================
# Replace FastAPI's default openapi() method with our custom one that
# adds security schemes, vendor extensions, and richer metadata.
# ===========================================================================

app.openapi = lambda: create_custom_openapi(app)  # type: ignore[assignment]


# ===========================================================================
# Custom Swagger UI
# ===========================================================================
# Replace the default /docs endpoint with our customised version that
# includes branding CSS and tuned Swagger UI parameters.
# ===========================================================================

custom_swagger_ui_html(app)


# ===========================================================================
# Root-Level Endpoints
# ===========================================================================
# These are simple endpoints that don't belong to any router.
# They're useful for health checks and basic API info.
# ===========================================================================


@app.get(
    "/",
    tags=["Health"],
    summary="API root",
    description="Returns basic API information and links.",
    response_class=JSONResponse,
)
async def root() -> dict:
    """
    API root endpoint.  Returns basic info and links to documentation.

    This is often the first endpoint a developer hits when exploring
    your API, so make it helpful!
    """
    return {
        "name": "FastAPI Mastery — Chapter 2",
        "version": "2.0.0",
        "docs": "/docs",
        "redoc": "/redoc",
        "openapi": "/openapi.json",
        "health": "/health",
    }


@app.get(
    "/health",
    tags=["Health"],
    summary="Health check",
    description=(
        "Returns the health status of the API and its dependencies. "
        "Use this endpoint for load balancer health checks and monitoring."
    ),
    response_class=JSONResponse,
)
async def health_check(request: Request) -> dict:
    """
    Health check endpoint for load balancers and monitoring systems.

    Reports the status of critical dependencies (database, cache, etc.).
    In production, actually ping these services — don't just return "ok".

    We access ``request.app.state`` to check the resources initialized
    during startup (see the ``lifespan`` function above).
    """
    db_status = "connected" if request.app.state.db_pool else "disconnected"
    cache_status = "available" if request.app.state.cache is not None else "unavailable"

    return {
        "status": "healthy",
        "dependencies": {
            "database": db_status,
            "cache": cache_status,
        },
        "version": request.app.state.config.get("api_version", "unknown"),
    }


@app.get(
    "/html-example",
    tags=["Health"],
    summary="HTML response example",
    description="Demonstrates returning an HTML page instead of JSON.",
    response_class=HTMLResponse,
)
async def html_example() -> HTMLResponse:
    """
    Example of returning HTML instead of JSON.

    Use ``response_class=HTMLResponse`` to tell FastAPI (and the docs)
    that this endpoint returns HTML, not JSON.  The response Content-Type
    header is set to ``text/html`` automatically.

    Common use cases:
    - Server-rendered pages (with Jinja2 templates)
    - Email preview endpoints
    - Simple admin dashboards
    """
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>FastAPI Mastery</title>
        <style>
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
                max-width: 600px;
                margin: 80px auto;
                padding: 20px;
                background: #f5f5f5;
                color: #333;
            }
            h1 { color: #009688; }
            code { background: #e0e0e0; padding: 2px 6px; border-radius: 3px; }
            a { color: #009688; }
        </style>
    </head>
    <body>
        <h1>FastAPI Mastery &mdash; Chapter 2</h1>
        <p>This page is served as <code>HTMLResponse</code>.</p>
        <p>
            Check out the <a href="/docs">API Documentation</a>
            or the <a href="/redoc">ReDoc</a> page.
        </p>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)
