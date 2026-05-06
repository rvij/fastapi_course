# Chapter 3: Security and Authentication

## Overview

This chapter covers everything you need to implement production-grade authentication
and authorization in FastAPI. We'll build a complete auth system from scratch, covering
OAuth2, JWT tokens, password hashing, and Role-Based Access Control (RBAC).

By the end of this chapter, you'll understand:
- How OAuth2 password flow works end-to-end
- What JWT tokens are and how they secure your API
- Why proper password hashing matters (and why MD5/SHA are dangerous)
- How to implement Role-Based Access Control
- Security best practices for production deployments

---

## 1. OAuth2 Password Flow Explained

### What is OAuth2?

OAuth2 is an **authorization framework** (not a protocol) that defines how applications
can obtain limited access to user accounts. It works by delegating authentication to
the service that hosts the user account and authorizing third-party applications to
access it.

### The Password Flow (Resource Owner Password Credentials)

The password flow is the simplest OAuth2 flow, suitable for **first-party applications**
(where the user trusts the app with their credentials directly).

```
┌──────────┐                                  ┌──────────────┐
│          │  1. POST /auth/login              │              │
│          │  username=alice&password=secret    │              │
│  Client  │ ──────────────────────────────>   │   FastAPI    │
│  (App)   │                                   │   Server     │
│          │  2. { access_token, refresh_token }│              │
│          │ <──────────────────────────────    │              │
│          │                                   │              │
│          │  3. GET /api/resource              │              │
│          │  Authorization: Bearer <token>     │              │
│          │ ──────────────────────────────>   │              │
│          │                                   │              │
│          │  4. { protected_data }             │              │
│          │ <──────────────────────────────    │              │
└──────────┘                                  └──────────────┘
```

**Step-by-step:**

1. The client sends the user's username and password to the `/auth/login` endpoint
   using `application/x-www-form-urlencoded` content type (OAuth2 spec requirement).

2. The server verifies credentials, then returns an access token (short-lived) and
   optionally a refresh token (long-lived).

3. The client includes the access token in the `Authorization` header for subsequent
   requests: `Authorization: Bearer <access_token>`.

4. The server validates the token on each request and returns protected data.

### Why Password Flow?

| Flow | Use Case | Our Use? |
|------|----------|----------|
| Password (ROPC) | First-party apps, mobile apps | Yes |
| Authorization Code | Third-party web apps | No |
| Client Credentials | Service-to-service | No |
| Implicit | Legacy SPAs (deprecated) | No |

> **Warning:** The password flow should only be used when the client is highly trusted
> (e.g., your own mobile app or SPA). For third-party apps, use Authorization Code flow
> with PKCE.

### FastAPI's OAuth2 Support

FastAPI provides `OAuth2PasswordBearer` and `OAuth2PasswordRequestForm` utilities that:
- Automatically add security schemes to OpenAPI docs
- Parse the `Authorization: Bearer <token>` header
- Parse form data for username/password login
- Generate the interactive "Authorize" button in Swagger UI

---

## 2. JWT Tokens: Structure, Claims, and Expiration

### What is a JWT?

A JSON Web Token (JWT, pronounced "jot") is a compact, URL-safe way to represent
claims between two parties. It's a self-contained token that carries all the
information needed to verify a user's identity.

### JWT Structure: `header.payload.signature`

A JWT consists of three Base64URL-encoded parts separated by dots:

```
eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.    <-- Header
eyJzdWIiOiJhbGljZSIsInJvbGVzIjpbInVzZXIi  <-- Payload
XX5afET5XFee1J_gEb0U2gKSAOJuN6vLSO4Nk8w   <-- Signature
```

#### Header
```json
{
  "alg": "HS256",   // Signing algorithm (HMAC-SHA256)
  "typ": "JWT"      // Token type
}
```

#### Payload (Claims)
```json
{
  "sub": "alice",           // Subject (who the token is about)
  "roles": ["user"],        // Custom claim (user roles)
  "exp": 1700000000,        // Expiration time (Unix timestamp)
  "iat": 1699996400,        // Issued at
  "jti": "unique-id-here"   // JWT ID (for revocation tracking)
}
```

#### Signature
```
HMACSHA256(
  base64UrlEncode(header) + "." + base64UrlEncode(payload),
  secret_key
)
```

### Standard Claims (Registered Claims)

| Claim | Name | Purpose |
|-------|------|---------|
| `sub` | Subject | Who the token identifies |
| `exp` | Expiration | When the token expires (Unix timestamp) |
| `iat` | Issued At | When the token was created |
| `nbf` | Not Before | Token is not valid before this time |
| `iss` | Issuer | Who issued the token |
| `aud` | Audience | Who the token is intended for |
| `jti` | JWT ID | Unique identifier for the token |

### Why JWTs?

1. **Stateless**: The server doesn't need to store session data. The token itself
   contains everything needed for validation.

2. **Scalable**: Any server with the secret key can validate tokens. No shared
   session store needed across multiple servers.

3. **Self-contained**: Reduces database lookups. User info and permissions travel
   with the request.

4. **Tamper-proof**: The signature ensures the payload hasn't been modified.

### JWT Security Considerations

- **Never store sensitive data in the payload** - it's Base64-encoded, not encrypted.
  Anyone can decode and read it.
- **Always validate expiration** - expired tokens must be rejected.
- **Use strong secret keys** - at least 256 bits of entropy.
- **Prefer asymmetric algorithms (RS256) in production** - allows verification
  without sharing the signing key.

---

## 3. Password Hashing with bcrypt

### Why Not MD5 or SHA?

| Algorithm | Time to Hash | Brute Force 8-char Password |
|-----------|-------------|----------------------------|
| MD5 | ~1 microsecond | Minutes |
| SHA-256 | ~1 microsecond | Minutes |
| bcrypt (cost=12) | ~250 milliseconds | Centuries |

**MD5 and SHA are designed to be fast.** This is a feature for checksums but a
catastrophic flaw for password storage. An attacker with a GPU can compute billions
of MD5 hashes per second.

### How bcrypt Works

bcrypt is a **purposefully slow** hashing algorithm designed for passwords:

1. **Salt generation**: A random 128-bit salt is generated and embedded in the hash.
   This prevents rainbow table attacks.

2. **Cost factor**: The "work factor" (default: 12) determines how many iterations
   are performed. Each increment doubles the computation time.

3. **Key derivation**: The password and salt are processed through the Blowfish cipher
   multiple times (2^cost iterations).

```
$2b$12$LJ3m4ys3Lk0TSwMvZK0Q3eG8PdFMxOqPxOjGH4k5MBJxEwQ1kJYa
 │  │  │                    │
 │  │  │                    └── Hash output (31 chars)
 │  │  └── Salt (22 chars, Base64)
 │  └── Cost factor (12 = 2^12 = 4096 iterations)
 └── Algorithm identifier (2b = bcrypt)
```

### Key Properties

- **Adaptive**: Increase the cost factor as hardware gets faster.
- **Salted**: Each hash includes a unique salt, so identical passwords produce
  different hashes.
- **Slow by design**: Makes brute-force attacks computationally infeasible.

### In Our Code

```python
from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Hashing a password (includes automatic salt generation)
hashed = pwd_context.hash("mysecretpassword")

# Verifying a password against a hash
is_valid = pwd_context.verify("mysecretpassword", hashed)  # True
```

---

## 4. Access Tokens vs Refresh Tokens

### The Two-Token Strategy

| Property | Access Token | Refresh Token |
|----------|-------------|---------------|
| Lifetime | Short (15-60 min) | Long (7-30 days) |
| Contains | User identity + permissions | Minimal data |
| Sent with | Every API request | Only to /auth/refresh |
| Stored | Memory (preferred) | HttpOnly cookie or secure storage |
| Revocable | Not easily (stateless) | Yes (server-side tracking) |

### Why Two Tokens?

**Problem**: If an access token is stolen, the attacker has access until it expires.
Short expiration limits damage but forces frequent re-authentication.

**Solution**: Use short-lived access tokens (15 min) paired with long-lived refresh
tokens (7 days). When the access token expires, the client silently obtains a new one
using the refresh token -- no user interaction needed.

```
┌──────────┐                              ┌──────────────┐
│  Client  │                              │   Server     │
│          │  1. Login (username/password) │              │
│          │ ─────────────────────────>    │              │
│          │  access_token + refresh_token │              │
│          │ <─────────────────────────    │              │
│          │                              │              │
│          │  2. API call (access_token)   │              │
│          │ ─────────────────────────>    │              │
│          │  200 OK                       │              │
│          │ <─────────────────────────    │              │
│          │                              │              │
│          │  3. API call (expired token)  │              │
│          │ ─────────────────────────>    │              │
│          │  401 Unauthorized             │              │
│          │ <─────────────────────────    │              │
│          │                              │              │
│          │  4. Refresh (refresh_token)   │              │
│          │ ─────────────────────────>    │              │
│          │  new access_token             │              │
│          │ <─────────────────────────    │              │
└──────────┘                              └──────────────┘
```

### Refresh Token Rotation

For enhanced security, implement **refresh token rotation**: each time a refresh token
is used, issue a new refresh token and invalidate the old one. If a stolen refresh
token is used after the legitimate user has already refreshed, you know the token was
compromised and can invalidate the entire family.

---

## 5. Role-Based Access Control (RBAC) Patterns

### What is RBAC?

RBAC restricts system access based on the roles assigned to users. Instead of assigning
permissions directly to users, you assign roles, and roles carry permissions.

```
User ──> Roles ──> Permissions ──> Resources
```

### Our Role Hierarchy

```
ADMIN    ──> Full system access (user management, configuration)
MANAGER  ──> Read/write access to business data, view reports
USER     ──> Standard read/write access to own data
VIEWER   ──> Read-only access
```

### Implementation Patterns

#### Pattern 1: Role Checking Dependency
```python
class RoleChecker:
    def __init__(self, required_roles: list[Role]):
        self.required_roles = required_roles

    def __call__(self, user: User = Depends(get_current_active_user)):
        if not any(role in user.roles for role in self.required_roles):
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

# Usage in routes
@router.get("/admin/users", dependencies=[Depends(RoleChecker([Role.ADMIN]))])
```

#### Pattern 2: Permission-Based (Fine-Grained)
```python
ROLE_PERMISSIONS = {
    Role.ADMIN: {Permission.READ, Permission.WRITE, Permission.DELETE, Permission.MANAGE_USERS},
    Role.MANAGER: {Permission.READ, Permission.WRITE},
    Role.USER: {Permission.READ, Permission.WRITE},
    Role.VIEWER: {Permission.READ},
}
```

### Best Practices

- **Principle of Least Privilege**: Assign the minimum roles needed.
- **Role hierarchy**: Higher roles should inherit lower role permissions.
- **Separation of duties**: Critical operations should require multiple roles.
- **Audit logging**: Log all role changes and privileged access.

---

## 6. Security Best Practices

### Token Security

- **Short expiration**: Access tokens should expire in 15-60 minutes.
- **Secure storage**: Never store tokens in localStorage (XSS vulnerable).
  Use httpOnly cookies or in-memory storage.
- **Token rotation**: Rotate refresh tokens on each use.

### Secret Key Management

- **Never hardcode secrets**: Use environment variables or a secrets manager.
- **Key rotation**: Regularly rotate your JWT signing keys. Support multiple valid
  keys during rotation periods.
- **Entropy**: Use at least 256 bits of randomness:
  ```bash
  openssl rand -hex 32
  ```

### HTTPS

- **Always use HTTPS in production**: Tokens sent over HTTP can be intercepted.
- **HSTS headers**: Tell browsers to only use HTTPS.
- **Secure cookies**: Set `Secure` and `SameSite` flags on cookie-based tokens.

### Password Policies

- **Minimum length**: Enforce at least 8 characters (NIST recommends allowing up to 64).
- **No composition rules**: NIST no longer recommends requiring special characters.
- **Breached password checking**: Check passwords against known breach databases.
- **Rate limiting**: Limit login attempts to prevent brute force.

### CORS Configuration

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://yourdomain.com"],  # Never use ["*"] in production
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization"],
)
```

---

## 7. How FastAPI's Security Utilities Work Under the Hood

### OAuth2PasswordBearer

```python
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")
```

This does three things:

1. **OpenAPI Schema**: Registers a security scheme in the OpenAPI spec, which powers
   the "Authorize" button in Swagger UI.

2. **Header Parsing**: When used as a dependency, it extracts the token from the
   `Authorization: Bearer <token>` header.

3. **Auto 401**: If no Authorization header is present, it automatically returns a
   `401 Unauthorized` response with `WWW-Authenticate: Bearer` header.

Under the hood, it's a callable class:
```python
class OAuth2PasswordBearer(OAuth2):
    async def __call__(self, request: Request) -> str:
        authorization = request.headers.get("Authorization")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, ...)
        return authorization.split(" ")[1]  # Return just the token
```

### OAuth2PasswordRequestForm

```python
@router.post("/login")
async def login(form_data: OAuth2PasswordRequestForm = Depends()):
    ...
```

This parses the OAuth2 spec-required form fields:
- `username` (required)
- `password` (required)
- `scope` (optional, space-separated string)
- `grant_type` (optional, must be "password" if provided)

### Dependency Injection Chain

```
Request
  │
  ▼
OAuth2PasswordBearer ──> extracts token from header
  │
  ▼
get_current_user() ──> decodes JWT, loads user from DB
  │
  ▼
get_current_active_user() ──> checks user is not disabled
  │
  ▼
RoleChecker() ──> verifies user has required roles
  │
  ▼
Route Handler ──> processes the request
```

Each dependency in the chain can independently raise HTTPException to short-circuit
the request.

---

## Running This Chapter

```bash
# Install dependencies
pip install -r requirements.txt

# Run the server
uvicorn main:app --reload

# Visit the interactive docs
open http://localhost:8000/docs

# Run tests
pytest tests/ -v
```

## Try the Auth Flow

1. **Register**: POST `/auth/register` with username, email, password
2. **Login**: POST `/auth/login` with username and password (form data)
3. **Use token**: Copy the access_token, click "Authorize" in Swagger UI, paste it
4. **Access protected routes**: GET `/auth/me`, GET `/admin/dashboard`
5. **Refresh**: POST `/auth/refresh` when access token expires
