# =====================================================================
# Service B — Order Service Dockerfile (Multi-Stage Build)
# =====================================================================
#
# This is a simpler Dockerfile than Service A because:
# - No gRPC dependencies (no compiled C extensions)
# - Fewer Python packages
# - Faster build times
#
# The multi-stage pattern is the same:
#   Stage 1 (builder): Install pip packages
#   Stage 2 (runtime): Copy only the installed packages and source code
# =====================================================================

# ─────────────────────────────────────────────────────────────────
# Stage 1: Builder
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Install dependencies first (cached layer).
COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# ─────────────────────────────────────────────────────────────────
# Stage 2: Runtime
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL maintainer="fastapi-mastery"
LABEL service="service-b-orders"
LABEL description="Order management microservice"

# Create non-root user (K8s security best practice).
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home appuser

WORKDIR /app

# Copy Python packages from builder.
COPY --from=builder /root/.local /home/appuser/.local
ENV PATH=/home/appuser/.local/bin:$PATH

# Copy application source.
COPY . .

# Set ownership.
RUN chown -R appuser:appuser /app

# Switch to non-root user.
USER appuser

# Expose the application port.
EXPOSE 8000

# Health check for Docker (K8s uses its own probes).
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Run the application.
# Single worker — K8s handles scaling via Deployment replicas.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
