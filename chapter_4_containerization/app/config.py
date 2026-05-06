"""
Configuration Management for Containerized Applications
=========================================================

This module demonstrates the 12-Factor App methodology for configuration:
https://12factor.net/config

The core principle: Store configuration in the ENVIRONMENT, not in code.

Why this matters for containers:
1. The SAME Docker image should run in dev, staging, and production.
   The only difference is the environment variables injected at runtime.

2. Secrets (database passwords, API keys) must NEVER be baked into images.
   Images are stored in registries and can be inspected. Environment variables
   are injected at runtime and never persisted in the image layers.

3. Configuration changes don't require rebuilding images. Change an env var,
   restart the container — instant configuration update.

How configuration flows in Docker:
  - docker-compose.yml: `environment:` section or `env_file:` directive
  - docker run: `-e DATABASE_URL=...` flag
  - Kubernetes: ConfigMaps and Secrets mounted as env vars
  - AWS ECS: Task definition environment variables
  - All of these end up as os.environ inside the container

We use pydantic-settings to:
  - Define all configuration with type hints
  - Provide sensible defaults for local development
  - Validate configuration at startup (fail fast if misconfigured)
  - Automatically read from environment variables
"""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.

    Pydantic Settings automatically reads environment variables matching
    the field names (case-insensitive). For example, the field `DATABASE_URL`
    is populated from the `DATABASE_URL` environment variable.

    Default values are provided for local development convenience. In production,
    these MUST be overridden via environment variables — especially secrets like
    database credentials.
    """

    # -----------------------------------------------------------------------
    # Database Configuration
    # -----------------------------------------------------------------------
    # The async connection string for PostgreSQL via asyncpg.
    #
    # Format: postgresql+asyncpg://user:password@host:port/dbname
    #
    # In Docker Compose, the host is the service name ("db"), not "localhost".
    # Docker's internal DNS resolves service names to container IPs.
    #
    # Default points to the Docker Compose PostgreSQL service defined in
    # docker-compose.yml. If running outside Docker, override this.
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@db:5432/fastapi_demo"

    # -----------------------------------------------------------------------
    # Redis Configuration
    # -----------------------------------------------------------------------
    # Redis connection URL. Like the database, the host "redis" refers to the
    # Docker Compose service name.
    #
    # Format: redis://[:password@]host:port/db_number
    REDIS_URL: str = "redis://redis:6379/0"

    # -----------------------------------------------------------------------
    # Application Environment
    # -----------------------------------------------------------------------
    # Controls behavior like:
    # - Whether to show Swagger docs (disabled in production for security)
    # - Log verbosity
    # - Whether to run database migrations automatically
    # - Debug mode features
    #
    # Valid values: "development", "staging", "production"
    APP_ENV: str = "development"

    # -----------------------------------------------------------------------
    # Logging
    # -----------------------------------------------------------------------
    # Python logging level. In development, use "DEBUG" for maximum visibility.
    # In production, use "WARNING" or "ERROR" to reduce log volume and cost.
    #
    # Valid values: "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
    LOG_LEVEL: str = "INFO"

    # -----------------------------------------------------------------------
    # Server Configuration
    # -----------------------------------------------------------------------
    # These are used by the startup script (scripts/start.sh) to configure
    # uvicorn. Keeping them as env vars means you can tune performance without
    # rebuilding the Docker image.

    # Host to bind to. "0.0.0.0" means "all interfaces", which is required
    # inside a container — binding to "127.0.0.1" would make the app
    # unreachable from outside the container.
    HOST: str = "0.0.0.0"

    # Port to listen on. Must match the EXPOSE directive in the Dockerfile
    # and the port mapping in docker-compose.yml.
    PORT: int = 8000

    # Number of uvicorn worker processes. In production, set this to
    # (2 * CPU_CORES) + 1 for optimal throughput. In development, use 1
    # to avoid issues with hot-reload and debuggers.
    WORKERS: int = 1

    # -----------------------------------------------------------------------
    # Application Settings
    # -----------------------------------------------------------------------
    # Application name shown in API docs and health check responses.
    APP_NAME: str = "FastAPI Containerization Demo"

    # Enable/disable debug mode. NEVER enable in production — it exposes
    # stack traces, allows arbitrary code execution in some frameworks,
    # and disables security features.
    DEBUG: bool = False

    # -----------------------------------------------------------------------
    # Pydantic Settings Configuration
    # -----------------------------------------------------------------------
    model_config = {
        # Read from a .env file if it exists. This is convenient for local
        # development outside of Docker. Inside Docker, env vars from
        # docker-compose.yml or `docker run -e` take precedence.
        "env_file": ".env",

        # Environment variables take precedence over .env file values.
        # This ensures that Docker/Kubernetes injected vars always win.
        "env_file_encoding": "utf-8",

        # Allow extra fields without raising validation errors.
        # This is useful when other services set env vars that our app
        # doesn't use (e.g., KUBERNETES_SERVICE_HOST).
        "extra": "ignore",
    }


# ---------------------------------------------------------------------------
# Singleton Settings Instance
# ---------------------------------------------------------------------------
# Create a single instance that's imported throughout the application.
# Pydantic validates all settings at import time, so misconfiguration
# causes an immediate, clear error rather than a runtime crash later.
#
# Usage in other modules:
#   from config import settings
#   print(settings.DATABASE_URL)
# ---------------------------------------------------------------------------

settings = Settings()
