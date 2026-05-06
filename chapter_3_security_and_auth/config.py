"""
config.py - Security Configuration
====================================

This module centralizes all security-related configuration for the application.
Every setting here has direct security implications -- changing them carelessly
can expose your application to attacks.

Design Decisions:
-----------------
- We use a simple class with classmethod-based env loading instead of requiring
  pydantic-settings as an extra dependency. This keeps requirements minimal.
- All secrets support environment variable overrides so they never need to be
  hardcoded in source code.
- Defaults are provided for DEVELOPMENT ONLY. In production, every secret
  must be set via environment variables.

Security Principle: Defense in Depth
------------------------------------
Each setting here represents a layer of defense. Token expiry limits the window
of attack if a token is stolen. Strong algorithms prevent cryptographic attacks.
Secret rotation limits the damage of key compromise.
"""

import os
import secrets
from typing import ClassVar


class Settings:
    """
    Application security settings.

    In production, these MUST be configured via environment variables.
    The defaults here are ONLY suitable for local development.

    Environment Variables:
        SECRET_KEY              - JWT signing key (min 32 bytes of entropy)
        ALGORITHM               - JWT signing algorithm
        ACCESS_TOKEN_EXPIRE_MINUTES  - Access token lifetime in minutes
        REFRESH_TOKEN_EXPIRE_DAYS    - Refresh token lifetime in days
    """

    # ---------------------------------------------------------------------------
    # SECRET_KEY: The HMAC signing key for JWT tokens
    # ---------------------------------------------------------------------------
    # This key is used to sign and verify JWT tokens. If compromised, an attacker
    # can forge valid tokens for any user.
    #
    # Security requirements:
    #   - At least 256 bits (32 bytes) of cryptographic randomness
    #   - Never commit the production key to version control
    #   - Rotate periodically (support multiple valid keys during rotation)
    #   - Generate with: python -c "import secrets; print(secrets.token_hex(32))"
    #     or: openssl rand -hex 32
    #
    # Why not a simple string like "mysecret"?
    #   Short, predictable keys are vulnerable to brute-force attacks. An attacker
    #   who guesses the key can forge tokens for any user.
    # ---------------------------------------------------------------------------
    SECRET_KEY: str = os.getenv(
        "SECRET_KEY",
        # Default for development only -- generates a random key each startup.
        # This means tokens are invalidated on every restart, which is fine for dev
        # but unacceptable in production (use a persistent env var).
        secrets.token_hex(32),
    )

    # ---------------------------------------------------------------------------
    # ALGORITHM: The JWT signing algorithm
    # ---------------------------------------------------------------------------
    # HS256 (HMAC-SHA256) is a symmetric algorithm -- the same key signs and
    # verifies tokens. This is simple and fast, suitable when your API is the
    # only service verifying tokens.
    #
    # For microservice architectures, consider RS256 (RSA-SHA256), an asymmetric
    # algorithm where a private key signs and a public key verifies. This way,
    # services can verify tokens without having the signing key.
    #
    # Available algorithms in python-jose:
    #   Symmetric:  HS256, HS384, HS512
    #   Asymmetric: RS256, RS384, RS512, ES256, ES384, ES512
    #
    # WARNING: Never use "none" as an algorithm -- this disables signature
    # verification entirely, a well-known JWT attack vector.
    # ---------------------------------------------------------------------------
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")

    # ---------------------------------------------------------------------------
    # ACCESS_TOKEN_EXPIRE_MINUTES: How long access tokens remain valid
    # ---------------------------------------------------------------------------
    # Shorter = more secure (smaller window if token is stolen)
    # Longer  = better UX (fewer re-authentications)
    #
    # Recommendations:
    #   - High security (banking): 5-15 minutes
    #   - Standard (most APIs):    15-60 minutes
    #   - Low security (read-only): up to 24 hours
    #
    # We default to 30 minutes -- a reasonable balance for most APIs.
    # The refresh token mechanism (below) prevents UX degradation from
    # short access token lifetimes.
    # ---------------------------------------------------------------------------
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
    )

    # ---------------------------------------------------------------------------
    # REFRESH_TOKEN_EXPIRE_DAYS: How long refresh tokens remain valid
    # ---------------------------------------------------------------------------
    # Refresh tokens are long-lived credentials that allow obtaining new access
    # tokens without re-entering credentials. They should:
    #   - Be stored securely (httpOnly cookies, not localStorage)
    #   - Be rotated on each use (issue new refresh token, invalidate old one)
    #   - Have a reasonable maximum lifetime
    #
    # If a refresh token is compromised, the attacker can generate access tokens
    # until the refresh token expires or is revoked. This is why refresh token
    # rotation and revocation lists are important in production.
    #
    # Recommendations:
    #   - Mobile apps: 30-90 days (users expect persistent login)
    #   - Web apps:    7-30 days
    #   - High security: 1-7 days
    # ---------------------------------------------------------------------------
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(
        os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")
    )

    # ---------------------------------------------------------------------------
    # Token type identifiers (used internally to distinguish token purposes)
    # ---------------------------------------------------------------------------
    # We embed the token type in the JWT payload so that an access token cannot
    # be used as a refresh token and vice versa. This prevents token misuse
    # attacks where an attacker tries to use a refresh token as an access token.
    # ---------------------------------------------------------------------------
    ACCESS_TOKEN_TYPE: ClassVar[str] = "access"
    REFRESH_TOKEN_TYPE: ClassVar[str] = "refresh"

    # ---------------------------------------------------------------------------
    # CORS: Allowed origins for cross-origin requests
    # ---------------------------------------------------------------------------
    # In production, this should be a specific list of your frontend domains.
    # Using ["*"] allows any website to make authenticated requests to your API,
    # which is a significant security risk when combined with credentials.
    #
    # NOTE: When allow_credentials=True (needed for cookie-based auth),
    # allow_origins CANNOT be ["*"] -- FastAPI/Starlette will reject this
    # configuration. You must specify exact origins.
    # ---------------------------------------------------------------------------
    CORS_ORIGINS: list[str] = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://localhost:8000",
    ).split(",")


# ---------------------------------------------------------------------------
# Singleton instance -- import this throughout the application
# ---------------------------------------------------------------------------
# Usage:
#   from config import settings
#   secret = settings.SECRET_KEY
# ---------------------------------------------------------------------------
settings = Settings()
