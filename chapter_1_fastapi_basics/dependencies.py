"""
dependencies.py - Dependency Injection in FastAPI
==================================================

Dependency Injection (DI) is a design pattern where a function receives its
dependencies as arguments rather than creating them internally.

WHY use DI in FastAPI?
1. TESTABILITY - Swap real dependencies for mocks in tests.
2. REUSABILITY - Same dependency logic across multiple endpoints.
3. SEPARATION OF CONCERNS - Endpoints focus on business logic, not setup.
4. COMPOSABILITY - Dependencies can depend on other dependencies.

HOW FastAPI DI works:
- You define a function (or class) that produces a value.
- You declare it as a parameter with `Depends(your_function)`.
- FastAPI calls your function, resolves its parameters (which may also be
  dependencies), and passes the result to your endpoint.
- If your dependency uses `yield`, code after yield runs AFTER the response
  is sent (cleanup phase).

TWO PATTERNS:
1. `param: Type = Depends(function)` - Explicit function dependency
2. `param: ClassName = Depends()` - Class-based dependency (auto-detected)
"""

import time
from collections import defaultdict
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, status

from database import InMemoryDatabase, db


# =============================================================================
# PATTERN 1: FUNCTION-BASED DEPENDENCY (with `yield`)
# =============================================================================

def get_db() -> InMemoryDatabase:
    """
    Provide the database instance to route handlers.

    USAGE IN AN ENDPOINT:
        @app.get("/items")
        def list_items(database: InMemoryDatabase = Depends(get_db)):
            ...

    WHY a dependency instead of importing `db` directly?
    - In tests, you can override this dependency to provide a test database.
    - This decouples the endpoint from the specific database instance.
    - When we switch to SQLAlchemy in Chapter 3, we only change this function.

    WHY NOT use `yield` here?
    - `yield` is used when you need cleanup (e.g., closing a DB connection).
    - Our in-memory DB doesn't need cleanup, so a simple return suffices.
    - See `get_db_session` below for an example with `yield`.
    """
    return db


def get_db_session():
    """
    Example of a YIELD-based dependency (for demonstration).

    This pattern is essential when working with real databases:
    - Code BEFORE yield runs before the endpoint (setup).
    - The yielded value is injected into the endpoint.
    - Code AFTER yield runs after the response is sent (cleanup).

    Real-world example (SQLAlchemy):
        def get_db_session():
            session = SessionLocal()
            try:
                yield session
            finally:
                session.close()  # Always close, even if endpoint raised an error

    For our in-memory DB, the yield pattern isn't necessary, but we show it
    here so you understand the mechanism before Chapter 3.
    """
    # SETUP: This runs before the endpoint handler
    database = db

    try:
        yield database  # <-- This value is injected into the endpoint
    finally:
        # CLEANUP: This runs after the response is sent.
        # For a real DB: session.close(), connection.release(), etc.
        pass


# =============================================================================
# PATTERN 2: CLASS-BASED DEPENDENCY
# =============================================================================

class CommonQueryParams:
    """
    A class-based dependency for common query parameters.

    WHY a class instead of a function?
    - Classes with `__init__` parameters work as dependencies automatically.
    - FastAPI reads the `__init__` signature to discover query parameters.
    - The resulting object groups related parameters with attribute access.
    - Better for complex dependencies with multiple parameters.

    USAGE IN AN ENDPOINT:
        @app.get("/items")
        def list_items(commons: CommonQueryParams = Depends()):
            items = db.search(commons.search, skip=commons.skip, limit=commons.limit)

    NOTE: `Depends()` with no argument (empty parens) tells FastAPI to use the
    type annotation (CommonQueryParams) as the dependency. This is syntactic
    sugar for `Depends(CommonQueryParams)`.
    """

    def __init__(
        self,
        skip: int = Query(
            default=0,
            ge=0,  # "greater than or equal to 0" -- no negative offsets
            description="Number of items to skip for pagination.",
        ),
        limit: int = Query(
            default=10,
            ge=1,   # At least 1 item
            le=100,  # Cap at 100 to prevent abuse (fetching entire DB)
            description="Maximum number of items to return (1-100).",
        ),
        search: str | None = Query(
            default=None,
            min_length=1,
            description="Optional search term to filter items by name.",
        ),
    ):
        self.skip = skip
        self.limit = limit
        self.search = search


# =============================================================================
# ANNOTATED DEPENDENCIES (Modern FastAPI pattern)
# =============================================================================
# `Annotated` (from typing) lets you attach metadata to type hints.
# FastAPI uses this to avoid repeating `= Depends(...)` everywhere.
#
# Instead of:
#     def endpoint(db: InMemoryDatabase = Depends(get_db)):
#
# You define once:
#     DbDependency = Annotated[InMemoryDatabase, Depends(get_db)]
#
# And then use:
#     def endpoint(db: DbDependency):
#
# WHY use Annotated?
# - Reduces boilerplate when the same dependency appears in many endpoints.
# - Keeps endpoint signatures clean and readable.
# - This is the RECOMMENDED pattern in modern FastAPI (0.95+).
# =============================================================================

DbDependency = Annotated[InMemoryDatabase, Depends(get_db)]
CommonsDependency = Annotated[CommonQueryParams, Depends()]


# =============================================================================
# RATE LIMITER DEPENDENCY (Demonstrative)
# =============================================================================

class SimpleRateLimiter:
    """
    A simple in-memory rate limiter for demonstration purposes.

    This tracks request counts per client IP address and rejects requests
    that exceed the configured rate.

    WHY is this "demonstrative"?
    - In production, rate limiting should use Redis or a similar shared store
      so it works across multiple server instances.
    - This in-memory version only works for a single server process.
    - Real rate limiters use algorithms like Token Bucket or Sliding Window.

    HOW IT WORKS:
    - Each IP gets a list of timestamps for recent requests.
    - When a new request arrives, we remove timestamps older than the window.
    - If the remaining count exceeds the max, we reject the request (429).

    This demonstrates how dependencies can have SIDE EFFECTS (tracking state)
    and can RAISE EXCEPTIONS to short-circuit the request pipeline.
    """

    def __init__(self, max_requests: int = 100, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        # defaultdict(list) auto-creates an empty list for new keys.
        self._requests: dict[str, list[float]] = defaultdict(list)

    async def __call__(self, request: Request) -> None:
        """
        FastAPI calls this method for each request because the class is callable.

        WHY `async`?
        - Dependencies can be sync or async. FastAPI handles both.
        - We use async here because this is an I/O-related concern.

        WHY does this return None?
        - This dependency is used for its side effect (rate checking), not its
          return value. The endpoint doesn't need anything from it.
        - It either passes silently or raises an HTTPException.
        """
        # `request.client.host` gives the client's IP address.
        # In production behind a proxy, you'd check X-Forwarded-For headers.
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()

        # Clean up old timestamps outside the current window.
        self._requests[client_ip] = [
            timestamp
            for timestamp in self._requests[client_ip]
            if now - timestamp < self.window_seconds
        ]

        # Check if the client has exceeded the rate limit.
        if len(self._requests[client_ip]) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded. Maximum {self.max_requests} requests "
                    f"per {self.window_seconds} seconds."
                ),
            )

        # Record this request's timestamp.
        self._requests[client_ip].append(now)


# Create a rate limiter instance.
# 100 requests per 60 seconds is generous for development.
rate_limiter = SimpleRateLimiter(max_requests=100, window_seconds=60)
