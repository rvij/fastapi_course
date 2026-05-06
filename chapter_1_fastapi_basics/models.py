"""
models.py - Pydantic Models for Data Validation and Serialization
=================================================================

This module demonstrates how Pydantic models work in a FastAPI application.

KEY CONCEPT: Pydantic models serve THREE purposes in FastAPI:
1. REQUEST VALIDATION  - Incoming JSON is parsed and validated against the model
2. RESPONSE SERIALIZATION - Outgoing data is serialized to JSON using the model
3. DOCUMENTATION - The model's fields, types, and descriptions generate OpenAPI docs

WHY separate models for Create vs Response?
- Input models (ItemCreate) don't have `id` or `created_at` -- the server generates those.
- Output models (ItemResponse) include everything the client needs to see.
- This is called the "schema pattern" and prevents clients from setting their own IDs.
"""

from datetime import datetime, timezone
from pydantic import BaseModel, Field, field_validator, EmailStr, ConfigDict


# =============================================================================
# BASE MODEL - Shared fields between Create and Response
# =============================================================================

class ItemBase(BaseModel):
    """
    Base model containing fields shared by both input and output schemas.

    WHY use a base model?
    - DRY (Don't Repeat Yourself): shared fields are defined once.
    - If you need to add a field to both create and response, you add it here.
    - Inheritance ensures consistency between your input and output schemas.

    FIELD TYPES EXPLAINED:
    - `str`           : Required string field. FastAPI returns 422 if missing.
    - `str | None`    : Optional string (Python 3.10+ union syntax). Can be null.
    - `float`         : Required numeric field. Accepts int too (auto-coerced).
    - `list[str]`     : A list of strings. Empty list `[]` is valid by default.
    """

    name: str = Field(
        # `min_length` ensures the name is not an empty string.
        # Without this, `""` would pass validation, which is rarely what you want.
        min_length=1,
        max_length=100,
        description="The name of the item. Must be between 1 and 100 characters.",
        examples=["Wireless Mouse"],
    )

    description: str | None = Field(
        # `None` as default makes this field optional.
        # In JSON, the client can omit it entirely or send `null`.
        default=None,
        max_length=1000,
        description="An optional longer description of the item.",
        examples=["A high-precision wireless mouse with ergonomic design"],
    )

    price: float = Field(
        # `gt=0` means "greater than 0". Pydantic also supports:
        # `ge` (>=), `lt` (<), `le` (<=), `multiple_of`, etc.
        gt=0,
        description="The price of the item in USD. Must be greater than zero.",
        examples=[29.99],
    )

    tags: list[str] = Field(
        # `default_factory=list` creates a NEW empty list for each instance.
        # NEVER use `default=[]` -- that shares a single list across all instances
        # (the classic Python mutable default argument trap).
        default_factory=list,
        description="A list of tags for categorizing the item.",
        examples=[["electronics", "accessories"]],
    )

    # -------------------------------------------------------------------------
    # CUSTOM VALIDATORS
    # -------------------------------------------------------------------------
    # Pydantic v2 uses `@field_validator` (not v1's `@validator`).
    # Validators run AFTER type coercion but BEFORE the model is created.
    # -------------------------------------------------------------------------

    @field_validator("name")
    @classmethod
    def name_must_not_be_blank(cls, value: str) -> str:
        """
        Strip whitespace and ensure the name isn't just spaces.

        WHY: `min_length=1` catches `""`, but not `"   "` (three spaces).
        This validator handles that edge case. Always strip user input!

        The @classmethod decorator is REQUIRED by Pydantic v2 for validators.
        """
        stripped = value.strip()
        if not stripped:
            raise ValueError("Name must not be blank or only whitespace")
        return stripped

    @field_validator("tags")
    @classmethod
    def tags_must_be_lowercase(cls, value: list[str]) -> list[str]:
        """
        Normalize tags to lowercase for consistent querying.

        WHY: Without normalization, "Electronics" and "electronics" would be
        treated as different tags. Normalizing at the model level means every
        part of the application sees consistent data.
        """
        return [tag.strip().lower() for tag in value]

    @field_validator("price")
    @classmethod
    def price_must_have_at_most_two_decimals(cls, value: float) -> float:
        """
        Round price to 2 decimal places.

        WHY: Floating point arithmetic can produce values like 19.9999999999.
        Rounding at validation time prevents these from leaking into responses.
        """
        return round(value, 2)


# =============================================================================
# CREATE MODEL - Used for POST/PUT request bodies
# =============================================================================

class ItemCreate(ItemBase):
    """
    Schema for creating a new item (POST /items).

    WHY inherit from ItemBase instead of defining fields again?
    - All validation rules from ItemBase are inherited automatically.
    - If we later add a field to ItemBase, both Create and Response get it.

    This model intentionally DOES NOT have `id` or `created_at`.
    Those are server-generated and should never come from the client.
    """

    # model_config replaces Pydantic v1's `class Config:`.
    # `json_schema_extra` adds example values to the OpenAPI docs,
    # making the Swagger UI "Try it out" feature more useful.
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "name": "Wireless Mouse",
                    "description": "Ergonomic wireless mouse with USB-C receiver",
                    "price": 29.99,
                    "tags": ["electronics", "accessories"],
                }
            ]
        }
    )


# =============================================================================
# UPDATE MODEL - Used for PUT request bodies
# =============================================================================

class ItemUpdate(BaseModel):
    """
    Schema for updating an existing item (PUT /items/{id}).

    WHY a separate update model?
    - In many APIs, updates allow partial data (PATCH semantics).
    - Here we use PUT (full replacement), so all fields of ItemBase are needed.
    - But we still don't want the client sending `id` or `created_at`.

    NOTE: This inherits from ItemBase for full replacement (PUT).
    For PATCH (partial updates), you'd make all fields Optional instead.
    """

    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    price: float = Field(gt=0)
    tags: list[str] = Field(default_factory=list)

    # Reuse the same validators as ItemBase
    @field_validator("name")
    @classmethod
    def name_must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Name must not be blank or only whitespace")
        return stripped

    @field_validator("tags")
    @classmethod
    def tags_must_be_lowercase(cls, value: list[str]) -> list[str]:
        return [tag.strip().lower() for tag in value]

    @field_validator("price")
    @classmethod
    def price_must_have_at_most_two_decimals(cls, value: float) -> float:
        return round(value, 2)


# =============================================================================
# RESPONSE MODEL - Used for API responses
# =============================================================================

class ItemResponse(ItemBase):
    """
    Schema for item responses (what the API returns to clients).

    This extends ItemBase with server-generated fields:
    - `id`: Auto-incrementing integer assigned by the database
    - `created_at`: Timestamp of when the item was created

    WHY separate from ItemCreate?
    - The client shouldn't set `id` or `created_at`.
    - The response includes everything the client needs to reference the item.
    - FastAPI uses this model to filter the response -- only fields defined here
      will appear in the JSON output (via `response_model`).
    """

    id: int = Field(
        description="Unique identifier assigned by the server.",
        examples=[1],
    )

    created_at: datetime = Field(
        description="UTC timestamp of when the item was created.",
        examples=["2025-01-15T10:30:00Z"],
    )

    # model_config with `from_attributes=True` allows Pydantic to read data
    # from ORM objects (like SQLAlchemy models) in addition to dicts.
    # We enable it here as a best practice even though we're using dicts.
    # In Chapter 3 when we add a real database, this will be essential.
    model_config = ConfigDict(from_attributes=True)


# =============================================================================
# USER MODEL - Demonstrates email validation
# =============================================================================

class User(BaseModel):
    """
    A user model demonstrating Pydantic's email validation.

    WHY EmailStr instead of plain str?
    - `EmailStr` uses the `email-validator` library to check format.
    - It catches typos like "user@" or "user@.com" at validation time.
    - Requires `pydantic[email]` in your dependencies.
    """

    username: str = Field(
        min_length=3,
        max_length=50,
        description="Unique username. Must be 3-50 characters.",
        examples=["johndoe"],
    )

    email: EmailStr = Field(
        description="A valid email address.",
        examples=["john.doe@example.com"],
    )

    full_name: str | None = Field(
        default=None,
        max_length=100,
        description="The user's full name (optional).",
        examples=["John Doe"],
    )

    is_active: bool = Field(
        default=True,
        description="Whether the user account is active.",
    )

    @field_validator("username")
    @classmethod
    def username_must_be_alphanumeric(cls, value: str) -> str:
        """
        Ensure usernames contain only letters, numbers, and underscores.

        WHY: Usernames often appear in URLs (/users/johndoe), so restricting
        characters prevents encoding issues and potential security problems.
        """
        if not value.replace("_", "").isalnum():
            raise ValueError(
                "Username must contain only letters, numbers, and underscores"
            )
        return value.lower()

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "username": "johndoe",
                    "email": "john.doe@example.com",
                    "full_name": "John Doe",
                    "is_active": True,
                }
            ]
        }
    )


# =============================================================================
# PAGINATION MODEL - Used for paginated list responses
# =============================================================================

class PaginatedResponse(BaseModel):
    """
    A generic wrapper for paginated list responses.

    WHY wrap list responses?
    - Bare lists (`[{...}, {...}]`) don't tell the client how many total items exist.
    - This wrapper provides metadata needed for pagination UI (page numbers, etc.).
    - It's a widely-adopted REST API convention.
    """

    items: list[ItemResponse] = Field(
        description="The list of items for the current page."
    )
    total: int = Field(
        description="Total number of items across all pages.",
        examples=[42],
    )
    skip: int = Field(
        description="Number of items skipped (offset).",
        examples=[0],
    )
    limit: int = Field(
        description="Maximum number of items returned per page.",
        examples=[10],
    )
