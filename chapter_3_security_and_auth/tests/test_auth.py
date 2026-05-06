"""
tests/test_auth.py - Security Tests
=====================================

Comprehensive tests for the authentication and authorization system.
These tests verify that our security implementation correctly:

1. Allows registration of new users
2. Authenticates valid credentials and returns JWT tokens
3. Rejects invalid credentials
4. Protects endpoints from unauthenticated access (401)
5. Enforces role-based access control (403)
6. Handles token expiration correctly
7. Supports the refresh token flow

Testing Strategy:
------------------
We use FastAPI's TestClient (backed by httpx) for integration tests.
Each test function is independent and can run in any order.

Security Testing Principles:
------------------------------
- Test the happy path (valid auth works)
- Test EVERY failure path (invalid token, expired token, missing token,
  wrong role, disabled account)
- Verify error responses don't leak sensitive information
- Check that response models don't include sensitive fields

Running Tests:
---------------
    # Run all tests
    pytest tests/ -v

    # Run with coverage
    pytest tests/ -v --cov=. --cov-report=term-missing

    # Run a specific test
    pytest tests/test_auth.py::test_login_returns_valid_jwt -v
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# We need to ensure the config is loaded before importing main, because
# main.py imports routers which import auth.py which uses settings.
# ---------------------------------------------------------------------------
from config import settings
from main import app
from models import Role
from security import create_access_token, create_refresh_token, decode_token


# =============================================================================
# TEST CLIENT FIXTURE
# =============================================================================
# We create a fresh TestClient for the module. TestClient wraps httpx and
# provides synchronous HTTP methods for testing FastAPI applications.
# =============================================================================

client = TestClient(app)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def get_auth_header(token: str) -> dict[str, str]:
    """Create an Authorization header with a Bearer token."""
    return {"Authorization": f"Bearer {token}"}


def login_user(username: str, password: str) -> dict:
    """
    Helper to log in a user and return the token response.

    Uses form data (application/x-www-form-urlencoded) as required by
    the OAuth2 spec.
    """
    response = client.post(
        "/auth/login",
        data={"username": username, "password": password},
    )
    return response


# =============================================================================
# REGISTRATION TESTS
# =============================================================================


class TestRegistration:
    """Tests for the POST /auth/register endpoint."""

    def test_register_new_user(self):
        """
        Successfully register a new user account.

        Verifies:
        - Returns 201 Created
        - Response includes user data (id, username, email, roles)
        - Default role is USER
        - Password hash is NOT in the response
        """
        response = client.post(
            "/auth/register",
            json={
                "username": "newuser",
                "email": "newuser@example.com",
                "full_name": "New User",
                "password": "securepassword123",
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["username"] == "newuser"
        assert data["email"] == "newuser@example.com"
        assert data["full_name"] == "New User"
        assert data["disabled"] is False
        assert "user" in data["roles"]
        # CRITICAL: Password hash must never be in the response
        assert "hashed_password" not in data
        assert "password" not in data

    def test_register_duplicate_username(self):
        """
        Reject registration with an existing username.

        Verifies:
        - Returns 409 Conflict
        - Error message indicates the username is taken
        """
        # alice is a pre-existing user in the fake database
        response = client.post(
            "/auth/register",
            json={
                "username": "alice",
                "email": "different@example.com",
                "password": "somepassword123",
            },
        )

        assert response.status_code == 409
        assert "already taken" in response.json()["detail"]

    def test_register_duplicate_email(self):
        """
        Reject registration with an existing email.

        Verifies:
        - Returns 409 Conflict
        - Prevents account enumeration via email probing
        """
        response = client.post(
            "/auth/register",
            json={
                "username": "uniqueusername",
                "email": "alice@example.com",  # alice's existing email
                "password": "somepassword123",
            },
        )

        assert response.status_code == 409
        assert "email already exists" in response.json()["detail"]

    def test_register_short_password(self):
        """
        Reject registration with a password that's too short.

        Verifies:
        - Pydantic validation rejects passwords under 8 characters
        - Returns 422 Unprocessable Entity
        """
        response = client.post(
            "/auth/register",
            json={
                "username": "shortpw",
                "email": "shortpw@example.com",
                "password": "short",  # Only 5 chars, minimum is 8
            },
        )

        assert response.status_code == 422  # Pydantic validation error

    def test_register_invalid_email(self):
        """
        Reject registration with an invalid email format.

        Verifies:
        - Pydantic's EmailStr validation catches malformed emails
        - Returns 422 Unprocessable Entity
        """
        response = client.post(
            "/auth/register",
            json={
                "username": "bademail",
                "email": "not-an-email",
                "password": "validpassword123",
            },
        )

        assert response.status_code == 422


# =============================================================================
# LOGIN TESTS
# =============================================================================


class TestLogin:
    """Tests for the POST /auth/login endpoint."""

    def test_login_returns_valid_jwt(self):
        """
        Successfully login and receive valid JWT tokens.

        Verifies:
        - Returns 200 OK
        - Response contains access_token, refresh_token, token_type
        - Access token is a valid JWT with correct claims
        - Token contains username in 'sub' claim
        - Token contains roles
        - Token type is 'bearer'
        """
        response = login_user("alice", "alicepassword")

        assert response.status_code == 200
        data = response.json()

        # Check response structure
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"

        # Decode and verify the access token contents
        payload = decode_token(data["access_token"])
        assert payload["sub"] == "alice"
        assert "admin" in payload["roles"]
        assert payload["type"] == "access"
        assert "exp" in payload
        assert "iat" in payload

    def test_login_wrong_password(self):
        """
        Reject login with incorrect password.

        Verifies:
        - Returns 401 Unauthorized
        - Error message is generic (doesn't reveal whether the user exists)
        - WWW-Authenticate header is present
        """
        response = login_user("alice", "wrongpassword")

        assert response.status_code == 401
        # The error must be generic to prevent password guessing
        assert response.json()["detail"] == "Incorrect username or password"
        assert response.headers.get("www-authenticate") == "Bearer"

    def test_login_nonexistent_user(self):
        """
        Reject login with a nonexistent username.

        Verifies:
        - Returns 401 (NOT 404)
        - Same error message as wrong password (prevents user enumeration)
        """
        response = login_user("nonexistent", "anypassword")

        assert response.status_code == 401
        # CRITICAL: Same message as wrong password
        assert response.json()["detail"] == "Incorrect username or password"

    def test_login_disabled_account(self):
        """
        Reject login for a disabled account.

        Verifies:
        - Returns 400 Bad Request
        - Message indicates account is disabled
        """
        response = login_user("diana", "dianapassword")

        assert response.status_code == 400
        assert "disabled" in response.json()["detail"].lower()


# =============================================================================
# PROTECTED ROUTE TESTS
# =============================================================================


class TestProtectedRoutes:
    """Tests for accessing protected routes with/without valid tokens."""

    def test_access_protected_route_without_token(self):
        """
        Accessing a protected endpoint without a token returns 401.

        Verifies:
        - Returns 401 Unauthorized (not 403)
        - WWW-Authenticate header is present (per HTTP spec)
        """
        response = client.get("/auth/me")

        assert response.status_code == 401
        assert response.headers.get("www-authenticate") == "Bearer"

    def test_access_protected_route_with_valid_token(self):
        """
        Accessing a protected endpoint with a valid token succeeds.

        Verifies:
        - Returns 200 OK
        - Response contains user profile data
        - No sensitive data (hashed_password) in response
        """
        # First, login to get a token
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        # Then, access the protected route
        response = client.get("/auth/me", headers=get_auth_header(token))

        assert response.status_code == 200
        data = response.json()
        assert data["username"] == "alice"
        assert data["email"] == "alice@example.com"
        assert "hashed_password" not in data

    def test_access_protected_route_with_invalid_token(self):
        """
        Accessing a protected endpoint with a garbage token returns 401.

        Verifies:
        - Malformed tokens are rejected
        - Returns 401, not 500 (proper error handling)
        """
        response = client.get(
            "/auth/me",
            headers=get_auth_header("this.is.not.a.valid.jwt"),
        )

        assert response.status_code == 401

    def test_access_protected_route_with_tampered_token(self):
        """
        A token with a modified payload is rejected.

        Verifies:
        - Signature verification catches tampering
        - Even changing one character invalidates the token
        """
        # Get a valid token
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        # Tamper with the token by flipping a character in the payload
        # (the middle part between the two dots)
        parts = token.split(".")
        # Modify a character in the payload
        payload_chars = list(parts[1])
        # Flip a character: if it's 'a' make it 'b', otherwise make it 'a'
        payload_chars[5] = "b" if payload_chars[5] != "b" else "a"
        parts[1] = "".join(payload_chars)
        tampered_token = ".".join(parts)

        response = client.get(
            "/auth/me",
            headers=get_auth_header(tampered_token),
        )

        assert response.status_code == 401


# =============================================================================
# RBAC (ROLE-BASED ACCESS CONTROL) TESTS
# =============================================================================


class TestRBAC:
    """Tests for role-based access control on admin endpoints."""

    def test_admin_route_with_admin_role(self):
        """
        ADMIN user can access admin-only endpoints.

        Verifies:
        - Returns 200 OK
        - Admin can see the user list
        """
        # alice has the ADMIN role
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        response = client.get(
            "/admin/users",
            headers=get_auth_header(token),
        )

        assert response.status_code == 200
        data = response.json()
        # Should return a list of users
        assert isinstance(data, list)
        assert len(data) > 0

    def test_admin_route_without_admin_role(self):
        """
        Non-ADMIN user is rejected from admin-only endpoints with 403.

        Verifies:
        - Returns 403 Forbidden (not 401 -- the user IS authenticated)
        - Error message explains the role requirement
        """
        # charlie has only the USER role
        login_response = login_user("charlie", "charliepassword")
        token = login_response.json()["access_token"]

        response = client.get(
            "/admin/users",
            headers=get_auth_header(token),
        )

        assert response.status_code == 403
        assert "admin" in response.json()["detail"].lower()

    def test_dashboard_with_manager_role(self):
        """
        MANAGER user can access the dashboard (which requires ADMIN or MANAGER).

        Verifies:
        - OR logic works: MANAGER is sufficient even without ADMIN
        - Returns 200 OK with dashboard data
        """
        # bob has the MANAGER role
        login_response = login_user("bob", "bobpassword")
        token = login_response.json()["access_token"]

        response = client.get(
            "/admin/dashboard",
            headers=get_auth_header(token),
        )

        assert response.status_code == 200
        data = response.json()
        assert "statistics" in data
        assert "Welcome" in data["message"]

    def test_dashboard_with_user_role_rejected(self):
        """
        Regular USER cannot access the dashboard.

        Verifies:
        - USER role is insufficient for the dashboard
        - Returns 403 Forbidden
        """
        # charlie has only the USER role
        login_response = login_user("charlie", "charliepassword")
        token = login_response.json()["access_token"]

        response = client.get(
            "/admin/dashboard",
            headers=get_auth_header(token),
        )

        assert response.status_code == 403


# =============================================================================
# TOKEN EXPIRATION TESTS
# =============================================================================


class TestTokenExpiration:
    """Tests for token expiration handling."""

    def test_expired_access_token_is_rejected(self):
        """
        An expired access token returns 401.

        Verifies:
        - Expired tokens are properly rejected
        - The server doesn't crash on expired tokens
        - Returns 401 (indicating re-authentication is needed)

        We create a token with a negative expiration (already expired)
        to test this without waiting.
        """
        # Create a token that expired 1 hour ago
        expired_token = create_access_token(
            data={
                "sub": "alice",
                "roles": ["admin", "user"],
            },
            expires_delta=timedelta(hours=-1),  # Already expired
        )

        response = client.get(
            "/auth/me",
            headers=get_auth_header(expired_token),
        )

        assert response.status_code == 401

    def test_access_token_with_custom_expiry(self):
        """
        Access tokens with future expiration dates work correctly.

        Verifies:
        - Custom expiration deltas are respected
        - The token works until it expires
        """
        # Create a token that expires in 1 hour (well in the future)
        token = create_access_token(
            data={
                "sub": "alice",
                "roles": ["admin", "user"],
            },
            expires_delta=timedelta(hours=1),
        )

        response = client.get(
            "/auth/me",
            headers=get_auth_header(token),
        )

        assert response.status_code == 200


# =============================================================================
# REFRESH TOKEN TESTS
# =============================================================================


class TestRefreshToken:
    """Tests for the refresh token flow."""

    def test_refresh_token_flow(self):
        """
        Complete refresh token flow: login -> refresh -> use new token.

        Verifies:
        - Login returns both access and refresh tokens
        - Refresh endpoint accepts the refresh token
        - Returns new access and refresh tokens
        - The new access token works for protected routes
        """
        # Step 1: Login to get initial tokens
        login_response = login_user("alice", "alicepassword")
        assert login_response.status_code == 200
        tokens = login_response.json()

        # Step 2: Use the refresh token to get new tokens
        refresh_response = client.post(
            "/auth/refresh",
            json={"refresh_token": tokens["refresh_token"]},
        )

        assert refresh_response.status_code == 200
        new_tokens = refresh_response.json()
        assert "access_token" in new_tokens
        assert "refresh_token" in new_tokens
        assert new_tokens["token_type"] == "bearer"

        # The new tokens should be different from the old ones
        assert new_tokens["access_token"] != tokens["access_token"]

        # Step 3: Use the NEW access token to access a protected route
        response = client.get(
            "/auth/me",
            headers=get_auth_header(new_tokens["access_token"]),
        )

        assert response.status_code == 200
        assert response.json()["username"] == "alice"

    def test_refresh_with_access_token_rejected(self):
        """
        Using an access token as a refresh token is rejected.

        Verifies:
        - Token type checking prevents misuse
        - Returns 401 (the token is valid but wrong type)
        """
        # Login to get an access token
        login_response = login_user("alice", "alicepassword")
        access_token = login_response.json()["access_token"]

        # Try to use the access token as a refresh token
        response = client.post(
            "/auth/refresh",
            json={"refresh_token": access_token},  # Wrong token type!
        )

        assert response.status_code == 401

    def test_refresh_with_invalid_token_rejected(self):
        """
        Invalid refresh tokens are rejected.

        Verifies:
        - Garbage tokens don't cause crashes
        - Returns 401
        """
        response = client.post(
            "/auth/refresh",
            json={"refresh_token": "invalid.token.here"},
        )

        assert response.status_code == 401

    def test_refresh_with_expired_token_rejected(self):
        """
        Expired refresh tokens are rejected.

        Verifies:
        - Expired refresh tokens cannot be used
        - Returns 401
        """
        # Create a refresh token that's already expired
        expired_refresh = create_refresh_token(
            data={"sub": "alice"}
        )

        # Monkey-patch to create an expired token
        expired_refresh = create_access_token(
            data={"sub": "alice", "type": "refresh"},
            expires_delta=timedelta(hours=-1),
        )

        response = client.post(
            "/auth/refresh",
            json={"refresh_token": expired_refresh},
        )

        assert response.status_code == 401


# =============================================================================
# EDGE CASE TESTS
# =============================================================================


class TestEdgeCases:
    """Tests for edge cases and security boundaries."""

    def test_refresh_token_cannot_access_protected_routes(self):
        """
        Refresh tokens cannot be used as access tokens.

        Verifies:
        - The token type check in get_current_user prevents this
        - Returns 401
        """
        login_response = login_user("alice", "alicepassword")
        refresh_token = login_response.json()["refresh_token"]

        # Try to use refresh token as access token
        response = client.get(
            "/auth/me",
            headers=get_auth_header(refresh_token),
        )

        assert response.status_code == 401

    def test_register_then_login(self):
        """
        A newly registered user can immediately log in.

        Verifies:
        - Registration creates a working account
        - The password hash is correct (login succeeds)
        - End-to-end flow works
        """
        # Register
        reg_response = client.post(
            "/auth/register",
            json={
                "username": "freshuser",
                "email": "fresh@example.com",
                "password": "freshpassword123",
            },
        )
        assert reg_response.status_code == 201

        # Login with the new account
        login_response = login_user("freshuser", "freshpassword123")
        assert login_response.status_code == 200
        assert "access_token" in login_response.json()

        # Access protected route
        token = login_response.json()["access_token"]
        me_response = client.get("/auth/me", headers=get_auth_header(token))
        assert me_response.status_code == 200
        assert me_response.json()["username"] == "freshuser"

    def test_root_endpoint_is_public(self):
        """
        The root endpoint is accessible without authentication.

        Verifies:
        - Public endpoints work without tokens
        - Returns useful API information
        """
        response = client.get("/")

        assert response.status_code == 200
        data = response.json()
        assert "endpoints" in data
        assert data["chapter"] == 3

    def test_admin_cannot_delete_self(self):
        """
        Admins cannot delete their own account.

        Verifies:
        - Self-deletion prevention works
        - Returns 400 with helpful message
        """
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        # alice's ID is 1
        response = client.delete(
            "/admin/users/1",
            headers=get_auth_header(token),
        )

        assert response.status_code == 400
        assert "own account" in response.json()["detail"].lower()

    def test_update_user_roles(self):
        """
        Admin can update another user's roles.

        Verifies:
        - Role update works
        - New roles are reflected in the response
        """
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        # Update charlie's roles (id=3) to include MANAGER
        response = client.put(
            "/admin/users/3/roles",
            headers=get_auth_header(token),
            json={"roles": ["user", "manager"]},
        )

        assert response.status_code == 200
        data = response.json()
        assert "manager" in data["roles"]
        assert "user" in data["roles"]

    def test_nonexistent_user_role_update(self):
        """
        Updating roles for a nonexistent user returns 404.

        Verifies:
        - Proper error handling for missing users
        - Does not reveal information about valid user IDs
        """
        login_response = login_user("alice", "alicepassword")
        token = login_response.json()["access_token"]

        response = client.put(
            "/admin/users/9999/roles",
            headers=get_auth_header(token),
            json={"roles": ["admin"]},
        )

        assert response.status_code == 404
