"""
test_main.py - Automated Tests for the FastAPI Application
============================================================

This module tests every CRUD endpoint, validation rule, and error case.

TESTING STACK:
- pytest: Test runner and assertion library.
- httpx: Async HTTP client (used by FastAPI's TestClient under the hood).
- FastAPI TestClient: Wraps httpx to send requests to the app without a real server.

KEY CONCEPTS:

1. TestClient creates a test server in-process. No network calls, no port binding.
   This makes tests fast and isolated.

2. Each test function gets a fresh database via the `client` fixture. The fixture
   clears the database before each test, ensuring test isolation.

3. We test BOTH the "happy path" (valid data) and "error paths" (invalid data,
   missing items). Good tests cover what SHOULD work and what SHOULD fail.

HOW TO RUN:
    pytest tests/test_main.py -v           # Verbose output
    pytest tests/test_main.py -v --tb=short  # Shorter tracebacks
    pytest tests/ -v                       # Run all tests in tests/

WHY httpx instead of requests?
- httpx is async-compatible (important for async FastAPI endpoints).
- FastAPI's TestClient uses httpx internally.
- The API is the same: `client.get()`, `client.post()`, etc.
"""

import pytest
from fastapi.testclient import TestClient

from database import db
from main import app


# =============================================================================
# FIXTURES
# =============================================================================
# Fixtures are pytest's way of providing setup/teardown for tests.
# They're like dependency injection for tests!
# =============================================================================

@pytest.fixture
def client():
    """
    Provide a test client with a clean database for each test.

    WHY clear the database?
    - Tests must be independent. If test_create runs before test_list, the items
      created in test_create would affect test_list's results.
    - Clearing the DB in the fixture ensures each test starts fresh.

    WHY use `yield`?
    - Code before `yield` is SETUP (runs before the test).
    - Code after `yield` is TEARDOWN (runs after the test, even if it fails).
    - This is the pytest equivalent of setUp/tearDown.
    """
    db.clear()  # SETUP: fresh database for each test
    with TestClient(app) as test_client:
        yield test_client
    db.clear()  # TEARDOWN: clean up after test


@pytest.fixture
def sample_item() -> dict:
    """
    Provide a valid item payload for reuse across tests.

    WHY a fixture instead of a constant?
    - Fixtures are lazily evaluated and can be parameterized.
    - Each test that uses this fixture gets an independent copy.
    - If we need to change the test data, we change it in one place.
    """
    return {
        "name": "Wireless Mouse",
        "description": "Ergonomic wireless mouse with USB-C",
        "price": 29.99,
        "tags": ["electronics", "accessories"],
    }


@pytest.fixture
def created_item(client: TestClient, sample_item: dict) -> dict:
    """
    Create an item and return the response data.

    This is a COMPOSED FIXTURE -- it depends on `client` and `sample_item`.
    pytest resolves the dependency graph automatically (just like FastAPI's DI!).

    WHY a separate fixture?
    - Many tests need an existing item (get, update, delete).
    - This fixture avoids repeating the create step in each test.
    """
    response = client.post("/items", json=sample_item)
    assert response.status_code == 201, f"Setup failed: {response.text}"
    return response.json()


# =============================================================================
# TESTS: CREATE (POST /items)
# =============================================================================

class TestCreateItem:
    """Tests for the POST /items endpoint."""

    def test_create_item_success(self, client: TestClient, sample_item: dict):
        """
        Test that a valid item is created with correct status and fields.

        WHAT WE VERIFY:
        1. Status code is 201 (Created), not 200.
        2. Response includes the submitted fields.
        3. Server added `id` and `created_at` fields.
        4. Tags are normalized to lowercase.
        """
        response = client.post("/items", json=sample_item)

        assert response.status_code == 201

        data = response.json()
        assert data["name"] == sample_item["name"]
        assert data["description"] == sample_item["description"]
        assert data["price"] == sample_item["price"]
        assert data["tags"] == ["electronics", "accessories"]

        # Server-generated fields must be present
        assert "id" in data
        assert "created_at" in data
        assert isinstance(data["id"], int)

    def test_create_item_minimal(self, client: TestClient):
        """
        Test creating an item with only required fields.

        WHY test this?
        - Ensures optional fields (`description`, `tags`) truly are optional.
        - Verifies default values are applied correctly.
        """
        response = client.post("/items", json={"name": "Pen", "price": 1.50})

        assert response.status_code == 201

        data = response.json()
        assert data["name"] == "Pen"
        assert data["price"] == 1.50
        assert data["description"] is None  # Default for optional field
        assert data["tags"] == []  # Default empty list

    def test_create_item_auto_increment_id(self, client: TestClient, sample_item: dict):
        """
        Test that IDs auto-increment starting from 1.

        WHY test this?
        - Verifies the database's ID generation logic.
        - Catches bugs like duplicate IDs or non-sequential numbering.
        """
        response1 = client.post("/items", json=sample_item)
        response2 = client.post("/items", json={**sample_item, "name": "Keyboard"})

        assert response1.json()["id"] == 1
        assert response2.json()["id"] == 2

    def test_create_item_strips_whitespace_from_name(self, client: TestClient):
        """
        Test that leading/trailing whitespace is stripped from names.

        WHY: Our validator in models.py strips whitespace. This test confirms
        the validator is wired up correctly end-to-end.
        """
        response = client.post(
            "/items", json={"name": "  Laptop  ", "price": 999.99}
        )

        assert response.status_code == 201
        assert response.json()["name"] == "Laptop"  # Stripped!

    def test_create_item_lowercases_tags(self, client: TestClient):
        """Test that tags are normalized to lowercase."""
        response = client.post(
            "/items",
            json={"name": "Book", "price": 15.0, "tags": ["FICTION", "Best Seller"]},
        )

        assert response.status_code == 201
        assert response.json()["tags"] == ["fiction", "best seller"]


# =============================================================================
# TESTS: VALIDATION ERRORS
# =============================================================================

class TestValidation:
    """Tests that invalid input is properly rejected with 422 status."""

    def test_negative_price_rejected(self, client: TestClient):
        """
        Test that a negative price returns 422 Unprocessable Entity.

        WHY 422 and not 400?
        - FastAPI uses 422 for validation errors (following the OpenAPI spec).
        - The request is syntactically valid JSON, but semantically invalid.
        - The response body includes details about which field failed and why.
        """
        response = client.post(
            "/items", json={"name": "Bad Item", "price": -10.0}
        )

        assert response.status_code == 422

        # Verify the error message mentions the price field
        errors = response.json()["detail"]
        assert any(
            "price" in str(error.get("loc", []))
            for error in errors
        )

    def test_zero_price_rejected(self, client: TestClient):
        """Test that price=0 is rejected (must be > 0, not >= 0)."""
        response = client.post(
            "/items", json={"name": "Free Item", "price": 0}
        )
        assert response.status_code == 422

    def test_empty_name_rejected(self, client: TestClient):
        """Test that an empty name string is rejected."""
        response = client.post(
            "/items", json={"name": "", "price": 10.0}
        )
        assert response.status_code == 422

    def test_whitespace_only_name_rejected(self, client: TestClient):
        """
        Test that a name with only whitespace is rejected.

        WHY test this separately from empty string?
        - `min_length=1` catches `""`, but `"   "` has length 3, passing min_length.
        - Our custom validator catches this edge case.
        """
        response = client.post(
            "/items", json={"name": "   ", "price": 10.0}
        )
        assert response.status_code == 422

    def test_missing_required_field_rejected(self, client: TestClient):
        """Test that omitting a required field returns 422."""
        # Missing `price`
        response = client.post("/items", json={"name": "No Price"})
        assert response.status_code == 422

        # Missing `name`
        response = client.post("/items", json={"price": 10.0})
        assert response.status_code == 422

    def test_wrong_type_rejected(self, client: TestClient):
        """Test that sending the wrong type returns 422."""
        response = client.post(
            "/items", json={"name": "Item", "price": "not-a-number"}
        )
        assert response.status_code == 422


# =============================================================================
# TESTS: READ ALL (GET /items)
# =============================================================================

class TestListItems:
    """Tests for the GET /items endpoint."""

    def test_list_items_empty(self, client: TestClient):
        """Test that an empty database returns an empty list with total=0."""
        response = client.get("/items")

        assert response.status_code == 200

        data = response.json()
        assert data["items"] == []
        assert data["total"] == 0
        assert data["skip"] == 0
        assert data["limit"] == 10

    def test_list_items_with_data(self, client: TestClient, created_item: dict):
        """Test that created items appear in the list."""
        response = client.get("/items")

        assert response.status_code == 200

        data = response.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == created_item["id"]

    def test_list_items_pagination(self, client: TestClient, sample_item: dict):
        """
        Test pagination with skip and limit parameters.

        STRATEGY:
        1. Create 5 items.
        2. Request with skip=2, limit=2.
        3. Verify we get items 3 and 4 (0-indexed: items at positions 2 and 3).
        """
        # Create 5 items with different names
        for i in range(5):
            client.post("/items", json={**sample_item, "name": f"Item {i}"})

        # Request page 2 (skip first 2, take next 2)
        response = client.get("/items?skip=2&limit=2")

        assert response.status_code == 200

        data = response.json()
        assert data["total"] == 5  # Total is still 5 (all items)
        assert len(data["items"]) == 2  # But we only get 2 back
        assert data["skip"] == 2
        assert data["limit"] == 2

    def test_list_items_search(self, client: TestClient, sample_item: dict):
        """Test filtering items by search term."""
        # Create items with different names
        client.post("/items", json={**sample_item, "name": "Wireless Mouse"})
        client.post("/items", json={**sample_item, "name": "Wired Keyboard"})
        client.post("/items", json={**sample_item, "name": "USB Mouse"})

        # Search for "mouse" -- should find 2 items
        response = client.get("/items?search=mouse")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        assert all("mouse" in item["name"].lower() for item in data["items"])

    def test_list_items_limit_validation(self, client: TestClient):
        """Test that limit > 100 is rejected."""
        response = client.get("/items?limit=200")
        assert response.status_code == 422

    def test_list_items_negative_skip_rejected(self, client: TestClient):
        """Test that negative skip values are rejected."""
        response = client.get("/items?skip=-1")
        assert response.status_code == 422


# =============================================================================
# TESTS: READ ONE (GET /items/{id})
# =============================================================================

class TestGetItem:
    """Tests for the GET /items/{item_id} endpoint."""

    def test_get_item_success(self, client: TestClient, created_item: dict):
        """Test retrieving an existing item by ID."""
        item_id = created_item["id"]
        response = client.get(f"/items/{item_id}")

        assert response.status_code == 200

        data = response.json()
        assert data["id"] == item_id
        assert data["name"] == created_item["name"]
        assert data["price"] == created_item["price"]

    def test_get_item_not_found(self, client: TestClient):
        """
        Test that requesting a non-existent ID returns 404.

        WHY test this?
        - 404 handling is a critical part of any API.
        - Verifies that our HTTPException in the route handler works correctly.
        - The error message should include the requested ID for debugging.
        """
        response = client.get("/items/999")

        assert response.status_code == 404
        assert "999" in response.json()["detail"]

    def test_get_item_invalid_id_type(self, client: TestClient):
        """
        Test that a non-integer ID returns 422.

        WHY: FastAPI validates path parameters against their type annotations.
        `item_id: int` means "abc" is invalid, and FastAPI tells the client why.
        """
        response = client.get("/items/abc")
        assert response.status_code == 422


# =============================================================================
# TESTS: UPDATE (PUT /items/{id})
# =============================================================================

class TestUpdateItem:
    """Tests for the PUT /items/{item_id} endpoint."""

    def test_update_item_success(self, client: TestClient, created_item: dict):
        """Test updating an item with valid data."""
        item_id = created_item["id"]
        update_data = {
            "name": "Updated Mouse",
            "description": "An updated description",
            "price": 39.99,
            "tags": ["electronics", "updated"],
        }

        response = client.put(f"/items/{item_id}", json=update_data)

        assert response.status_code == 200

        data = response.json()
        assert data["id"] == item_id  # ID should NOT change
        assert data["name"] == "Updated Mouse"
        assert data["price"] == 39.99
        assert data["tags"] == ["electronics", "updated"]
        # created_at should be preserved from the original item
        assert data["created_at"] == created_item["created_at"]

    def test_update_item_not_found(self, client: TestClient):
        """Test that updating a non-existent item returns 404."""
        response = client.put(
            "/items/999",
            json={"name": "Ghost", "price": 10.0},
        )
        assert response.status_code == 404

    def test_update_item_validates_input(self, client: TestClient, created_item: dict):
        """Test that update also validates the input data."""
        item_id = created_item["id"]
        response = client.put(
            f"/items/{item_id}",
            json={"name": "", "price": -5.0},
        )
        assert response.status_code == 422


# =============================================================================
# TESTS: DELETE (DELETE /items/{id})
# =============================================================================

class TestDeleteItem:
    """Tests for the DELETE /items/{item_id} endpoint."""

    def test_delete_item_success(self, client: TestClient, created_item: dict):
        """
        Test that deleting an item returns 204 and the item is gone.

        STRATEGY:
        1. Delete the item → expect 204.
        2. Try to GET it → expect 404.
        3. List all items → expect empty.
        """
        item_id = created_item["id"]

        # Step 1: Delete
        response = client.delete(f"/items/{item_id}")
        assert response.status_code == 204

        # 204 responses should have no body
        assert response.content == b""

        # Step 2: Verify it's gone
        response = client.get(f"/items/{item_id}")
        assert response.status_code == 404

        # Step 3: Verify the list is empty
        response = client.get("/items")
        assert response.json()["total"] == 0

    def test_delete_item_not_found(self, client: TestClient):
        """Test that deleting a non-existent item returns 404."""
        response = client.delete("/items/999")
        assert response.status_code == 404

    def test_delete_item_idempotency(self, client: TestClient, created_item: dict):
        """
        Test that deleting the same item twice returns 404 on the second attempt.

        WHY test idempotency?
        - In REST, DELETE is supposed to be idempotent (same result regardless
          of how many times you call it). Returning 404 on second call is
          acceptable and common.
        - Some APIs return 204 even for already-deleted items (true idempotency).
        - Our implementation returns 404, which is also valid and more informative.
        """
        item_id = created_item["id"]

        # First delete succeeds
        response = client.delete(f"/items/{item_id}")
        assert response.status_code == 204

        # Second delete returns 404
        response = client.delete(f"/items/{item_id}")
        assert response.status_code == 404


# =============================================================================
# TESTS: HEALTH CHECK
# =============================================================================

class TestHealthCheck:
    """Tests for the health check endpoint."""

    def test_health_check(self, client: TestClient):
        """Test that the root endpoint returns a health status."""
        response = client.get("/")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"
