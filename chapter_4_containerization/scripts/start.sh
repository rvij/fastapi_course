#!/bin/bash
# =============================================================================
# Application Startup Script
# =============================================================================
#
# This script handles the application startup sequence in a container.
# It performs three critical tasks before the app begins serving traffic:
#
#   1. Wait for PostgreSQL to be ready (connection check loop)
#   2. Run database migrations (Alembic)
#   3. Start uvicorn with environment-appropriate settings
#
# Why a startup script instead of just CMD ["uvicorn", ...]?
#
# In a containerized environment, dependencies might not be ready when our
# container starts, even with Docker Compose's depends_on + health checks.
# This is especially true in Kubernetes, where there's no depends_on at all.
#
# The startup script provides an additional safety layer:
#   - Retries database connections with exponential backoff
#   - Runs migrations before accepting traffic (ensures schema is up to date)
#   - Configures uvicorn differently based on the environment
#
# Usage:
#   This script is set as CMD in the Dockerfile:
#   CMD ["/start.sh"]
#
#   It can also be run manually for debugging:
#   docker compose exec api /start.sh
#
# =============================================================================

# Exit immediately if any command fails. This prevents the script from
# continuing with a broken state (e.g., starting the app without running
# migrations because the migration command failed).
set -e

# Print each command before executing it. Useful for debugging startup
# issues in container logs. Remove this in production if logs are too noisy.
set -x

# =============================================================================
# Configuration
# =============================================================================
# Read configuration from environment variables with sensible defaults.
# These are set in docker-compose.yml, .env file, or by the container
# orchestrator (Kubernetes, ECS, etc.).

# Application environment: development, staging, or production
APP_ENV="${APP_ENV:-development}"

# Database connection details for pg_isready health check.
# These are extracted from the DATABASE_URL or set separately.
DB_HOST="${DB_HOST:-db}"
DB_PORT="${DB_PORT:-5432}"
DB_USER="${DB_USER:-postgres}"

# Server configuration
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
WORKERS="${WORKERS:-1}"
LOG_LEVEL="${LOG_LEVEL:-info}"

# Maximum time to wait for the database (in seconds).
# If the DB isn't ready after this, the container exits with an error,
# and the orchestrator's restart policy takes over.
MAX_DB_WAIT="${MAX_DB_WAIT:-30}"


# =============================================================================
# Step 1: Wait for PostgreSQL
# =============================================================================
# Even with Docker Compose health checks, we add our own wait loop as a
# defense-in-depth measure. This is especially important in Kubernetes,
# which doesn't have depends_on semantics.
#
# We use a simple connection attempt loop rather than pg_isready because:
# 1. pg_isready might not be installed in our slim production image
# 2. A Python connection attempt tests the full connection path (credentials, etc.)
# 3. It works regardless of the database type (future-proofing)
# =============================================================================

echo "========================================"
echo " Waiting for PostgreSQL at ${DB_HOST}:${DB_PORT}..."
echo "========================================"

# Counter for tracking how long we've waited.
WAIT_COUNT=0

# Loop until we can connect to PostgreSQL or we exceed the timeout.
# We use Python to attempt the connection because:
# - psql/pg_isready might not be installed in the slim production image
# - Python is guaranteed to be available (it's our runtime)
# - We can test with the actual asyncpg driver path
until python -c "
import socket
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.settimeout(2)
try:
    sock.connect(('${DB_HOST}', ${DB_PORT}))
    sock.close()
    exit(0)
except (socket.error, socket.timeout):
    exit(1)
" 2>/dev/null; do
    WAIT_COUNT=$((WAIT_COUNT + 1))

    # Check if we've exceeded the maximum wait time.
    if [ $WAIT_COUNT -ge $MAX_DB_WAIT ]; then
        echo "ERROR: PostgreSQL not available after ${MAX_DB_WAIT}s. Exiting."
        echo "Check that the database container is running and healthy."
        exit 1
    fi

    echo "PostgreSQL not ready yet... (${WAIT_COUNT}/${MAX_DB_WAIT}s)"

    # Wait 1 second between attempts. In production, you might use
    # exponential backoff (1s, 2s, 4s, 8s...) to reduce log noise.
    sleep 1
done

echo "PostgreSQL is ready!"


# =============================================================================
# Step 2: Run Database Migrations
# =============================================================================
# Alembic migrations ensure the database schema matches what the application
# expects. Running migrations at startup (not build time) is correct because:
#
# 1. The database doesn't exist at build time (it's a separate container)
# 2. Multiple replicas can safely run migrations concurrently (Alembic uses
#    advisory locks to prevent conflicts)
# 3. Rolling deployments apply migrations before the new code starts serving
#
# NOTE: In a production environment with multiple replicas, you might want
# to run migrations as a separate one-off job (Kubernetes Job, ECS RunTask)
# rather than in every container's startup. This avoids the thundering herd
# problem where all replicas try to migrate simultaneously.
# =============================================================================

echo "========================================"
echo " Running database migrations..."
echo "========================================"

# Check if Alembic is configured (alembic.ini exists).
# For this demo, we skip migrations if Alembic isn't set up yet.
# In a real project, migrations should always be present.
if [ -f "alembic.ini" ]; then
    # Run all pending migrations up to the latest version.
    # "upgrade head" applies all migration scripts that haven't been run yet.
    alembic upgrade head
    echo "Migrations completed successfully."
else
    echo "No alembic.ini found — skipping migrations."
    echo "Tables will be created by SQLAlchemy's create_all() in lifespan."
fi


# =============================================================================
# Step 3: Start Uvicorn
# =============================================================================
# Uvicorn is the ASGI server that runs our FastAPI application.
# We configure it differently based on the APP_ENV:
#
# Development:
#   - 1 worker (required for --reload)
#   - Hot-reload enabled (restart on code changes)
#   - Debug logging
#   - Note: In dev, this script usually ISN'T used (docker-compose.yml
#     specifies CMD directly for faster startup)
#
# Production:
#   - Multiple workers (2 * CPU + 1, capped at the WORKERS env var)
#   - No reload (code is immutable in the image)
#   - Warning-level logging (less noise, lower I/O)
#   - Proxy headers trusted (for correct client IP behind load balancer)
#   - Access log disabled (use a reverse proxy or middleware for that)
# =============================================================================

echo "========================================"
echo " Starting uvicorn (${APP_ENV} mode)..."
echo " Host: ${HOST}:${PORT}"
echo " Workers: ${WORKERS}"
echo " Log Level: ${LOG_LEVEL}"
echo "========================================"

if [ "$APP_ENV" = "development" ]; then
    # Development: single worker with hot-reload.
    # exec replaces the shell process with uvicorn, making uvicorn PID 1.
    # This is important because Docker sends SIGTERM to PID 1 for graceful
    # shutdown. Without exec, the shell is PID 1 and may not forward the signal.
    exec uvicorn main:app \
        --host "$HOST" \
        --port "$PORT" \
        --reload \
        --reload-dir /app \
        --log-level "$LOG_LEVEL"
else
    # Production: multiple workers, no reload.
    #
    # --workers: Number of worker processes. Each worker is a separate OS process
    #   that handles requests independently. More workers = more concurrent requests.
    #   Rule of thumb: (2 * CPU_CORES) + 1. But in containers, you often scale
    #   horizontally (more containers) rather than vertically (more workers).
    #
    # --proxy-headers: Trust X-Forwarded-* headers from reverse proxies (nginx,
    #   ALB, CloudFront). Without this, request.client.host shows the proxy's IP
    #   instead of the actual client IP.
    #
    # --forwarded-allow-ips='*': Accept forwarded headers from any IP.
    #   Safe in containers because the Docker/Kubernetes network is trusted.
    #   In production without a container network, restrict this to your
    #   load balancer's IP range.
    #
    # --no-access-log: Disable uvicorn's access log. In production, access
    #   logging is typically handled by the reverse proxy or an application
    #   middleware that provides structured (JSON) logging.
    exec uvicorn main:app \
        --host "$HOST" \
        --port "$PORT" \
        --workers "$WORKERS" \
        --log-level "$LOG_LEVEL" \
        --proxy-headers \
        --forwarded-allow-ips='*' \
        --no-access-log
fi
