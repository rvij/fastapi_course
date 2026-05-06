"""
auth.py - Authentication Dependencies
=======================================

This module defines FastAPI dependencies for authentication and authorization.
Dependencies are the backbone of FastAPI's security system -- they form a chain
that processes each request, extracting and validating the user's identity
before the route handler ever executes.

Dependency Chain:
------------------
    Request arrives
        │
        ▼
    oauth2_scheme          Extract token from Authorization header
        │
        ▼
    get_current_user       Decode JWT, load user from database
        │
        ▼
    get_current_active_user  Verify user account is not disabled
        │
        ▼
    RoleChecker            Verify user has required roles (RBAC)
        │
        ▼
    Route handler          Process the actual request

Each step in the chain can short-circuit by raising HTTPException.
FastAPI's dependency injection system handles this elegantly -- you simply
declare what you need, and FastAPI resolves the chain automatically.

Why Class-Based Dependencies?
------------------------------
The RoleChecker is implemented as a callable class (using __call__) rather
than a plain function. This pattern is necessary when a dependency needs
configuration at definition time:

    # Function-based: can't parameterize
    async def require_admin(user = Depends(get_current_active_user)):
        if Role.ADMIN not in user.roles: raise ...

    # Class-based: parameterized at definition time
    admin_checker = RoleChecker([Role.ADMIN])  # Configure once
    # Then use as: Depends(admin_checker)      # Reuse everywhere
"""

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError

from config import settings
from models import Role, TokenData, User, UserInDB
from security import get_password_hash, verify_password, decode_token

# =============================================================================
# OAuth2 Scheme
# =============================================================================
# OAuth2PasswordBearer is a FastAPI utility class that does three things:
#
# 1. OpenAPI Schema: Adds a "securitySchemes" entry to the OpenAPI spec,
#    which creates the "Authorize" button in Swagger UI. The tokenUrl
#    tells Swagger where to send login requests.
#
# 2. Token Extraction: When used as a dependency, it extracts the token
#    from the `Authorization: Bearer <token>` header.
#
# 3. Auto 401: If no valid Authorization header is present, it returns
#    a 401 Unauthorized response with `WWW-Authenticate: Bearer` header.
#
# The tokenUrl is relative to the API root. Since our login endpoint is
# at POST /auth/login, we set tokenUrl="auth/login".
# =============================================================================

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")


# =============================================================================
# FAKE USER DATABASE
# =============================================================================
# In a real application, this would be a database (PostgreSQL, MongoDB, etc.).
# We use a dictionary for demonstration purposes.
#
# IMPORTANT: This is an in-memory store. Data is lost when the server restarts.
# In Chapter 4, we'll replace this with a real database using SQLAlchemy.
#
# Security Note: Even in a demo, we store hashed passwords, never plaintext.
# The passwords below are bcrypt hashes of the indicated plaintext values.
# =============================================================================

# Pre-computed bcrypt hashes for demo accounts.
# In production, these would be in a database, created during user registration.
fake_users_db: dict[str, dict] = {
    "alice": {
        "id": 1,
        "username": "alice",
        "email": "alice@example.com",
        "full_name": "Alice Admin",
        "disabled": False,
        "hashed_password": get_password_hash("alicepassword"),
        "roles": [Role.ADMIN, Role.USER],
    },
    "bob": {
        "id": 2,
        "username": "bob",
        "email": "bob@example.com",
        "full_name": "Bob Manager",
        "disabled": False,
        "hashed_password": get_password_hash("bobpassword"),
        "roles": [Role.MANAGER, Role.USER],
    },
    "charlie": {
        "id": 3,
        "username": "charlie",
        "email": "charlie@example.com",
        "full_name": "Charlie User",
        "disabled": False,
        "hashed_password": get_password_hash("charliepassword"),
        "roles": [Role.USER],
    },
    "diana": {
        "id": 4,
        "username": "diana",
        "email": "diana@example.com",
        "full_name": "Diana Disabled",
        "disabled": True,  # This account is deactivated
        "hashed_password": get_password_hash("dianapassword"),
        "roles": [Role.USER],
    },
}

# Auto-increment counter for new user IDs
_next_user_id: int = 5


def get_next_user_id() -> int:
    """Thread-unsafe ID generator. Use a database sequence in production."""
    global _next_user_id
    uid = _next_user_id
    _next_user_id += 1
    return uid


# =============================================================================
# USER LOOKUP FUNCTIONS
# =============================================================================


def get_user(username: str) -> UserInDB | None:
    """
    Look up a user by username in the fake database.

    Args:
        username: The username to search for.

    Returns:
        A UserInDB instance if found, None otherwise.

    In production, this would be:
        async def get_user(username: str, db: AsyncSession) -> User | None:
            result = await db.execute(select(User).where(User.username == username))
            return result.scalar_one_or_none()
    """
    if username in fake_users_db:
        user_dict = fake_users_db[username]
        return UserInDB(**user_dict)
    return None


def authenticate_user(username: str, password: str) -> UserInDB | None:
    """
    Verify a user's credentials (username + password).

    This function is called during login. It:
    1. Looks up the user by username
    2. Verifies the password against the stored bcrypt hash
    3. Returns the user if both checks pass, None otherwise

    Args:
        username: The claimed username.
        password: The plain-text password to verify.

    Returns:
        The authenticated UserInDB, or None if authentication fails.

    Security Notes:
    ----------------
    - We return None for BOTH "user not found" and "wrong password" cases.
      This prevents username enumeration attacks, where an attacker probes
      the login endpoint to discover valid usernames.

    - The error message shown to the user should be generic:
      "Incorrect username or password" -- never "User not found" or
      "Wrong password" separately.

    - bcrypt's verify_password is intentionally slow (~250ms), which
      provides natural rate limiting against brute-force attacks. However,
      if the user doesn't exist, we skip the hash comparison, which is
      faster. A sophisticated attacker could use this timing difference
      for username enumeration. To prevent this, you could hash a dummy
      password when the user is not found:

          if not user:
              pwd_context.verify(password, DUMMY_HASH)  # Constant time
              return None
    """
    user = get_user(username)
    if not user:
        return None
    if not verify_password(password, user.hashed_password):
        return None
    return user


# =============================================================================
# AUTHENTICATION DEPENDENCIES
# =============================================================================


async def get_current_user(
    token: str = Depends(oauth2_scheme),
) -> UserInDB:
    """
    FastAPI dependency: Extract and validate the current user from a JWT token.

    This is the core authentication dependency. It:
    1. Receives the token from oauth2_scheme (extracted from Authorization header)
    2. Decodes and verifies the JWT signature and expiration
    3. Extracts the username from the 'sub' claim
    4. Loads the user from the database
    5. Returns the user or raises 401

    Args:
        token: JWT token string, automatically extracted by oauth2_scheme.

    Returns:
        The authenticated UserInDB instance.

    Raises:
        HTTPException(401): If the token is invalid, expired, or the user
        doesn't exist.

    Usage in routes:
        @router.get("/profile")
        async def profile(user: User = Depends(get_current_user)):
            return user

    Security Notes:
    ----------------
    - The WWW-Authenticate header in the error response tells the client
      what authentication scheme to use (Bearer).
    - We verify the token type is "access" to prevent refresh tokens from
      being used for API access. This is a defense-in-depth measure.
    - If the user was deleted after the token was issued, the database
      lookup will fail and we'll return 401. This provides a basic form
      of token revocation.
    """
    # Standard 401 response for auth failures
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        # The WWW-Authenticate header is required by the HTTP spec (RFC 7235)
        # when returning a 401 response. It tells the client what
        # authentication scheme to use.
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        # Decode and verify the JWT (checks signature + expiration)
        payload = decode_token(token)

        # Extract the subject claim (username)
        username: str | None = payload.get("sub")
        if username is None:
            raise credentials_exception

        # Verify this is an access token, not a refresh token
        token_type = payload.get("type")
        if token_type != settings.ACCESS_TOKEN_TYPE:
            raise credentials_exception

        # Extract roles from the token payload
        roles = payload.get("roles", [])
        token_data = TokenData(
            username=username,
            roles=roles,
            token_type=token_type,
        )

    except JWTError:
        # Catches: expired token, invalid signature, malformed token
        # We intentionally don't distinguish between error types to
        # prevent information leakage about why authentication failed.
        raise credentials_exception

    # Load the user from the database to get the latest state
    # (user may have been disabled or deleted since the token was issued)
    user = get_user(token_data.username)
    if user is None:
        raise credentials_exception

    return user


async def get_current_active_user(
    current_user: UserInDB = Depends(get_current_user),
) -> UserInDB:
    """
    FastAPI dependency: Ensure the authenticated user's account is active.

    This adds a second layer of validation after get_current_user.
    Even if a user has a valid token, they can't access the API if their
    account has been disabled.

    Use cases for disabled accounts:
    - Account suspended for ToS violation
    - Employee terminated (account disabled, not deleted)
    - User requested account deactivation
    - Account flagged for suspicious activity

    Args:
        current_user: The authenticated user from get_current_user.

    Returns:
        The same user, if their account is active.

    Raises:
        HTTPException(400): If the user's account is disabled.

    Why 400 and not 403?
    ----------------------
    There's debate about the correct status code. Options:
    - 400: "Bad Request" -- the request itself is valid but can't be
           processed because the account is disabled. (Our choice)
    - 403: "Forbidden" -- the user is authenticated but not authorized.
    - 401: "Unauthorized" -- technically incorrect since the user IS
           authenticated, just disabled.

    We use 400 to clearly distinguish from 401 (not authenticated)
    and 403 (missing role/permission).
    """
    if current_user.disabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Inactive user account",
        )
    return current_user


# =============================================================================
# ROLE-BASED ACCESS CONTROL (RBAC) DEPENDENCIES
# =============================================================================


class RoleChecker:
    """
    Class-based dependency for role-based access control.

    This dependency checks whether the current user has at least one of
    the required roles. If not, it returns a 403 Forbidden response.

    Why a class instead of a function?
    ------------------------------------
    FastAPI dependencies that need configuration (like "which roles are
    required?") must be implemented as callable classes. The __init__
    receives the configuration, and __call__ performs the check.

    Usage:
        # Define role requirements
        require_admin = RoleChecker([Role.ADMIN])
        require_manager_or_admin = RoleChecker([Role.ADMIN, Role.MANAGER])

        # Use as route dependency
        @router.get("/admin/users", dependencies=[Depends(require_admin)])
        async def list_users():
            ...

        # Or inject the user directly
        @router.get("/dashboard")
        async def dashboard(
            user: User = Depends(RoleChecker([Role.ADMIN, Role.MANAGER]))
        ):
            return {"message": f"Welcome, {user.full_name}"}

    Authorization Logic:
    ----------------------
    We use ANY (OR) logic: the user needs at least ONE of the required roles.
    This is the most common pattern:
    - require_admin = RoleChecker([Role.ADMIN])        # Only admins
    - require_staff = RoleChecker([Role.ADMIN, Role.MANAGER])  # Admin OR Manager

    For AND logic (user must have ALL roles), you'd modify the check:
        if not all(role in user.roles for role in self.required_roles):
    """

    def __init__(self, required_roles: list[Role]) -> None:
        """
        Initialize the role checker with required roles.

        Args:
            required_roles: List of roles, at least one of which the user
                          must possess. Empty list means any authenticated
                          user is allowed.
        """
        self.required_roles = required_roles

    def __call__(
        self,
        current_user: UserInDB = Depends(get_current_active_user),
    ) -> UserInDB:
        """
        Check that the current user has at least one required role.

        This method is called by FastAPI's dependency injection system.
        It receives the current user (already authenticated and verified
        as active) and checks their roles.

        Args:
            current_user: The authenticated, active user.

        Returns:
            The user, if they have a required role.

        Raises:
            HTTPException(403): If the user lacks all required roles.

        Why 403 and not 401?
        ----------------------
        - 401 = "Who are you?" (authentication failure)
        - 403 = "I know who you are, but you can't do this" (authorization failure)

        The user IS authenticated (we know who they are), they just don't
        have permission for this action.
        """
        # If no roles are required, any authenticated user is allowed
        if not self.required_roles:
            return current_user

        # Check if the user has ANY of the required roles (OR logic)
        user_has_role = any(
            role in current_user.roles for role in self.required_roles
        )

        if not user_has_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Access denied. Required roles: "
                    f"{[r.value for r in self.required_roles]}. "
                    f"Your roles: {[r.value for r in current_user.roles]}."
                ),
            )

        return current_user


def require_roles(*roles: Role) -> RoleChecker:
    """
    Shorthand function to create a RoleChecker dependency.

    This provides a cleaner API for common cases:

        # Instead of:
        dependencies=[Depends(RoleChecker([Role.ADMIN]))]

        # You can write:
        dependencies=[Depends(require_roles(Role.ADMIN))]

        # Multiple roles (OR logic):
        dependencies=[Depends(require_roles(Role.ADMIN, Role.MANAGER))]

    Args:
        *roles: One or more roles that grant access to the endpoint.

    Returns:
        A configured RoleChecker instance.
    """
    return RoleChecker(list(roles))
