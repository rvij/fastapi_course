"""
openapi_config.py — OpenAPI Schema & Swagger UI Customization
=============================================================

FastAPI generates an OpenAPI 3.1 schema automatically from your route
definitions.  This module shows how to customise that schema and the
Swagger UI that renders it.

What Can You Customize?
-----------------------
1. **Info block**: title, description, version, contact, license, ToS
2. **Tag metadata**: descriptions, external docs links, ordering
3. **Security schemes**: API Key, Bearer, OAuth2 declarations
4. **Vendor extensions**: ``x-`` prefixed fields for code generators
5. **Swagger UI parameters**: layout, theme, expansion, filtering
6. **Swagger UI appearance**: custom CSS for branding
"""

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from starlette.responses import HTMLResponse


# ===========================================================================
# Tag Metadata
# ===========================================================================
# Tags control how endpoints are grouped in the Swagger UI sidebar.
# Define them here with descriptions so the docs are self-documenting.
# The ORDER of this list determines the ORDER in Swagger UI.
# ===========================================================================

TAGS_METADATA = [
    {
        "name": "Items",
        "description": (
            "Manage inventory items. Supports full CRUD operations "
            "with background task notifications."
        ),
        "externalDocs": {
            "description": "Items data model reference",
            "url": "https://example.com/docs/items",
        },
    },
    {
        "name": "Users",
        "description": (
            "User account management. Demonstrates router-level "
            "dependencies and API key authentication."
        ),
    },
    {
        "name": "Health",
        "description": "Operational health and readiness checks.",
    },
]


# ===========================================================================
# Custom OpenAPI Schema Generator
# ===========================================================================


def create_custom_openapi(app: FastAPI) -> dict:
    """
    Generate a customised OpenAPI schema for the application.

    This function replaces FastAPI's default ``app.openapi()`` method.
    It is called lazily — the schema is generated on the first request
    to ``/openapi.json`` and then cached on ``app.openapi_schema``.

    Customizations applied:
    1. Rich ``info`` block with contact, license, and terms of service.
    2. Security scheme declarations (Bearer token and API key).
    3. Vendor extension (``x-api-version``) for code generators.

    Usage in main.py::

        app.openapi = lambda: create_custom_openapi(app)
    """
    # Return cached schema on subsequent calls.  This is important
    # because schema generation walks ALL routes and models, which
    # is expensive on large apps.
    if app.openapi_schema:
        return app.openapi_schema

    # Generate the base schema using FastAPI's utility function.
    # This introspects all routes, their parameters, request bodies,
    # response models, and status codes.
    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=TAGS_METADATA,
    )

    # ── Info Block Enhancements ──
    # These fields appear at the top of Swagger UI and ReDoc.
    openapi_schema["info"]["termsOfService"] = "https://example.com/terms"
    openapi_schema["info"]["contact"] = {
        "name": "API Support Team",
        "url": "https://support.example.com",
        "email": "api-support@example.com",
    }
    openapi_schema["info"]["license"] = {
        "name": "MIT License",
        "url": "https://opensource.org/licenses/MIT",
    }

    # ── Vendor Extension ──
    # Any field starting with "x-" is a vendor extension.  These are
    # ignored by Swagger UI but can be used by custom code generators,
    # API gateways, or documentation tools.
    openapi_schema["info"]["x-api-version"] = "2.0.0-beta"
    openapi_schema["info"]["x-api-audience"] = "public"

    # ── Security Schemes ──
    # Declare the security schemes your API supports.  This tells
    # Swagger UI to show an "Authorize" button and lets clients know
    # how to authenticate.
    #
    # Note: Declaring a scheme here does NOT enforce it.  Enforcement
    # happens via FastAPI dependencies (Depends(oauth2_scheme), etc.).
    openapi_schema["components"] = openapi_schema.get("components", {})
    openapi_schema["components"]["securitySchemes"] = {
        # Bearer token (JWT)
        "BearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": (
                "Enter your JWT token. Example: `eyJhbGciOiJIUzI1NiIs...`"
            ),
        },
        # API Key in header
        "ApiKeyAuth": {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": (
                "API key for service-to-service authentication. "
                "Request one from the admin portal."
            ),
        },
    }

    # ── Global Security ──
    # Apply security globally (every endpoint requires at least one).
    # Individual routes can override with their own security parameter.
    openapi_schema["security"] = [
        {"BearerAuth": []},
        {"ApiKeyAuth": []},
    ]

    # Cache the schema so we don't regenerate it on every request.
    app.openapi_schema = openapi_schema
    return app.openapi_schema


# ===========================================================================
# Custom Swagger UI HTML
# ===========================================================================

# Custom CSS to brand the Swagger UI.  In production you might load
# this from a CDN or a static file.
CUSTOM_SWAGGER_CSS = """
    .swagger-ui .topbar {
        background-color: #1a1a2e;
    }
    .swagger-ui .topbar .download-url-wrapper .select-label {
        color: #e94560;
    }
    .swagger-ui .info .title {
        color: #1a1a2e;
    }
    .swagger-ui .info .description p {
        font-size: 15px;
        line-height: 1.6;
    }
    .swagger-ui .opblock.opblock-get .opblock-summary-method {
        background: #0f3460;
    }
    .swagger-ui .opblock.opblock-post .opblock-summary-method {
        background: #16213e;
    }
    .swagger-ui .opblock.opblock-delete .opblock-summary-method {
        background: #e94560;
    }
    .swagger-ui .opblock.opblock-put .opblock-summary-method {
        background: #533483;
    }
"""


def custom_swagger_ui_html(app: FastAPI) -> None:
    """
    Replace the default ``/docs`` endpoint with a customised Swagger UI.

    This gives us full control over:
    - Swagger UI configuration parameters
    - Custom CSS injection
    - Custom JavaScript (analytics, etc.)

    Usage in main.py::

        custom_swagger_ui_html(app)

    Then visit ``/docs`` to see the customised UI.
    """

    @app.get("/docs", include_in_schema=False)
    async def custom_docs() -> HTMLResponse:
        """Serve customised Swagger UI HTML."""
        return get_swagger_ui_html(
            # Point to the OpenAPI JSON endpoint.
            openapi_url=app.openapi_url or "/openapi.json",
            title=f"{app.title} — API Docs",
            # Swagger UI init parameters.
            # Full list: https://swagger.io/docs/open-source-tools/swagger-ui/usage/configuration/
            swagger_ui_parameters={
                # "none" = collapse all tags; "list" = expand tags only;
                # "full" = expand everything.
                "docExpansion": "list",
                # Show a filter box at the top to search endpoints.
                "filter": True,
                # Persist the Authorize token across page reloads.
                "persistAuthorization": True,
                # Syntax highlighting theme.
                "syntaxHighlight.theme": "monokai",
                # Sort operations alphabetically within each tag.
                "operationsSorter": "alpha",
                # Show request duration in the UI.
                "displayRequestDuration": True,
                # Deep linking allows linking to specific operations.
                "deepLinking": True,
                # Default model rendering style.
                "defaultModelsExpandDepth": 2,
            },
            # Custom CSS for branding.
            swagger_css_url="",  # Disable default extra CSS.
        )

    # ── Inject custom CSS via a dedicated endpoint ──
    @app.get("/custom-swagger.css", include_in_schema=False)
    async def swagger_css() -> HTMLResponse:
        """Serve custom CSS for Swagger UI."""
        return HTMLResponse(content=CUSTOM_SWAGGER_CSS, media_type="text/css")
