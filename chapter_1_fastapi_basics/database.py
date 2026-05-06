"""
database.py - In-Memory Data Store with Thread-Safe CRUD Operations
====================================================================

This module implements a simple in-memory database using a Python dictionary.
It demonstrates patterns you'll see in real database layers, without requiring
an actual database setup.

WHY an in-memory store?
- No setup required (no PostgreSQL, no Docker, no migrations)
- Focuses on the API layer patterns without database complexity
- Same interface as a real DB layer (create, read, update, delete)
- In Chapter 3, we'll swap this for SQLAlchemy + PostgreSQL, and the
  API layer won't need to change (that's the power of abstraction!)

WHY thread safety?
- Uvicorn can run with multiple workers (processes) or use threads.
- Even with async, if you use `run_in_executor` or background tasks, multiple
  threads may access the store simultaneously.
- A threading.Lock ensures only one thread modifies the store at a time.
- This prevents race conditions like two requests getting the same auto-increment ID.

NOTE: In production, a real database (PostgreSQL, etc.) handles concurrency for you.
This lock-based approach is educational and appropriate for in-memory stores only.
"""

import threading
from datetime import datetime, timezone
from typing import Optional

from models import ItemCreate, ItemUpdate


# =============================================================================
# TYPE ALIAS
# =============================================================================
# We store items as plain dicts internally. This type alias makes function
# signatures more readable. In a real app, this would be an ORM model.
# =============================================================================

ItemDict = dict


# =============================================================================
# IN-MEMORY DATABASE CLASS
# =============================================================================

class InMemoryDatabase:
    """
    A thread-safe in-memory store for items.

    This class encapsulates all data access logic. Endpoints in main.py never
    touch the raw dictionary -- they go through these methods. This separation
    is called the "Repository Pattern" and makes it easy to swap the storage
    backend later.

    Attributes:
        _items: The actual data store. Keys are item IDs, values are item dicts.
        _next_id: Auto-incrementing counter for generating unique IDs.
        _lock: Threading lock to prevent concurrent modification bugs.
    """

    def __init__(self) -> None:
        # Private attributes (prefixed with _) signal "don't access directly".
        # Use the CRUD methods instead.
        self._items: dict[int, ItemDict] = {}
        self._next_id: int = 1
        self._lock: threading.Lock = threading.Lock()

    def create_item(self, item: ItemCreate) -> ItemDict:
        """
        Create a new item and return it with its assigned ID and timestamp.

        Args:
            item: A validated ItemCreate Pydantic model.

        Returns:
            A dictionary representing the created item, including `id` and `created_at`.

        HOW IT WORKS:
        1. Acquire the lock so no other thread can modify _items simultaneously.
        2. Assign the next available ID and increment the counter.
        3. Convert the Pydantic model to a dict and add server-generated fields.
        4. Store it and return the complete item dict.

        WHY `item.model_dump()`?
        - Pydantic v2 uses `model_dump()` (v1 used `.dict()`).
        - This converts the validated model to a plain Python dictionary.
        - We add `id` and `created_at` which aren't part of ItemCreate.
        """
        with self._lock:
            item_id = self._next_id
            self._next_id += 1

            item_dict: ItemDict = {
                "id": item_id,
                **item.model_dump(),  # Spread the validated fields
                "created_at": datetime.now(timezone.utc),
            }

            self._items[item_id] = item_dict
            return item_dict

    def get_item(self, item_id: int) -> Optional[ItemDict]:
        """
        Retrieve a single item by its ID.

        Args:
            item_id: The unique identifier of the item.

        Returns:
            The item dict if found, None otherwise.

        WHY return None instead of raising an exception?
        - The database layer shouldn't know about HTTP concepts (404 errors).
        - The API layer (main.py) decides how to handle "not found" -- it raises
          HTTPException(404). This separation keeps the database layer reusable.
        """
        # No lock needed for reads in CPython due to the GIL (Global Interpreter
        # Lock), but we include it for correctness if you switch to a GIL-free
        # Python implementation in the future.
        with self._lock:
            return self._items.get(item_id)

    def get_all_items(
        self,
        skip: int = 0,
        limit: int = 10,
        search: Optional[str] = None,
    ) -> tuple[list[ItemDict], int]:
        """
        Retrieve a paginated list of items, optionally filtered by a search term.

        Args:
            skip: Number of items to skip (for pagination offset).
            limit: Maximum number of items to return.
            search: Optional search term to filter items by name (case-insensitive).

        Returns:
            A tuple of (list of item dicts for the current page, total count).

        WHY return a tuple of (items, total)?
        - The `items` list is the current page of results.
        - The `total` count tells the client how many items exist in total,
          which is essential for building pagination UI (page numbers, etc.).

        WHY search here instead of a separate endpoint?
        - Filtering is a common concern for list endpoints.
        - Doing it in the data layer keeps the endpoint handler thin.
        """
        with self._lock:
            # Start with all items, sorted by ID for consistent ordering.
            # dict.values() returns items in insertion order (Python 3.7+).
            all_items = list(self._items.values())

            # Apply search filter if provided.
            if search:
                search_lower = search.lower()
                all_items = [
                    item for item in all_items
                    if search_lower in item["name"].lower()
                    or (
                        item.get("description")
                        and search_lower in item["description"].lower()
                    )
                ]

            total = len(all_items)

            # Apply pagination AFTER filtering.
            # This is the standard SQL pattern: WHERE ... LIMIT ... OFFSET ...
            paginated = all_items[skip : skip + limit]

            return paginated, total

    def update_item(self, item_id: int, item: ItemUpdate) -> Optional[ItemDict]:
        """
        Update an existing item with new data.

        Args:
            item_id: The ID of the item to update.
            item: A validated ItemUpdate Pydantic model with the new data.

        Returns:
            The updated item dict if found, None if the item doesn't exist.

        WHY full replacement (PUT) instead of partial update (PATCH)?
        - PUT is simpler to implement and reason about.
        - The client sends the complete item, and we replace all mutable fields.
        - We preserve `id` and `created_at` because those are immutable.
        - PATCH is covered in a later chapter (it requires more complex logic
          to handle which fields were explicitly sent vs omitted).
        """
        with self._lock:
            if item_id not in self._items:
                return None

            existing = self._items[item_id]

            # Preserve server-generated fields, update everything else.
            updated_dict: ItemDict = {
                "id": existing["id"],
                "created_at": existing["created_at"],
                **item.model_dump(),
            }

            self._items[item_id] = updated_dict
            return updated_dict

    def delete_item(self, item_id: int) -> bool:
        """
        Delete an item by its ID.

        Args:
            item_id: The ID of the item to delete.

        Returns:
            True if the item was found and deleted, False if it didn't exist.

        WHY return a boolean instead of the deleted item?
        - HTTP 204 (No Content) is the standard response for successful DELETE.
        - The client already knows what they deleted (they sent the ID).
        - Returning the deleted item would be wasteful and non-standard.
        """
        with self._lock:
            if item_id in self._items:
                del self._items[item_id]
                return True
            return False

    def clear(self) -> None:
        """
        Remove all items and reset the ID counter.

        WHY have this method?
        - Essential for testing: each test starts with a clean database.
        - Also useful for development when you want to reset state.
        """
        with self._lock:
            self._items.clear()
            self._next_id = 1


# =============================================================================
# SINGLETON INSTANCE
# =============================================================================
# We create a single instance that the entire application shares.
# FastAPI's dependency injection system (see dependencies.py) will provide
# this instance to route handlers.
#
# WHY a module-level singleton?
# - Simple and effective for a single-process application.
# - The `get_db` dependency in dependencies.py wraps access to this instance.
# - In production with a real database, you'd use connection pooling instead.
# =============================================================================

db = InMemoryDatabase()
