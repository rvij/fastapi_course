"""
models.py - Security-Related Data Models
==========================================

This module defines all Pydantic models used in the authentication and
authorization system. These models serve multiple purposes:

1. **Request validation**: Ensure incoming data meets security requirements
   (e.g., password length, valid email format).

2. **Response serialization**: Control what data is exposed in API responses
   (e.g., never return hashed_password to clients).

3. **Internal data representation**: Type-safe data structures for users,
   tokens, and permissions.

Security Principle: Data Minimization
--------------------------------------
Only collect and expose the minimum data necessary. Our response models
deliberately exclude sensitive fields like hashed_password. Pydantic's
model inheritance makes this pattern clean and maintainable.
"""

from enum import Enum
from pydantic import BaseModel, EmailStr, Field


# =============================================================================
# ENUMS: Roles and Permissions
# =============================================================================


class Role(str, Enum):
    """
    User roles for Role-Based Access Control (RBAC).

    Roles define broad categories of access. Each role implies a set of
    permissions (see ROLE_PERMISSIONS below).

    Design Decision: Using str+Enum
    --------------------------------
    By inheriting from both `str` and `Enum`, role values can be:
    - Serialized directly to JSON as strings
    - Compared with string values: role == "admin"
    - Stored in JWT payloads as plain strings
    - Used as dictionary keys

    Role Hierarchy (from most to least privileged):
    ------------------------------------------------
    ADMIN   - Full system access. Can manage users, roles, and configuration.
              Should be granted to very few people.
    MANAGER - Business operations access. Can view reports, manage data,
              but cannot modify system configuration or manage users.
    USER    - Standard access. Can read and write their own data.
              Default role for newly registered users.
    VIEWER  - Read-only access. Can view data but cannot modify anything.
              Useful for auditors, stakeholders, or demo accounts.
    """

    ADMIN = "admin"
    MANAGER = "manager"
    USER = "user"
    VIEWER = "viewer"


class Permission(str, Enum):
    """
    Fine-grained permissions for permission-based access control.

    While roles provide coarse-grained access control, permissions allow
    fine-grained control over specific actions. This is useful when you need
    more granularity than roles alone provide.

    Example: A MANAGER might have READ and WRITE permissions for business data,
    but not DELETE or MANAGE_USERS permissions.

    In a production system, you might store role-permission mappings in a
    database so they can be modified at runtime without code changes.
    """

    # Data access permissions
    READ = "read"  # View resources
    WRITE = "write"  # Create/update resources
    DELETE = "delete"  # Remove resources

    # Administrative permissions
    MANAGE_USERS = "manage_users"  # Create/modify/delete user accounts
    MANAGE_ROLES = "manage_roles"  # Assign/revoke roles
    VIEW_ADMIN_DASHBOARD = "view_admin_dashboard"  # Access admin dashboards


# ---------------------------------------------------------------------------
# Role-to-Permission mapping
# ---------------------------------------------------------------------------
# This mapping defines what each role is allowed to do. It implements
# a simple hierarchy where higher roles inherit all lower role permissions.
#
# In production, consider:
#   - Storing this in a database for runtime configurability
#   - Adding resource-level permissions (e.g., "read:own" vs "read:all")
#   - Implementing attribute-based access control (ABAC) for complex rules
# ---------------------------------------------------------------------------
ROLE_PERMISSIONS: dict[Role, set[Permission]] = {
    Role.ADMIN: {
        Permission.READ,
        Permission.WRITE,
        Permission.DELETE,
        Permission.MANAGE_USERS,
        Permission.MANAGE_ROLES,
        Permission.VIEW_ADMIN_DASHBOARD,
    },
    Role.MANAGER: {
        Permission.READ,
        Permission.WRITE,
        Permission.VIEW_ADMIN_DASHBOARD,
    },
    Role.USER: {
        Permission.READ,
        Permission.WRITE,
    },
    Role.VIEWER: {
        Permission.READ,
    },
}


# =============================================================================
# USER MODELS
# =============================================================================


class UserBase(BaseModel):
    """
    Base user model with fields common to all user representations.

    This is never used directly in API endpoints -- it serves as a base
    class to avoid repeating field definitions across models.
    """

    username: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Username (alphanumeric, underscore, hyphen only)",
        examples=["alice_dev"],
    )
    email: EmailStr = Field(
        ...,
        description="User's email address",
        examples=["alice@example.com"],
    )
    full_name: str | None = Field(
        default=None,
        max_length=100,
        description="User's full display name",
        examples=["Alice Developer"],
    )


class UserCreate(UserBase):
    """
    Model for user registration requests.

    This model includes the plain-text password (which will be hashed before
    storage) and applies validation rules to enforce password policy.

    Security: Password Policy
    --------------------------
    NIST SP 800-63B (2024) recommends:
    - Minimum 8 characters (we enforce this)
    - Maximum of at least 64 characters (we allow 128)
    - NO complexity requirements (special chars, uppercase, etc.)
    - Check against breached password databases (not implemented here,
      but should be in production -- see haveibeenpwned.com/API)
    - No periodic password expiration (unless evidence of compromise)

    The password field is NEVER logged, serialized to responses, or stored
    in plain text. It exists only long enough to be hashed.
    """

    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Plain-text password (will be hashed before storage)",
        examples=["strongpassword123"],
    )


class User(UserBase):
    """
    Public user model returned in API responses.

    CRITICAL: This model deliberately EXCLUDES hashed_password.
    It represents the safe, public-facing view of a user.

    The `roles` field determines what the user can access. Roles are
    stored as a list to support users having multiple roles (e.g., a user
    who is both a MANAGER and a VIEWER for different resources).
    """

    id: int = Field(..., description="Unique user identifier")
    disabled: bool = Field(
        default=False,
        description="Whether the account is disabled (soft delete)",
    )
    roles: list[Role] = Field(
        default_factory=lambda: [Role.USER],
        description="User's assigned roles for RBAC",
    )

    # Pydantic v2 configuration
    model_config = {
        # Allow creating from ORM objects or dict-like objects with attributes
        "from_attributes": True,
    }


class UserInDB(User):
    """
    Internal user model that includes the hashed password.

    This model is ONLY used internally -- never returned in API responses.
    It extends User with the hashed_password field needed for authentication.

    Why a separate model?
    ----------------------
    By keeping hashed_password in a subclass, we ensure it's impossible to
    accidentally include it in API responses. The response_model parameter
    in FastAPI routes will strip any fields not in the response model.

    The hashed_password is a bcrypt hash string that looks like:
    $2b$12$LJ3m4ys3Lk0TSwMvZK0Q3eG8PdFMxOqPxOjGH4k5MBJxEwQ1kJYa
    """

    hashed_password: str = Field(
        ...,
        description="bcrypt-hashed password (never expose to clients)",
    )


# =============================================================================
# TOKEN MODELS
# =============================================================================


class Token(BaseModel):
    """
    OAuth2 token response model.

    Returned after successful authentication. Contains both the access token
    (for API requests) and the refresh token (for obtaining new access tokens).

    The token_type is always "bearer" per the OAuth2 spec (RFC 6749 Section 7.1).
    This tells the client how to include the token in requests:
        Authorization: Bearer <access_token>

    Security Note:
    ---------------
    The client should store these tokens securely:
    - Access token:  In-memory variable (JavaScript) or secure storage
    - Refresh token: httpOnly cookie (web) or secure enclave (mobile)
    - NEVER in localStorage (vulnerable to XSS attacks)
    """

    access_token: str = Field(
        ...,
        description="JWT access token for API authentication",
    )
    token_type: str = Field(
        default="bearer",
        description="Token type (always 'bearer' per OAuth2 spec)",
    )
    refresh_token: str = Field(
        ...,
        description="JWT refresh token for obtaining new access tokens",
    )


class TokenData(BaseModel):
    """
    Decoded JWT token payload.

    This model represents the data extracted from a validated JWT token.
    It's used internally after token verification to pass user identity
    information through the dependency injection chain.

    Fields correspond to JWT claims:
    - username maps to the 'sub' (subject) claim
    - roles is a custom claim we add for RBAC
    - token_type distinguishes access vs refresh tokens
    """

    username: str | None = Field(
        default=None,
        description="Username from JWT 'sub' claim",
    )
    roles: list[Role] = Field(
        default_factory=list,
        description="User roles from JWT custom claim",
    )
    token_type: str = Field(
        default="access",
        description="Token type: 'access' or 'refresh'",
    )


# =============================================================================
# REQUEST/RESPONSE MODELS
# =============================================================================


class RoleUpdate(BaseModel):
    """
    Model for updating a user's roles (admin operation).

    Only ADMIN users should be able to modify roles. The API validates
    that the caller has the ADMIN role before processing this request.
    """

    roles: list[Role] = Field(
        ...,
        min_length=1,
        description="New roles to assign to the user",
        examples=[[Role.USER, Role.MANAGER]],
    )


class RefreshRequest(BaseModel):
    """
    Model for requesting a new access token using a refresh token.

    The client sends their refresh token to the /auth/refresh endpoint
    to obtain a new access token without re-entering credentials.
    """

    refresh_token: str = Field(
        ...,
        description="Valid refresh token from a previous login",
    )


class MessageResponse(BaseModel):
    """Generic message response for simple confirmations."""

    message: str
    detail: str | None = None
