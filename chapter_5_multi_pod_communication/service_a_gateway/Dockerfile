# =====================================================================
# Service A — API Gateway Dockerfile (Multi-Stage Build)
# =====================================================================
#
# Multi-stage builds reduce the final image size by separating:
#   Stage 1 (builder): Install dependencies (includes build tools)
#   Stage 2 (runtime): Copy only what's needed to run the app
#
# Why does image size matter in Kubernetes?
# - Smaller images pull faster → faster Pod startup → faster scaling
# - Less attack surface → fewer vulnerabilities
# - Lower storage costs (container registry)
#
# Image size comparison:
#   python:3.11          → ~900MB (full OS + Python)
#   python:3.11-slim     → ~150MB (minimal OS + Python)
#   python:3.11-alpine   → ~50MB  (Alpine Linux + Python)
#                                   ⚠️ Alpine can cause issues with
#                                   compiled packages (like grpcio)
#
# We use python:3.11-slim as a good balance of size and compatibility.
# =====================================================================

# ─────────────────────────────────────────────────────────────────
# Stage 1: Builder
# ─────────────────────────────────────────────────────────────────
# This stage installs all dependencies including build tools.
# The build tools are NOT copied to the final image.
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

# Set the working directory inside the container.
WORKDIR /app

# Copy only the requirements file first.
# Docker caches each layer — if requirements.txt hasn't changed,
# the pip install layer is reused (FAST rebuilds).
# This is why we copy requirements.txt BEFORE the source code.
COPY requirements.txt .

# Install Python dependencies.
# --no-cache-dir: Don't cache pip packages (smaller image).
# --user: Install to ~/.local (we'll copy this to the final stage).
RUN pip install --no-cache-dir --user -r requirements.txt

# ─────────────────────────────────────────────────────────────────
# Stage 2: Runtime
# ─────────────────────────────────────────────────────────────────
# This stage creates the final, slim image.
# Only the application code and Python packages are included.
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

# Set metadata labels (useful for image management).
LABEL maintainer="fastapi-mastery"
LABEL service="service-a-gateway"
LABEL description="API Gateway for microservices architecture"

# Create a non-root user for security.
# Running as root inside containers is a security risk because:
# - If an attacker escapes the container, they have root on the host.
# - K8s PodSecurityPolicies may require non-root containers.
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home appuser

WORKDIR /app

# Copy installed Python packages from the builder stage.
# This is the key benefit of multi-stage builds — we get the
# installed packages without the build tools (gcc, etc.).
COPY --from=builder /root/.local /home/appuser/.local

# Make sure the installed packages are in the PATH.
ENV PATH=/home/appuser/.local/bin:$PATH

# Copy the application source code.
COPY . .

# Change ownership to the non-root user.
RUN chown -R appuser:appuser /app

# Switch to the non-root user.
USER appuser

# Expose the port the application listens on.
# This is informational — it doesn't actually publish the port.
# The port is published via the K8s Service definition.
EXPOSE 8000

# Health check instruction for Docker (not used by K8s, which has its own probes).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Run the application.
# uvicorn is the ASGI server for FastAPI.
# --host 0.0.0.0: Bind to all interfaces (required in containers).
# --port 8000: Match the EXPOSE and K8s Service targetPort.
# --workers 1: Use 1 worker (K8s handles scaling via replicas).
#   In K8s, it's better to scale horizontally (more Pods) than
#   vertically (more workers per Pod) because:
#   - K8s can distribute Pods across nodes for resilience.
#   - Resource limits apply per-Pod, making sizing predictable.
#   - HPA scales based on per-Pod metrics.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
