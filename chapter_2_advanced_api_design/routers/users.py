"""
routers/users.py — Users APIRouter (Router-Level Dependencies)
==============================================================

This module demonstrates:
1. **Router-level dependencies** — applying a dependency to ALL routes
   in a router, rather than repeating it on each endpoint.
2. **Dependency injection for authentication** — a common pattern where
   a dependency function validates an API key or token before any route
   handler runs.
3. **Separation of concerns** — the router knows nothing about the main
   app, middleware, or other routers.

Router-Level vs Endpoint-Level Dependencies
--------------------------------------------
- **Endpoint-level**: ``@router.get("/", dependencies=[Depends(verify)])``
  → applies only to that one route.
- **Router-level**: ``APIRouter(dependencies=[Depends(verify)])``
  → applies to EVERY route registered on the router.
- **App-level**: ``app = FastAPI(dependencies=[Depends(verify)])``
  → applies to EVERY route in the entire application.

Choose the narrowest scope that makes sense.  User routes need auth?
Put it on the router.  All routes need logging?  Put it on the app.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status
from pydantic import BaseModel, EmailStr, Field

# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------
logger = logging.getLogger("fastapi_mastery.routers.users")


# ===========================================================================
# Dependency: API Key Verification
# ===========================================================================


async def verify_api_key(
    x_api_key: Optional[str] = Header(
        None,
        description=(
            "API key for authentication. "
            "For this demo, use the value ``demo-api-key-12345``."
        ),
    ),
) -> str:
    """
    Dependency that validates the ``X-API-Key`` header.

    How Dependencies Work as Guards
    --------------------------------
    When a dependency raises an exception, the route handler NEVER runs.
    This is the primary pattern for authentication/authorization in
    FastAPI — the dependency acts as a gatekeeper.

    In production, you would:
    1. Look up the API key in a database or cache (Redis).
    2. Check if the key is active, not expired, and has the right scopes.
    3. Return a user/tenant object that the route handler can use.

    For this demo, we accept a hardcoded key to keep things simple.
    """
    # In a real app: NEVER hardcode keys.  Use environment variables,
    # a secrets manager (AWS Secrets Manager, HashiCorp Vault), or a
    # database lookup.
    VALID_API_KEYS = {"demo-api-key-12345", "test-api-key-67890"}

    if x_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header.",
        )

    if x_api_key not in VALID_API_KEYS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key.",
        )

    logger.info("API key verified: %s...%s", x_api_key[:4], x_api_key[-4:])
    return x_api_key


# ===========================================================================
# Pydantic Models
# ===========================================================================


class UserCreate(BaseModel):
    """Schema for creating a new user."""

    username: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Alphanumeric username (letters, digits, hyphens, underscores).",
        examples=["john_doe"],
    )
    email: EmailStr = Field(
        ...,
        description="A valid email address.",
        examples=["john@example.com"],
    )
    full_name: Optional[str] = Field(
        None,
        max_length=100,
        description="User's full name.",
        examples=["John Doe"],
    )


class UserResponse(BaseModel):
    """Schema for user responses."""

    id: int
    username: str
    email: str
    full_name: Optional[str] = None
    is_active: bool = True


class UserListResponse(BaseModel):
    """Paginated list of users."""

    users: list[UserResponse]
    total: int


# ===========================================================================
# Fake Database
# ===========================================================================

_users_db: dict[int, dict] = {
    1: {
        "id": 1,
        "username": "alice",
        "email": "alice@example.com",
        "full_name": "Alice Johnson",
        "is_active": True,
    },
    2: {
        "id": 2,
        "username": "bob",
        "email": "bob@example.com",
        "full_name": "Bob Smith",
        "is_active": True,
    },
    3: {
        "id": 3,
        "username": "charlie",
        "email": "charlie@example.com",
        "full_name": None,
        "is_active": False,
    },
}
_next_user_id: int = 4


# ===========================================================================
# Router Definition — with Router-Level Dependency
# ===========================================================================
# Every endpoint in this router will require a valid X-API-Key header.
# The dependency runs BEFORE the route handler.  If it raises an
# exception, the handler is skipped entirely.
#
# Note: The dependency's return value is NOT injected into route handlers
# when declared at the router level (only side effects / validation).
# If a handler needs the return value, it must declare the dependency
# explicitly: async def my_route(key: str = Depends(verify_api_key))
# ===========================================================================

router = APIRouter(
    prefix="/users",
    tags=["Users"],
    dependencies=[Depends(verify_api_key)],
    responses={
        401: {
            "description": "Missing API key",
            "content": {
                "application/json": {
                    "example": {"detail": "Missing X-API-Key header."}
                }
            },
        },
        403: {
            "description": "Invalid API key",
            "content": {
                "application/json": {
                    "example": {"detail": "Invalid API key."}
                }
            },
        },
    },
)


# ===========================================================================
# Endpoints
# ===========================================================================


@router.get(
    "/",
    response_model=UserListResponse,
    summary="List all users",
    description="Retrieve all users. Requires a valid API key.",
)
async def list_users(
    skip: int = Query(0, ge=0, description="Pagination offset."),
    limit: int = Query(10, ge=1, le=100, description="Page size."),
    active_only: bool = Query(False, description="Filter to active users only."),
) -> UserListResponse:
    """List users with optional pagination and active-only filter."""
    all_users = list(_users_db.values())
    if active_only:
        all_users = [u for u in all_users if u["is_active"]]

    total = len(all_users)
    paginated = all_users[skip : skip + limit]

    return UserListResponse(users=paginated, total=total)


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    summary="Get a user by ID",
    description="Retrieve a single user by their unique ID.",
)
async def get_user(
    user_id: int = Path(..., ge=1, description="The unique user ID."),
) -> UserResponse:
    """Get a single user by ID."""
    if user_id not in _users_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found.",
        )
    return UserResponse(**_users_db[user_id])


@router.post(
    "/",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new user",
    description="Create a new user account. Requires a valid API key.",
)
async def create_user(user: UserCreate) -> UserResponse:
    """
    Create a new user.

    Validates that the username and email are not already taken.
    """
    global _next_user_id

    # Check for duplicate username.
    for existing in _users_db.values():
        if existing["username"] == user.username:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Username '{user.username}' is already taken.",
            )
        if existing["email"] == user.email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Email '{user.email}' is already registered.",
            )

    new_user = {
        "id": _next_user_id,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "is_active": True,
    }
    _users_db[_next_user_id] = new_user
    _next_user_id += 1

    return UserResponse(**new_user)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_200_OK,
    summary="Deactivate a user",
    description=(
        "Soft-delete a user by setting ``is_active`` to false. "
        "The user record is preserved for audit purposes."
    ),
)
async def deactivate_user(
    user_id: int = Path(..., ge=1, description="The unique user ID."),
) -> dict:
    """
    Soft-delete (deactivate) a user.

    We use soft deletes instead of hard deletes to preserve data for
    compliance and auditing.  The user can be reactivated later.
    """
    if user_id not in _users_db:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {user_id} not found.",
        )

    _users_db[user_id]["is_active"] = False
    return {
        "message": f"User '{_users_db[user_id]['username']}' deactivated.",
        "user_id": user_id,
    }
