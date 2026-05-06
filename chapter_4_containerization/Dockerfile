# =============================================================================
# MULTI-STAGE PRODUCTION DOCKERFILE
# =============================================================================
#
# This Dockerfile uses a multi-stage build to create a minimal, secure
# production image. The key insight: we need build tools (gcc, headers) to
# INSTALL Python packages, but we don't need them to RUN the application.
#
# Multi-stage build flow:
#   Stage 1 ("builder"): Install all dependencies into a virtualenv
#   Stage 2 ("production"): Copy ONLY the virtualenv and app code
#
# Result: The final image contains no compilers, no header files, no pip
# cache — just Python, our dependencies, and our code.
#
# Typical size comparison:
#   Single-stage with python:3.12:     ~900MB
#   Single-stage with python:3.12-slim: ~350MB
#   Multi-stage with python:3.12-slim:  ~150MB
# =============================================================================


# =============================================================================
# STAGE 1: Builder
# =============================================================================
# This stage installs all Python dependencies into an isolated virtualenv.
# It includes build tools (gcc, libpq-dev) that are needed to compile
# C extensions in packages like asyncpg and uvloop.
#
# This entire stage is DISCARDED after the build — nothing from here ends
# up in the final image unless explicitly COPY'd.
# =============================================================================

# Use python:3.12-slim as the base. The "slim" variant is based on Debian
# Bookworm with minimal packages installed (~150MB vs ~900MB for the full image).
# We pin the exact Python version for reproducible builds.
FROM python:3.12-slim AS builder

# Set a label for the build stage. This helps with debugging when inspecting
# intermediate images and with automated cleanup of dangling build images.
LABEL stage=builder

# Install system-level build dependencies required to compile Python packages.
#
# gcc: C compiler needed by packages with C extensions (uvloop, asyncpg)
# libpq-dev: PostgreSQL client library headers, needed to compile asyncpg
# python3-dev: Python header files needed for C extension compilation
#
# We combine apt-get update && install in a single RUN to avoid caching issues.
# If we split them, a cached "update" layer might have stale package lists,
# causing "install" to fail with "package not found" errors.
#
# --no-install-recommends: Skip optional packages, reducing layer size.
# rm -rf /var/lib/apt/lists/*: Remove apt cache to reduce layer size by ~30MB.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        gcc \
        libpq-dev \
        python3-dev \
    && rm -rf /var/lib/apt/lists/*

# Create a virtual environment. Using a venv in Docker might seem redundant
# (the container IS the isolation), but it gives us a clean, self-contained
# directory we can COPY to the production stage. Without a venv, we'd need
# to figure out exactly which files pip installed across multiple directories.
RUN python -m venv /opt/venv

# Add the virtualenv's bin directory to PATH so pip and python resolve to
# the venv versions. This is equivalent to running "source /opt/venv/bin/activate"
# but works in Dockerfiles (which don't support source).
ENV PATH="/opt/venv/bin:$PATH"

# Copy ONLY the requirements file first. This is a critical optimization:
#
# Docker caches each layer. If requirements.txt hasn't changed, Docker reuses
# the cached layer from the previous build, skipping the entire pip install.
# Since dependencies change rarely (maybe weekly), but code changes constantly
# (every commit), this saves MINUTES on every build.
#
# If we copied ALL files first (COPY . .), ANY file change would invalidate
# the cache and force a full pip install on every build.
COPY app/requirements.txt /tmp/requirements.txt

# Install Python dependencies into the virtualenv.
#
# --no-cache-dir: Don't store pip's download cache. Inside a Docker build,
#   we'll never run pip install again, so the cache is pure waste (~50MB+).
#
# --no-compile: Skip generating .pyc bytecode files. The production stage
#   will generate these on first import, or we can set PYTHONDONTWRITEBYTECODE.
#   Skipping compilation here slightly reduces the builder's layer size.
RUN pip install --no-cache-dir --no-compile -r /tmp/requirements.txt


# =============================================================================
# STAGE 2: Production
# =============================================================================
# This is the stage that becomes our final Docker image. It starts from a
# clean python:3.12-slim base (no build tools) and copies only what's needed
# to RUN the application.
# =============================================================================

# Start from a clean slim base — no gcc, no header files, no build artifacts.
FROM python:3.12-slim AS production

# Add metadata labels following OCI image spec conventions.
# These are visible via `docker inspect` and help with image management.
LABEL maintainer="FastAPI Mastery Course"
LABEL org.opencontainers.image.title="FastAPI Containerization Demo"
LABEL org.opencontainers.image.description="Production-ready FastAPI application"
LABEL org.opencontainers.image.version="1.0.0"

# Install ONLY runtime dependencies (not build dependencies).
# libpq5 is the PostgreSQL client library needed by asyncpg at RUNTIME.
# We don't need libpq-dev (headers) or gcc (compiler) — those were only
# needed to BUILD the asyncpg package.
#
# curl is included for the Docker HEALTHCHECK command below.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        libpq5 \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Create a non-root user and group for running the application.
#
# WHY THIS IS CRITICAL FOR SECURITY:
# By default, containers run as root. If an attacker exploits a vulnerability
# in your application, they get root access inside the container. With certain
# misconfigurations (privileged mode, shared namespaces), this can escalate
# to root on the HOST machine.
#
# Running as a non-root user means:
# - The process can't modify system files
# - The process can't install packages
# - The process can't access /etc/shadow or other sensitive files
# - Container escape exploits are significantly harder
#
# --system: Create a system user (no home directory, no login shell)
# --group / --ingroup: Create a matching group for proper file permissions
RUN addgroup --system appgroup && \
    adduser --system --ingroup appgroup appuser

# Copy the pre-built virtualenv from the builder stage.
# This is the magic of multi-stage builds: we get all our installed packages
# without any of the build tools that were needed to install them.
COPY --from=builder /opt/venv /opt/venv

# Set environment variables for Python and the virtualenv.
#
# PATH: Ensure the virtualenv's binaries (uvicorn, alembic) are found first.
#
# PYTHONDONTWRITEBYTECODE=1: Prevent Python from writing .pyc bytecode files.
#   In a container, these files are useless (the filesystem is ephemeral)
#   and they increase image size. Equivalent to "python -B".
#
# PYTHONUNBUFFERED=1: Force Python's stdout/stderr to be unbuffered.
#   Without this, print() and logging output is buffered and may not appear
#   in `docker logs` until the buffer is flushed. In a container, you want
#   logs to appear immediately for real-time monitoring.
#
# PYTHONFAULTHANDLER=1: Enable Python's fault handler, which prints a
#   traceback on segfaults and other fatal signals. Useful for debugging
#   crashes in production.
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1

# Set the working directory. All subsequent COPY, RUN, and CMD instructions
# will be relative to this directory. It also becomes the default directory
# when you `docker exec` into the container.
WORKDIR /app

# Copy the application code into the image.
# We copy app/ contents to /app/ (the WORKDIR).
#
# In production, code is COPIED into the image (not mounted via volume).
# This makes the image a self-contained, immutable artifact. The exact
# code that was tested in CI is the exact code that runs in production.
COPY app/ .

# Copy the startup script and make it executable.
# The startup script handles waiting for dependencies and running migrations.
COPY scripts/start.sh /start.sh
RUN chmod +x /start.sh

# Change ownership of the app directory to our non-root user.
# Without this, the files would be owned by root, and our appuser
# wouldn't be able to read them (depending on permissions).
RUN chown -R appuser:appgroup /app

# Declare the port the application listens on.
#
# EXPOSE doesn't actually publish the port — it's DOCUMENTATION.
# It tells operators and tools (like Docker Compose) which port the
# containerized application uses. The actual port mapping happens
# at runtime with -p or in docker-compose.yml.
EXPOSE 8000

# Configure Docker's built-in health check.
#
# Docker periodically runs this command inside the container and marks
# the container as "healthy" or "unhealthy" based on the exit code.
#
# --interval=30s:  Run the check every 30 seconds
# --timeout=10s:   If the check takes longer than 10s, consider it failed
# --start-period=40s: Grace period after container start. The container won't
#                     be marked unhealthy during this period, giving the app
#                     time to initialize (run migrations, warm caches, etc.)
# --retries=3:     Mark unhealthy only after 3 consecutive failures.
#                  This prevents flapping due to momentary hiccups.
#
# The check uses curl to hit our /health endpoint. If curl fails (connection
# refused, timeout, non-2xx response), the exit code is non-zero → unhealthy.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Switch to the non-root user. All subsequent instructions (and the CMD)
# run as this user. This is the last line before CMD because we want all
# file operations (COPY, RUN chown) to happen as root.
USER appuser

# Define the default command to run when the container starts.
#
# We use the exec form (JSON array) instead of the shell form (string).
# The exec form runs uvicorn directly as PID 1, which means:
# - It receives SIGTERM directly from Docker (clean shutdown)
# - No shell process wrapping it (saves memory, cleaner process tree)
# - Docker's stop timeout works correctly
#
# With the shell form (CMD "uvicorn ..."), a shell process is PID 1 and
# may not forward SIGTERM to uvicorn, causing Docker to SIGKILL after timeout.
#
# uvicorn options:
# --host 0.0.0.0:  Listen on all interfaces (required in containers)
# --port 8000:     Match the EXPOSE declaration
# --workers 1:     Single worker (scale horizontally via container replicas)
# --proxy-headers: Trust X-Forwarded-* headers from reverse proxies
# --forwarded-allow-ips='*': Accept forwarded headers from any IP
#                            (safe because the container network is trusted)
CMD ["/start.sh"]
