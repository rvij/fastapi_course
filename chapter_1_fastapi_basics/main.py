"""
main.py - FastAPI Application with CRUD Endpoints
===================================================

This is the entry point of the application. It defines the FastAPI app instance
and all route handlers (endpoints).

ARCHITECTURE OVERVIEW:
    Client Request
         │
         ▼
    FastAPI Router  ──→  Validates request using Pydantic models
         │
         ▼
    Dependencies    ──→  Resolves injected dependencies (DB, pagination, etc.)
         │
         ▼
    Route Handler   ──→  Business logic (thin layer, delegates to database)
         │
         ▼
    Database Layer  ──→  CRUD operations on the data store
         │
         ▼
    Pydantic Model  ──→  Serializes response using response_model
         │
         ▼
    JSON Response   ──→  Sent back to client with proper status code

RUN THIS FILE:
    uvicorn main:app --reload --port 8000

    - `main` = this file (main.py)
    - `app`  = the FastAPI instance defined below
    - `--reload` = auto-restart on code changes (dev only)
"""

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import JSONResponse

from database import InMemoryDatabase
from dependencies import (
    CommonQueryParams,
    CommonsDependency,
    DbDependency,
    get_db,
    rate_limiter,
)
from models import ItemCreate, ItemResponse, ItemUpdate, PaginatedResponse


# =============================================================================
# APPLICATION INSTANCE
# =============================================================================
# The `app` object is the core of your FastAPI application.
# All routes, middleware, and event handlers are registered on it.
# =============================================================================

app = FastAPI(
    # Metadata that appears in the auto-generated docs (/docs and /redoc).
    title="FastAPI Mastery - Chapter 1",
    description=(
        "A comprehensive introduction to FastAPI fundamentals: "
        "CRUD operations, Pydantic models, and dependency injection."
    ),
    version="1.0.0",

    # OpenAPI tags organize endpoints into groups in the docs UI.
    # Each tag gets a name and description shown in the sidebar.
    openapi_tags=[
        {
            "name": "items",
            "description": "CRUD operations for managing items.",
        },
        {
            "name": "health",
            "description": "Health check and system status endpoints.",
        },
    ],
)


# =============================================================================
# HEALTH CHECK ENDPOINT
# =============================================================================

@app.get(
    "/",
    tags=["health"],
    summary="Health check",
    description="Returns a simple message to verify the API is running.",
)
def health_check():
    """
    Root endpoint that confirms the API is operational.

    WHY have a health check?
    - Load balancers and container orchestrators (Kubernetes) probe this endpoint
      to determine if the service is healthy.
    - It's the simplest endpoint -- if this fails, something is very wrong.
    """
    return {"status": "healthy", "message": "FastAPI Mastery - Chapter 1"}


# =============================================================================
# CREATE - POST /items
# =============================================================================

@app.post(
    "/items",
    # `response_model` tells FastAPI to serialize the response using this model.
    # It also filters out any extra fields not in ItemResponse.
    response_model=ItemResponse,

    # 201 = "Created". The HTTP standard says POST that creates a resource
    # should return 201, not the default 200. This also appears in the docs.
    status_code=status.HTTP_201_CREATED,

    tags=["items"],
    summary="Create a new item",
    description="Create a new item with the provided data. The server assigns an ID and timestamp.",
)
def create_item(
    # REQUEST BODY:
    # FastAPI sees `item: ItemCreate` and knows this is a JSON body parameter
    # (not a query param or path param) because ItemCreate is a Pydantic model.
    # The JSON is automatically parsed and validated against ItemCreate.
    # If validation fails, FastAPI returns 422 with details about what went wrong.
    item: ItemCreate,

    # DEPENDENCY INJECTION:
    # `DbDependency` is `Annotated[InMemoryDatabase, Depends(get_db)]`
    # FastAPI calls `get_db()` and passes the result as `database`.
    database: DbDependency,
) -> ItemResponse:
    """
    Create a new item.

    The request body is validated against the ItemCreate schema:
    - `name` must be 1-100 characters and not blank
    - `price` must be greater than 0
    - `tags` are normalized to lowercase

    The server generates an `id` and `created_at` timestamp.
    """
    item_dict = database.create_item(item)

    # Pydantic model constructor accepts keyword arguments from a dict.
    # `**item_dict` unpacks {"id": 1, "name": "...", ...} into keyword args.
    return ItemResponse(**item_dict)


# =============================================================================
# READ ALL - GET /items
# =============================================================================

@app.get(
    "/items",
    response_model=PaginatedResponse,
    tags=["items"],
    summary="List all items",
    description="Retrieve a paginated list of items. Supports search filtering.",
)
def list_items(
    # CLASS-BASED DEPENDENCY:
    # `CommonsDependency` is `Annotated[CommonQueryParams, Depends()]`.
    # FastAPI creates a CommonQueryParams instance using query parameters from
    # the URL: /items?skip=0&limit=10&search=laptop
    commons: CommonsDependency,
    database: DbDependency,
) -> PaginatedResponse:
    """
    List items with pagination and optional search.

    Query parameters:
    - `skip`: Number of items to skip (default 0)
    - `limit`: Max items to return, 1-100 (default 10)
    - `search`: Filter items by name (case-insensitive)
    """
    items, total = database.get_all_items(
        skip=commons.skip,
        limit=commons.limit,
        search=commons.search,
    )

    return PaginatedResponse(
        # Convert each dict to an ItemResponse model.
        items=[ItemResponse(**item) for item in items],
        total=total,
        skip=commons.skip,
        limit=commons.limit,
    )


# =============================================================================
# READ ONE - GET /items/{item_id}
# =============================================================================

@app.get(
    "/items/{item_id}",
    response_model=ItemResponse,
    tags=["items"],
    summary="Get a single item",
    description="Retrieve a specific item by its ID.",
    # `responses` adds extra response documentation to the OpenAPI schema.
    # This tells API consumers that 404 is a possible response.
    responses={
        404: {
            "description": "Item not found",
            "content": {
                "application/json": {
                    "example": {"detail": "Item with id 99 not found"}
                }
            },
        }
    },
)
def get_item(
    # PATH PARAMETER:
    # `{item_id}` in the path becomes a function parameter.
    # FastAPI validates that it's a valid integer (returns 422 if not).
    item_id: int,
    database: DbDependency,
) -> ItemResponse:
    """
    Get a single item by ID.

    Raises HTTP 404 if the item doesn't exist.
    """
    item = database.get_item(item_id)

    if item is None:
        # HTTPException is FastAPI's way of returning error responses.
        # It immediately stops execution and returns the error to the client.
        # `status_code` sets the HTTP status, `detail` becomes the error message.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )

    return ItemResponse(**item)


# =============================================================================
# UPDATE - PUT /items/{item_id}
# =============================================================================

@app.put(
    "/items/{item_id}",
    response_model=ItemResponse,
    tags=["items"],
    summary="Update an item",
    description="Replace an existing item with new data. All fields are required.",
    responses={
        404: {
            "description": "Item not found",
            "content": {
                "application/json": {
                    "example": {"detail": "Item with id 99 not found"}
                }
            },
        }
    },
)
def update_item(
    item_id: int,
    # FastAPI distinguishes between path params (in the URL), query params
    # (simple types), and body params (Pydantic models) automatically.
    # `item_id` is a path param, `item` is a body param.
    item: ItemUpdate,
    database: DbDependency,
) -> ItemResponse:
    """
    Update an item (full replacement).

    All fields in the request body are required (PUT semantics).
    Raises HTTP 404 if the item doesn't exist.
    """
    updated = database.update_item(item_id, item)

    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )

    return ItemResponse(**updated)


# =============================================================================
# DELETE - DELETE /items/{item_id}
# =============================================================================

@app.delete(
    "/items/{item_id}",
    # HTTP 204 "No Content" is the standard response for successful DELETE.
    # The response body is empty -- the client already knows what was deleted.
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["items"],
    summary="Delete an item",
    description="Delete an item by its ID. Returns no content on success.",
    responses={
        404: {
            "description": "Item not found",
            "content": {
                "application/json": {
                    "example": {"detail": "Item with id 99 not found"}
                }
            },
        }
    },
)
def delete_item(
    item_id: int,
    database: DbDependency,
):
    """
    Delete an item.

    Returns HTTP 204 (No Content) on success.
    Raises HTTP 404 if the item doesn't exist.

    WHY no return type annotation?
    - HTTP 204 responses have no body, so there's nothing to annotate.
    - FastAPI knows to return an empty response because of status_code=204.
    """
    deleted = database.delete_item(item_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )

    # For 204 responses, FastAPI automatically returns an empty body.
    # No explicit return needed.


# =============================================================================
# RATE-LIMITED ENDPOINT EXAMPLE
# =============================================================================

@app.get(
    "/items/{item_id}/protected",
    response_model=ItemResponse,
    tags=["items"],
    summary="Get item (rate-limited)",
    description=(
        "Same as GET /items/{item_id} but with rate limiting applied. "
        "Demonstrates how to add cross-cutting concerns via dependencies."
    ),
    # `dependencies` applies dependencies WITHOUT injecting their return value.
    # The rate limiter either passes silently or raises 429. We don't need
    # its return value (None), so we use `dependencies` instead of a parameter.
    dependencies=[Depends(rate_limiter)],
)
def get_item_protected(
    item_id: int,
    database: DbDependency,
) -> ItemResponse:
    """
    Get an item with rate limiting.

    This endpoint demonstrates using `dependencies=[...]` at the route level
    instead of as a function parameter. Use this pattern when the dependency
    has a side effect (rate limiting, auth checking) but doesn't return
    a value you need in the handler.
    """
    item = database.get_item(item_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Item with id {item_id} not found",
        )
    return ItemResponse(**item)
