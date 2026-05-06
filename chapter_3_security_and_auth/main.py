"""
main.py - FastAPI Application with Security
=============================================

This is the entry point for the Chapter 3 application. It assembles
the auth and admin routers, configures middleware, and defines the
application-wide settings for security.

Application Architecture:
--------------------------
    main.py                     ← You are here (app assembly)
    ├── config.py               ← Security settings (SECRET_KEY, etc.)
    ├── models.py               ← Pydantic models (User, Token, Role)
    ├── security.py             ← Crypto primitives (hash, JWT)
    ├── auth.py                 ← Auth dependencies (get_current_user)
    └── routers/
        ├── auth.py             ← Auth endpoints (/auth/login, etc.)
        └── admin.py            ← Admin endpoints (/admin/users, etc.)

Complete Auth Flow:
--------------------
    1. Register:    POST /auth/register   { username, email, password }
                    → 201 { id, username, email, roles }

    2. Login:       POST /auth/login      username=alice&password=secret
                    → 200 { access_token, refresh_token, token_type }

    3. Use Token:   GET /auth/me
                    Authorization: Bearer <access_token>
                    → 200 { id, username, email, roles }

    4. Admin Access: GET /admin/users
                    Authorization: Bearer <admin_access_token>
                    → 200 [{ id, username, email, roles }, ...]

    5. Refresh:     POST /auth/refresh    { refresh_token }
                    → 200 { access_token, refresh_token, token_type }

Running the Application:
-------------------------
    # Development (auto-reload on file changes)
    uvicorn main:app --reload

    # Production (multiple workers, bound to all interfaces)
    uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4

    # With environment variables
    SECRET_KEY="your-256-bit-secret" \\
    ACCESS_TOKEN_EXPIRE_MINUTES=15 \\
    uvicorn main:app --host 0.0.0.0 --port 8000

Interactive Documentation:
---------------------------
    Swagger UI:  http://localhost:8000/docs
    ReDoc:       http://localhost:8000/redoc

    To test authenticated endpoints in Swagger UI:
    1. Call POST /auth/login with valid credentials
    2. Copy the access_token from the response
    3. Click the "Authorize" 🔒 button at the top
    4. Enter: Bearer <your_access_token>
    5. Click "Authorize" → all subsequent requests include the token

Demo Accounts:
---------------
    | Username | Password         | Roles          |
    |----------|------------------|----------------|
    | alice    | alicepassword    | admin, user    |
    | bob      | bobpassword      | manager, user  |
    | charlie  | charliepassword  | user           |
    | diana    | dianapassword    | user (disabled)|
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from routers import auth as auth_router
from routers import admin as admin_router

# =============================================================================
# APPLICATION INSTANCE
# =============================================================================
# The FastAPI() constructor accepts metadata that populates the OpenAPI spec
# and the interactive documentation pages.
# =============================================================================

app = FastAPI(
    title="FastAPI Security & Authentication",
    description=(
        "Chapter 3: A complete authentication and authorization system "
        "demonstrating OAuth2 password flow, JWT tokens, password hashing "
        "with bcrypt, and Role-Based Access Control (RBAC)."
    ),
    version="3.0.0",
    # -----------------------------------------------------------------------
    # OpenAPI Security Scheme
    # -----------------------------------------------------------------------
    # This tells the OpenAPI spec that our API uses Bearer token auth.
    # Swagger UI reads this and provides the "Authorize" button.
    # The actual security logic is in auth.py's dependencies.
    # -----------------------------------------------------------------------
    docs_url="/docs",
    redoc_url="/redoc",
)

# =============================================================================
# CORS MIDDLEWARE
# =============================================================================
# Cross-Origin Resource Sharing (CORS) controls which frontend domains can
# call your API. Without CORS headers, browsers block cross-origin requests
# as a security measure (Same-Origin Policy).
#
# Configuration explained:
# -------------------------
# allow_origins:     Which domains can make requests. NEVER use ["*"] with
#                    allow_credentials=True in production -- browsers will
#                    reject this combination.
#
# allow_credentials: Whether to allow cookies/Authorization headers.
#                    Required for Bearer token auth.
#
# allow_methods:     Which HTTP methods are allowed. "*" means all methods.
#                    Be specific in production: ["GET", "POST", "PUT", "DELETE"]
#
# allow_headers:     Which request headers are allowed. We need "Authorization"
#                    for Bearer tokens and "Content-Type" for JSON bodies.
#
# Security Warning:
# ------------------
# CORS is enforced by BROWSERS only. Server-to-server calls bypass CORS
# entirely. CORS protects your users from malicious websites making requests
# to your API with the user's credentials (CSRF-like attacks).
# =============================================================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
    # -----------------------------------------------------------------------
    # max_age: How long (seconds) browsers cache CORS preflight responses.
    # During this time, the browser skips the OPTIONS preflight request,
    # reducing latency for cross-origin API calls.
    # -----------------------------------------------------------------------
    max_age=600,  # Cache preflight for 10 minutes
)

# =============================================================================
# ROUTER REGISTRATION
# =============================================================================
# Each router handles a group of related endpoints. FastAPI merges their
# routes, dependencies, and OpenAPI metadata into the main application.
#
# Router hierarchy:
#   app
#   ├── auth_router  → /auth/login, /auth/register, /auth/refresh, /auth/me
#   └── admin_router → /admin/users, /admin/dashboard, /admin/users/{id}/roles
# =============================================================================

app.include_router(auth_router.router)
app.include_router(admin_router.router)


# =============================================================================
# ROOT ENDPOINT (Public)
# =============================================================================
# A public endpoint that provides API information and available endpoints.
# No authentication required -- useful for health checks and API discovery.
# =============================================================================


@app.get(
    "/",
    tags=["Root"],
    summary="API information and endpoint overview",
)
async def root() -> dict:
    """
    Public endpoint providing API information.

    Returns metadata about the API and a list of available endpoints.
    This endpoint does not require authentication and can be used
    for health checks and service discovery.
    """
    return {
        "title": "FastAPI Security & Authentication",
        "chapter": 3,
        "description": (
            "OAuth2 password flow, JWT tokens, password hashing, and RBAC"
        ),
        "docs": "/docs",
        "endpoints": {
            "public": {
                "GET /": "This endpoint (API info)",
            },
            "authentication": {
                "POST /auth/register": "Create a new user account",
                "POST /auth/login": "Login (returns JWT tokens)",
                "POST /auth/refresh": "Refresh access token",
                "GET /auth/me": "Get current user profile (requires auth)",
            },
            "administration": {
                "GET /admin/users": "List all users (ADMIN only)",
                "PUT /admin/users/{id}/roles": "Update user roles (ADMIN only)",
                "GET /admin/dashboard": "Dashboard (ADMIN or MANAGER)",
                "DELETE /admin/users/{id}": "Delete user (ADMIN only)",
            },
        },
        "demo_accounts": {
            "admin": {"username": "alice", "password": "alicepassword"},
            "manager": {"username": "bob", "password": "bobpassword"},
            "user": {"username": "charlie", "password": "charliepassword"},
            "disabled": {"username": "diana", "password": "dianapassword"},
        },
    }
