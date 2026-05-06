# =====================================================================
# Service C — Inventory gRPC Service Dockerfile (Multi-Stage Build)
# =====================================================================
#
# This Dockerfile builds the gRPC inventory service. Key differences
# from the REST service Dockerfiles:
#
# 1. Proto compilation step: We compile .proto files during the build.
# 2. grpcio requires gcc/build tools: The builder stage includes them.
# 3. Port 50051: gRPC convention (not 8000).
# 4. No HTTP health check: gRPC has its own health checking protocol.
# =====================================================================

# ─────────────────────────────────────────────────────────────────
# Stage 1: Builder — Install dependencies and compile protos
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Install build dependencies for grpcio (requires gcc to compile C extensions).
# These are only needed during build — they won't be in the final image.
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc g++ && \
    rm -rf /var/lib/apt/lists/*

# Install Python dependencies.
COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Copy proto files and generate Python code.
# This runs protoc during the Docker build so the generated code
# is included in the image (no need to run it at container start).
COPY proto/ proto/
COPY generate_proto.sh .
RUN python -m grpc_tools.protoc \
    --proto_path=proto \
    --python_out=proto \
    --grpc_python_out=proto \
    proto/inventory.proto && \
    touch proto/__init__.py

# ─────────────────────────────────────────────────────────────────
# Stage 2: Runtime — Slim image with only what we need
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL maintainer="fastapi-mastery"
LABEL service="service-c-inventory"
LABEL description="Inventory management gRPC service"

# Create non-root user.
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home appuser

WORKDIR /app

# Copy installed Python packages from builder.
COPY --from=builder /root/.local /home/appuser/.local
ENV PATH=/home/appuser/.local/bin:$PATH

# Copy generated proto files from builder.
COPY --from=builder /app/proto/ proto/

# Copy the server source code.
COPY server.py .

# Set ownership.
RUN chown -R appuser:appuser /app

# Switch to non-root user.
USER appuser

# Expose the gRPC port (50051 is the gRPC convention).
EXPOSE 50051

# No HTTP health check here — gRPC uses its own health protocol.
# K8s will use:
#   livenessProbe:
#     grpc:
#       port: 50051

# Run the gRPC server.
# Unlike uvicorn (ASGI), gRPC servers are started directly with Python.
CMD ["python", "server.py"]
