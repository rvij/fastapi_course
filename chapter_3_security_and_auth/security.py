"""
security.py - Core Security Functions
=======================================

This module contains the cryptographic primitives and token operations that
form the foundation of our authentication system. Every function here deals
with sensitive operations -- password hashing and JWT token creation/verification.

Architecture Overview:
----------------------
    ┌─────────────────┐
    │   auth.py       │  <-- Dependencies (who is this user?)
    │   (consumers)   │
    └────────┬────────┘
             │ calls
    ┌────────▼────────┐
    │  security.py    │  <-- This module (HOW do we verify identity?)
    │  (primitives)   │
    └────────┬────────┘
             │ uses
    ┌────────▼────────┐
    │  passlib /      │  <-- Third-party crypto libraries
    │  python-jose    │
    └─────────────────┘

Why separate security.py from auth.py?
---------------------------------------
- security.py: Pure functions with no FastAPI dependencies. Testable in isolation.
  Handles the "how" of cryptography.
- auth.py: FastAPI-specific dependencies and middleware. Handles the "who" of
  authentication using the primitives defined here.

This separation follows the Single Responsibility Principle and makes it easy
to swap cryptographic implementations without changing the auth flow.
"""

from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from passlib.context import CryptContext

from config import settings

# =============================================================================
# PASSWORD HASHING
# =============================================================================
# We use passlib's CryptContext, which provides a high-level interface for
# password hashing with several important features:
#
# 1. Algorithm agility: If we decide to switch from bcrypt to argon2, we can
#    add it to the schemes list and set bcrypt as deprecated. Existing bcrypt
#    hashes will still verify correctly, but new passwords will use argon2.
#    On next login, the password will be transparently re-hashed.
#
# 2. Automatic salt handling: bcrypt generates a random 128-bit salt for each
#    hash. We never need to manage salts manually.
#
# 3. Hash format detection: CryptContext automatically detects the algorithm
#    from the hash prefix ($2b$ for bcrypt) when verifying.
#
# Configuration:
#   schemes=["bcrypt"]    - Use bcrypt as the hashing algorithm
#   deprecated="auto"     - Automatically deprecate old schemes when new ones
#                           are added to the list
#
# Why bcrypt over alternatives?
# --------------------------------
# | Algorithm | Status      | Notes                                    |
# |-----------|-------------|------------------------------------------|
# | MD5       | BROKEN      | Fast, no salt, rainbow table vulnerable  |
# | SHA-256   | NOT SUITABLE| Fast, needs manual salting, GPU-friendly  |
# | bcrypt    | RECOMMENDED | Slow, auto-salted, CPU-hard              |
# | scrypt    | RECOMMENDED | Slow, auto-salted, memory-hard           |
# | argon2    | BEST        | Slow, auto-salted, memory-hard, newest   |
#
# We use bcrypt because it has the widest library support and is battle-tested
# for 25+ years. In a new project with no compatibility concerns, argon2id
# would be the ideal choice (it won the Password Hashing Competition in 2015).
# =============================================================================

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain-text password against a bcrypt hash.

    This function is called during login to check if the user-provided
    password matches the stored hash. It is intentionally slow (~250ms)
    to prevent brute-force attacks.

    Args:
        plain_password:   The password the user typed in the login form.
        hashed_password:  The bcrypt hash stored in the database.

    Returns:
        True if the password matches the hash, False otherwise.

    Security Notes:
    ----------------
    - This comparison is constant-time (provided by bcrypt internals),
      preventing timing attacks that could reveal whether specific
      characters in the password are correct.
    - The function never reveals WHY verification failed (wrong password
      vs. corrupted hash). The caller should return a generic "invalid
      credentials" error.

    Example:
        >>> hashed = get_password_hash("mypassword")
        >>> verify_password("mypassword", hashed)
        True
        >>> verify_password("wrongpassword", hashed)
        False
    """
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """
    Hash a plain-text password using bcrypt.

    This function is called during user registration to convert the
    plain-text password into a secure hash for storage.

    Args:
        password: The plain-text password to hash.

    Returns:
        A bcrypt hash string like:
        $2b$12$LJ3m4ys3Lk0TSwMvZK0Q3eG8PdFMxOqPxOjGH4k5MBJxEwQ1kJYa

    Security Notes:
    ----------------
    - A unique random salt is generated for each call, so hashing the
      same password twice produces different hashes. This is by design.
    - The cost factor (12 by default, the $12$ in the hash) means 2^12
      = 4,096 iterations of the key derivation function.
    - NEVER store the plain-text password. After this function returns,
      the plain password should be discarded.

    Example:
        >>> hash1 = get_password_hash("mypassword")
        >>> hash2 = get_password_hash("mypassword")
        >>> hash1 != hash2  # Different salts = different hashes
        True
        >>> verify_password("mypassword", hash1)
        True
    """
    return pwd_context.hash(password)


# =============================================================================
# JWT TOKEN OPERATIONS
# =============================================================================
# JSON Web Tokens (JWTs) are our mechanism for stateless authentication.
# After login, the server issues a signed token that the client includes
# in subsequent requests. The server verifies the signature on each request
# without needing to look up a session in a database.
#
# Token Flow:
#   1. User logs in with username/password
#   2. Server verifies credentials and creates a JWT with user claims
#   3. Client stores the JWT and sends it with each request
#   4. Server verifies the JWT signature and extracts user info
#
# We use python-jose for JWT operations because it:
#   - Supports multiple algorithms (HS256, RS256, etc.)
#   - Has built-in expiration checking
#   - Provides clear error types for different failure modes
#   - Is well-maintained and widely used in the FastAPI ecosystem
# =============================================================================


def create_access_token(
    data: dict,
    expires_delta: timedelta | None = None,
) -> str:
    """
    Create a signed JWT access token.

    This token is included in the Authorization header for API requests.
    It contains the user's identity and roles, allowing the server to
    authenticate and authorize requests without a database lookup.

    Args:
        data:           Dictionary of claims to include in the token.
                        Must include 'sub' (subject/username).
                        May include 'roles' and other custom claims.
        expires_delta:  Optional custom expiration time. Defaults to
                        ACCESS_TOKEN_EXPIRE_MINUTES from settings.

    Returns:
        A signed JWT string like:
        eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJhbGljZSJ9.xxx

    Token Payload Example:
        {
            "sub": "alice",           # Subject (username)
            "roles": ["user"],        # Custom claim: user roles
            "type": "access",         # Custom claim: token type
            "exp": 1700001800,        # Expiration timestamp
            "iat": 1700000000         # Issued-at timestamp
        }

    Security Notes:
    ----------------
    - The payload is Base64-encoded, NOT encrypted. Anyone can read the
      claims by decoding the token. Never include sensitive data (passwords,
      SSNs, credit cards) in the payload.
    - The signature ensures integrity: if the payload is tampered with,
      verification will fail.
    - Short expiration (30 min default) limits the damage window if a
      token is stolen.
    """
    # Copy to avoid mutating the caller's dictionary
    to_encode = data.copy()

    # Calculate expiration time
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    # Add standard and custom claims
    to_encode.update(
        {
            "exp": expire,  # Standard claim: when this token expires
            "iat": datetime.now(timezone.utc),  # Standard claim: when issued
            "type": settings.ACCESS_TOKEN_TYPE,  # Custom claim: token purpose
        }
    )

    # Sign the token with our secret key
    # jwt.encode() does: base64(header) + "." + base64(payload) + "." + signature
    encoded_jwt = jwt.encode(
        to_encode,
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return encoded_jwt


def create_refresh_token(data: dict) -> str:
    """
    Create a signed JWT refresh token.

    Refresh tokens have a longer lifetime than access tokens and are used
    solely to obtain new access tokens. They should be stored more securely
    than access tokens (e.g., httpOnly cookies instead of localStorage).

    Args:
        data: Dictionary of claims (typically just 'sub' for the username).

    Returns:
        A signed JWT string with type="refresh" and long expiration.

    Security Notes:
    ----------------
    - Refresh tokens are high-value targets. If stolen, an attacker can
      generate access tokens until the refresh token expires or is revoked.

    - Production enhancements to consider:
      1. Token rotation: Issue a new refresh token with each refresh, and
         invalidate the old one. If the old token is used again, it indicates
         theft -- revoke the entire token family.
      2. Token binding: Bind the refresh token to the client's IP or device
         fingerprint.
      3. Revocation list: Maintain a server-side list of revoked refresh
         tokens (in Redis or a database).
      4. One-time use: Each refresh token can only be used once.

    - We keep the refresh token payload minimal (just 'sub') because it's
      only used for identity, not authorization. Fresh roles are loaded from
      the database when issuing a new access token.
    """
    to_encode = data.copy()

    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.REFRESH_TOKEN_EXPIRE_DAYS
    )

    to_encode.update(
        {
            "exp": expire,
            "iat": datetime.now(timezone.utc),
            "type": settings.REFRESH_TOKEN_TYPE,  # Mark as refresh token
        }
    )

    encoded_jwt = jwt.encode(
        to_encode,
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return encoded_jwt


def decode_token(token: str) -> dict:
    """
    Decode and verify a JWT token.

    This function performs two critical operations:
    1. Signature verification: Ensures the token was signed by our server
       and hasn't been tampered with.
    2. Expiration checking: Ensures the token hasn't expired.

    Args:
        token: The JWT string to decode.

    Returns:
        The decoded payload as a dictionary.

    Raises:
        JWTError: If the token is invalid, expired, or has a bad signature.

    Error Scenarios:
    -----------------
    - Expired token:           jose.ExpiredSignatureError (subclass of JWTError)
    - Invalid signature:       jose.JWSError (subclass of JWTError)
    - Malformed token:         jose.JWTError
    - Missing required claims: jose.JWTClaimsError (subclass of JWTError)

    The caller (auth.py) should catch JWTError and return a 401 response.
    We intentionally don't catch exceptions here to let them propagate --
    the auth layer decides how to handle each error type.

    Security Notes:
    ----------------
    - We explicitly specify the algorithm to prevent "algorithm confusion"
      attacks where an attacker changes the header to use a different
      algorithm (e.g., switching from RS256 to HS256 and signing with the
      public key).
    - python-jose validates 'exp' automatically and raises
      ExpiredSignatureError if the token is expired.
    """
    # Decode and verify in one step
    # The `algorithms` parameter is a LIST, not a string -- this is intentional
    # to prevent algorithm confusion attacks. Only tokens signed with our
    # expected algorithm will be accepted.
    payload = jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.ALGORITHM],
    )
    return payload
