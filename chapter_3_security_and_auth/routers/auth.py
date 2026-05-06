"""
routers/auth.py - Authentication Endpoints
============================================

This module defines the authentication endpoints for user registration,
login, token refresh, and profile retrieval. These endpoints implement
the OAuth2 password flow.

Endpoint Summary:
------------------
    POST /auth/register   - Create a new user account
    POST /auth/login      - Authenticate and receive JWT tokens
    POST /auth/refresh    - Exchange a refresh token for new tokens
    GET  /auth/me         - Get the current user's profile

Authentication Flow:
---------------------
    1. Client calls POST /auth/register with user details
    2. Client calls POST /auth/login with username + password (form data)
    3. Server returns { access_token, refresh_token, token_type }
    4. Client includes access_token in Authorization header for API calls
    5. When access_token expires, client calls POST /auth/refresh
    6. Server returns new tokens; client continues making API calls

Why Form Data for Login?
-------------------------
The OAuth2 spec (RFC 6749) requires the token endpoint to accept
`application/x-www-form-urlencoded` content type. FastAPI's
OAuth2PasswordRequestForm handles this automatically and integrates
with Swagger UI's "Authorize" button.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from jose import JWTError

from auth import (
    authenticate_user,
    fake_users_db,
    get_current_active_user,
    get_next_user_id,
    get_user,
)
from config import settings
from models import (
    RefreshRequest,
    Role,
    Token,
    User,
    UserCreate,
    UserInDB,
)
from security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
)

# ---------------------------------------------------------------------------
# Router Configuration
# ---------------------------------------------------------------------------
# prefix:    All routes in this router start with /auth
# tags:      Groups endpoints in Swagger UI under "Authentication"
# responses: Default error responses shown in OpenAPI docs
# ---------------------------------------------------------------------------
router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
    responses={
        401: {"description": "Invalid credentials or token"},
    },
)


# =============================================================================
# POST /auth/register - User Registration
# =============================================================================


@router.post(
    "/register",
    response_model=User,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
    responses={
        201: {"description": "User created successfully"},
        409: {"description": "Username or email already taken"},
        422: {"description": "Validation error (bad email, short password, etc.)"},
    },
)
async def register(user_data: UserCreate) -> User:
    """
    Register a new user account.

    Creates a new user with the provided details. The password is hashed
    using bcrypt before storage -- the plain-text password is never saved.

    New users receive the default USER role. Admin-level roles can only be
    assigned by an existing ADMIN via the /admin/users/{id}/roles endpoint.

    **Validation rules:**
    - Username: 3-50 characters, alphanumeric + underscore/hyphen
    - Email: Valid email format
    - Password: 8-128 characters (no complexity requirements per NIST guidelines)

    **Security considerations:**
    - Username uniqueness prevents confusion between accounts
    - Email uniqueness prevents account enumeration via registration
    - Password hashing ensures passwords are protected even if the database
      is compromised
    """
    # ---------------------------------------------------------------------------
    # Check for existing username
    # ---------------------------------------------------------------------------
    # We check this BEFORE hashing the password to avoid the ~250ms bcrypt
    # cost on a request that will fail anyway.
    # ---------------------------------------------------------------------------
    if user_data.username in fake_users_db:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{user_data.username}' is already taken",
        )

    # ---------------------------------------------------------------------------
    # Check for existing email
    # ---------------------------------------------------------------------------
    # This check prevents multiple accounts with the same email, which could
    # be used for account enumeration or confusion attacks.
    # ---------------------------------------------------------------------------
    existing_emails = {
        u["email"] for u in fake_users_db.values()
    }
    if user_data.email in existing_emails:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    # ---------------------------------------------------------------------------
    # Create the user
    # ---------------------------------------------------------------------------
    # 1. Hash the password (slow, ~250ms -- this is by design)
    # 2. Assign a unique ID
    # 3. Set default role to USER
    # 4. Store in the database
    # ---------------------------------------------------------------------------
    hashed_password = get_password_hash(user_data.password)

    new_user = {
        "id": get_next_user_id(),
        "username": user_data.username,
        "email": user_data.email,
        "full_name": user_data.full_name,
        "disabled": False,
        "hashed_password": hashed_password,
        "roles": [Role.USER],  # Default role -- never assign ADMIN by default
    }

    # Store in fake database (would be db.add() + db.commit() in production)
    fake_users_db[user_data.username] = new_user

    # Return the User model (which excludes hashed_password)
    return User(**new_user)


# =============================================================================
# POST /auth/login - OAuth2 Password Flow Login
# =============================================================================


@router.post(
    "/login",
    response_model=Token,
    summary="Login with username and password",
    responses={
        200: {"description": "Login successful, tokens returned"},
        401: {"description": "Incorrect username or password"},
    },
)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
) -> Token:
    """
    Authenticate a user and return JWT tokens.

    This endpoint implements the OAuth2 Resource Owner Password Credentials
    (ROPC) flow. It accepts username and password as form data (not JSON)
    per the OAuth2 specification.

    **Request format:**
    ```
    Content-Type: application/x-www-form-urlencoded

    username=alice&password=secret
    ```

    **Response:** JWT access token + refresh token.

    **Security notes:**
    - Credentials must be sent over HTTPS to prevent interception
    - Failed login attempts should be rate-limited (not implemented in this
      demo, but essential in production)
    - The error message is intentionally generic to prevent user enumeration
    - bcrypt's slow hashing provides natural brute-force protection (~250ms/attempt)

    **Swagger UI integration:**
    Click the "Authorize" button at the top of the Swagger docs page to
    test authenticated endpoints. Enter a username and password, and Swagger
    will automatically include the access token in subsequent requests.
    """
    # ---------------------------------------------------------------------------
    # Authenticate the user
    # ---------------------------------------------------------------------------
    # authenticate_user() returns None for both "user not found" and "wrong
    # password" -- this prevents username enumeration.
    # ---------------------------------------------------------------------------
    user = authenticate_user(form_data.username, form_data.password)

    if not user:
        # IMPORTANT: Generic error message. Never say "User not found" or
        # "Wrong password" separately -- this leaks information about which
        # usernames exist in the system.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # ---------------------------------------------------------------------------
    # Check if the account is disabled
    # ---------------------------------------------------------------------------
    # We check this after password verification so disabled accounts can't
    # be used to enumerate valid credentials.
    # ---------------------------------------------------------------------------
    if user.disabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account is disabled. Contact an administrator.",
        )

    # ---------------------------------------------------------------------------
    # Create JWT tokens
    # ---------------------------------------------------------------------------
    # The access token contains user identity + roles for authorization decisions.
    # The refresh token contains only the identity (roles are loaded fresh from
    # the database when refreshing).
    #
    # JWT payload claims:
    #   sub:   Subject (username) -- standard claim
    #   roles: User roles -- custom claim for RBAC
    #   type:  Token type (access/refresh) -- custom claim
    #   exp:   Expiration time -- standard claim (added by create_*_token)
    #   iat:   Issued at -- standard claim (added by create_*_token)
    # ---------------------------------------------------------------------------
    access_token = create_access_token(
        data={
            "sub": user.username,
            "roles": [role.value for role in user.roles],
        }
    )

    refresh_token = create_refresh_token(
        data={
            "sub": user.username,
        }
    )

    return Token(
        access_token=access_token,
        token_type="bearer",
        refresh_token=refresh_token,
    )


# =============================================================================
# POST /auth/refresh - Refresh Access Token
# =============================================================================


@router.post(
    "/refresh",
    response_model=Token,
    summary="Refresh access token",
    responses={
        200: {"description": "New tokens issued"},
        401: {"description": "Invalid or expired refresh token"},
    },
)
async def refresh_token(request: RefreshRequest) -> Token:
    """
    Exchange a refresh token for new access and refresh tokens.

    When the client's access token expires (typically after 30 minutes),
    it should call this endpoint with the refresh token to obtain new tokens
    without requiring the user to re-enter their credentials.

    **Flow:**
    1. Client detects 401 response from a protected endpoint
    2. Client sends refresh token to this endpoint
    3. Server validates the refresh token and issues new tokens
    4. Client retries the original request with the new access token

    **Security notes:**
    - We issue BOTH a new access token AND a new refresh token (rotation).
      This limits the window of opportunity if a refresh token is stolen.
    - We reload the user from the database to get the latest roles and
      check if the account has been disabled since the original login.
    - In production, you should maintain a revocation list and mark the
      old refresh token as used. If the old token is used again, it
      indicates theft -- revoke the entire token family.

    **Important:** This endpoint accepts JSON, not form data (unlike /login).
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        # Decode and verify the refresh token
        payload = decode_token(request.refresh_token)

        # Verify it's actually a refresh token (not an access token)
        token_type = payload.get("type")
        if token_type != settings.REFRESH_TOKEN_TYPE:
            raise credentials_exception

        # Extract username
        username: str | None = payload.get("sub")
        if username is None:
            raise credentials_exception

    except JWTError:
        raise credentials_exception

    # ---------------------------------------------------------------------------
    # Reload user from database
    # ---------------------------------------------------------------------------
    # We reload the user to:
    # 1. Verify the account still exists (hasn't been deleted)
    # 2. Get the latest roles (may have changed since original login)
    # 3. Check if the account has been disabled
    # ---------------------------------------------------------------------------
    user = get_user(username)
    if user is None:
        raise credentials_exception

    if user.disabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account is disabled. Contact an administrator.",
        )

    # ---------------------------------------------------------------------------
    # Issue new tokens with fresh data
    # ---------------------------------------------------------------------------
    # The new access token reflects the user's CURRENT roles, which may
    # have changed since the original login (e.g., promoted to ADMIN).
    # ---------------------------------------------------------------------------
    new_access_token = create_access_token(
        data={
            "sub": user.username,
            "roles": [role.value for role in user.roles],
        }
    )

    new_refresh_token = create_refresh_token(
        data={"sub": user.username}
    )

    return Token(
        access_token=new_access_token,
        token_type="bearer",
        refresh_token=new_refresh_token,
    )


# =============================================================================
# GET /auth/me - Current User Profile
# =============================================================================


@router.get(
    "/me",
    response_model=User,
    summary="Get current user profile",
    responses={
        200: {"description": "Current user profile"},
        401: {"description": "Not authenticated"},
    },
)
async def read_users_me(
    current_user: UserInDB = Depends(get_current_active_user),
) -> User:
    """
    Return the profile of the currently authenticated user.

    This endpoint demonstrates the simplest protected route pattern:
    just add `Depends(get_current_active_user)` to get the authenticated user.

    The dependency chain ensures:
    1. A valid Bearer token is present in the Authorization header
    2. The JWT signature is valid and the token hasn't expired
    3. The token contains a valid username
    4. The user exists in the database
    5. The user's account is not disabled

    If any of these checks fail, the client receives a 401 response
    before this function is ever called.

    **Response model:** `User` (excludes hashed_password).
    Even though `current_user` is a `UserInDB` (which has hashed_password),
    the `response_model=User` annotation tells FastAPI to serialize only
    the fields defined in `User`, automatically stripping sensitive data.
    """
    return User.model_validate(current_user)
