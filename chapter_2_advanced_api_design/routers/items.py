"""
routers/items.py — Items APIRouter (Full CRUD + Background Tasks)
=================================================================

This module demonstrates:
1. **APIRouter** — modular route grouping with prefix, tags, and responses.
2. **Full CRUD** — Create, Read, Update, Delete with proper status codes.
3. **response_model** — automatic response serialization and docs.
4. **responses parameter** — documenting error responses in OpenAPI.
5. **BackgroundTasks** — fire-and-forget work after response is sent.

APIRouter vs FastAPI
--------------------
``APIRouter`` is identical to ``FastAPI`` for defining routes, but it
doesn't create an application.  Think of it as a "mini-app" that gets
merged into the main ``FastAPI`` instance via ``app.include_router()``.

Background Tasks
----------------
FastAPI's ``BackgroundTasks`` runs functions AFTER the response is sent
to the client.  The client does NOT wait for the background task to
finish.  This is perfect for:
  - Sending emails/notifications
  - Writing audit logs
  - Updating caches
  - Triggering webhooks

For heavy work (> 1 second), use a proper task queue like Celery, ARQ,
or Dramatiq instead.
"""

import asyncio
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Path, Query, status
from pydantic import BaseModel, Field

from exception_handlers import NotFoundException, ValidationException

# ---------------------------------------------------------------------------
# Logger — used by background tasks.
# ---------------------------------------------------------------------------
logger = logging.getLogger("fastapi_mastery.routers.items")


# ===========================================================================
# Pydantic Models (Schemas)
# ===========================================================================
# We define separate models for input (Create/Update) and output (Response).
# This is a best practice because:
# - Input models don't have server-generated fields (id, created_at).
# - Output models may include computed fields or omit sensitive data.
# - It makes the OpenAPI docs crystal clear about what's expected.
# ===========================================================================


class ItemCreate(BaseModel):
    """Schema for creating a new item (request body)."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="The display name of the item.",
        examples=["Widget Pro"],
    )
    description: Optional[str] = Field(
        None,
        max_length=500,
        description="An optional longer description.",
        examples=["A premium widget with advanced features."],
    )
    price: float = Field(
        ...,
        gt=0,
        description="Price in USD. Must be greater than zero.",
        examples=[29.99],
    )
    is_available: bool = Field(
        True,
        description="Whether the item is currently available for purchase.",
    )


class ItemUpdate(BaseModel):
    """
    Schema for updating an existing item (request body).

    All fields are optional — clients send only the fields they want
    to change (partial update / PATCH semantics).
    """

    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = Field(None, max_length=500)
    price: Optional[float] = Field(None, gt=0)
    is_available: Optional[bool] = None


class ItemResponse(BaseModel):
    """
    Schema for item responses (what the API returns).

    Includes server-generated fields like ``id`` and ``created_at``
    that are NOT in the create/update schemas.
    """

    id: int = Field(..., description="Unique item identifier.")
    name: str
    description: Optional[str] = None
    price: float
    is_available: bool
    created_at: str = Field(
        ..., description="ISO 8601 timestamp of when the item was created."
    )


class ItemListResponse(BaseModel):
    """Paginated list of items."""

    items: list[ItemResponse]
    total: int = Field(..., description="Total number of items (for pagination).")


class MessageResponse(BaseModel):
    """Generic message response (e.g., for delete confirmations)."""

    message: str
    item_id: int


# ===========================================================================
# Fake Database (In-Memory)
# ===========================================================================
# In a real app, this would be SQLAlchemy, Tortoise ORM, or raw SQL.
# Using a dict here to keep the focus on FastAPI features.
# ===========================================================================

_items_db: dict[int, dict] = {
    1: {
        "id": 1,
        "name": "Starter Widget",
        "description": "A basic widget for beginners.",
        "price": 9.99,
        "is_available": True,
        "created_at": "2024-01-15T10:30:00Z",
    },
    2: {
        "id": 2,
        "name": "Pro Widget",
        "description": "Advanced widget with extra features.",
        "price": 49.99,
        "is_available": True,
        "created_at": "2024-02-20T14:45:00Z",
    },
    3: {
        "id": 3,
        "name": "Legacy Widget",
        "description": "Discontinued model.",
        "price": 4.99,
        "is_available": False,
        "created_at": "2023-06-01T09:00:00Z",
    },
}
_next_id: int = 4


# ===========================================================================
# Background Task Functions
# ===========================================================================


async def send_item_notification(item_name: str, item_id: int) -> None:
    """
    Simulate sending a notification (email, Slack, webhook) when a new
    item is created.

    In production, this would call an email service (SendGrid, SES) or
    post to a webhook URL.  We simulate the delay with asyncio.sleep.

    This function runs AFTER the HTTP response has been sent to the
    client.  If it fails, the client is NOT affected — but you should
    still log errors and monitor failures.
    """
    logger.info(
        "📤 Sending notification for new item '%s' (ID: %d)...",
        item_name,
        item_id,
    )
    # Simulate a 2-second network call (e.g., calling an email API).
    await asyncio.sleep(2)
    logger.info(
        "✅ Notification sent for item '%s' (ID: %d).",
        item_name,
        item_id,
    )


async def log_item_deletion(item_id: int, item_name: str) -> None:
    """
    Background task to log item deletions for audit purposes.
    """
    logger.info(
        "🗑️ Audit log: Item '%s' (ID: %d) was deleted at %s",
        item_name,
        item_id,
        datetime.utcnow().isoformat(),
    )


# ===========================================================================
# Router Definition
# ===========================================================================
# The ``responses`` parameter at the router level adds error response
# documentation to ALL endpoints in this router.  Individual endpoints
# can add more or override these.
# ===========================================================================

router = APIRouter(
    prefix="/items",
    tags=["Items"],
    # These responses are merged into every endpoint's OpenAPI docs.
    responses={
        404: {
            "description": "Item not found",
            "content": {
                "application/json": {
                    "example": {
                        "error_code": "ITEM_NOT_FOUND",
                        "message": "Item with ID 42 not found.",
                        "detail": None,
                        "request_id": "abc-123-def",
                    }
                }
            },
        },
        422: {
            "description": "Validation error",
            "content": {
                "application/json": {
                    "example": {
                        "error_code": "VALIDATION_ERROR",
                        "message": "Price must be a positive number.",
                        "detail": {"field": "price", "value": -5.0},
                        "request_id": "abc-123-def",
                    }
                }
            },
        },
    },
)


# ===========================================================================
# CRUD Endpoints
# ===========================================================================


@router.get(
    "/",
    response_model=ItemListResponse,
    status_code=status.HTTP_200_OK,
    summary="List all items",
    description=(
        "Retrieve a paginated list of items. Use ``skip`` and ``limit`` "
        "query parameters for pagination. Optionally filter by availability."
    ),
)
async def list_items(
    skip: int = Query(
        0,
        ge=0,
        description="Number of items to skip (offset).",
    ),
    limit: int = Query(
        10,
        ge=1,
        le=100,
        description="Maximum number of items to return (page size).",
    ),
    available_only: bool = Query(
        False,
        description="If true, only return items that are currently available.",
    ),
) -> ItemListResponse:
    """
    List all items with optional pagination and filtering.

    - **skip**: Offset for pagination (default: 0).
    - **limit**: Page size, max 100 (default: 10).
    - **available_only**: Filter to in-stock items only.
    """
    # Filter items.
    all_items = list(_items_db.values())
    if available_only:
        all_items = [item for item in all_items if item["is_available"]]

    total = len(all_items)

    # Apply pagination.
    paginated = all_items[skip : skip + limit]

    return ItemListResponse(items=paginated, total=total)


@router.get(
    "/{item_id}",
    response_model=ItemResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a single item",
    description="Retrieve a specific item by its unique integer ID.",
)
async def get_item(
    item_id: int = Path(
        ...,
        ge=1,
        description="The unique ID of the item to retrieve.",
        examples=[1],
    ),
) -> ItemResponse:
    """
    Get a single item by ID.

    Raises a 404 error if the item does not exist, using our custom
    ``NotFoundException`` which returns a structured error envelope.
    """
    if item_id not in _items_db:
        # This raises our custom exception, which is caught by the
        # exception handler registered in main.py and rendered as
        # a structured JSON error.
        raise NotFoundException(
            message=f"Item with ID {item_id} not found.",
            error_code="ITEM_NOT_FOUND",
        )
    return ItemResponse(**_items_db[item_id])


@router.post(
    "/",
    response_model=ItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new item",
    description=(
        "Create a new item and optionally trigger a background notification. "
        "The response is returned immediately; the notification is sent "
        "asynchronously after the response."
    ),
    # Per-endpoint response documentation (merged with router-level responses).
    responses={
        201: {
            "description": "Item created successfully",
            "content": {
                "application/json": {
                    "example": {
                        "id": 4,
                        "name": "New Widget",
                        "description": "A brand new widget.",
                        "price": 19.99,
                        "is_available": True,
                        "created_at": "2024-03-15T12:00:00Z",
                    }
                }
            },
        },
    },
)
async def create_item(
    item: ItemCreate,
    background_tasks: BackgroundTasks,
) -> ItemResponse:
    """
    Create a new item and send a background notification.

    **Background Task Behavior:**
    - The HTTP response (201) is sent to the client IMMEDIATELY.
    - The notification function runs AFTER the response is sent.
    - If the notification fails, the client is NOT affected.

    This is FastAPI's ``BackgroundTasks`` in action — perfect for
    lightweight fire-and-forget work like sending emails or writing
    to a message queue.
    """
    global _next_id

    # Business logic validation (beyond Pydantic schema validation).
    # Pydantic already ensures price > 0, but we add a domain rule here.
    if item.price > 10_000:
        raise ValidationException(
            message="Item price cannot exceed $10,000.",
            error_code="PRICE_TOO_HIGH",
            detail={"field": "price", "value": item.price, "max": 10_000},
        )

    # Create the item.
    new_item = {
        "id": _next_id,
        "name": item.name,
        "description": item.description,
        "price": item.price,
        "is_available": item.is_available,
        "created_at": datetime.utcnow().isoformat() + "Z",
    }
    _items_db[_next_id] = new_item

    # Schedule a background task.
    # This call DOES NOT execute the function — it schedules it to run
    # after the response is sent.  You can add multiple background tasks
    # and they will run sequentially in the order added.
    background_tasks.add_task(send_item_notification, item.name, _next_id)

    _next_id += 1

    return ItemResponse(**new_item)


@router.put(
    "/{item_id}",
    response_model=ItemResponse,
    status_code=status.HTTP_200_OK,
    summary="Update an item",
    description="Update an existing item. Only provided fields are changed (partial update).",
)
async def update_item(
    item: ItemUpdate,
    item_id: int = Path(..., ge=1, description="ID of the item to update."),
) -> ItemResponse:
    """
    Update an existing item (partial update).

    Only the fields included in the request body are updated.
    Fields set to ``null`` or omitted are left unchanged.
    """
    if item_id not in _items_db:
        raise NotFoundException(
            message=f"Item with ID {item_id} not found.",
            error_code="ITEM_NOT_FOUND",
        )

    stored_item = _items_db[item_id]

    # Use model_dump(exclude_unset=True) to get ONLY the fields the
    # client explicitly sent.  This is the key to partial updates:
    # fields not in the request body are not in this dict.
    update_data = item.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        stored_item[field] = value

    return ItemResponse(**stored_item)


@router.delete(
    "/{item_id}",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete an item",
    description="Permanently delete an item by ID. This action cannot be undone.",
)
async def delete_item(
    background_tasks: BackgroundTasks,
    item_id: int = Path(..., ge=1, description="ID of the item to delete."),
) -> MessageResponse:
    """
    Delete an item and log the deletion in the background.
    """
    if item_id not in _items_db:
        raise NotFoundException(
            message=f"Item with ID {item_id} not found.",
            error_code="ITEM_NOT_FOUND",
        )

    deleted_item = _items_db.pop(item_id)

    # Schedule audit logging as a background task.
    background_tasks.add_task(log_item_deletion, item_id, deleted_item["name"])

    return MessageResponse(
        message=f"Item '{deleted_item['name']}' deleted successfully.",
        item_id=item_id,
    )
