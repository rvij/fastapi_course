# Chapter 4: Containerizing FastAPI Applications with Docker

## Table of Contents

1. [Why Containerize?](#why-containerize)
2. [Docker Fundamentals](#docker-fundamentals)
3. [Multi-Stage Builds](#multi-stage-builds)
4. [Dockerignore Best Practices](#dockerignore-best-practices)
5. [Docker Compose for Local Development](#docker-compose-for-local-development)
6. [Volumes and Hot-Reloading](#volumes-and-hot-reloading)
7. [Environment Variables and Secrets](#environment-variables-and-secrets)
8. [Networking in Docker Compose](#networking-in-docker-compose)
9. [Health Checks](#health-checks)
10. [Production vs Development Patterns](#production-vs-development-patterns)
11. [Common Pitfalls](#common-pitfalls)
12. [Hands-On: Running the Project](#hands-on-running-the-project)

---

## Why Containerize?

### The "Works on My Machine" Problem

Every developer has heard (or said) it: *"But it works on my machine!"* Containerization
eliminates this entire class of problems by packaging your application with its complete
runtime environment.

### Three Pillars of Containerization

#### 1. Consistency
Without containers, your application depends on the host system's Python version, installed
system libraries, OS-level configurations, and more. A container bundles ALL of these
dependencies into a single, reproducible artifact.

```
Without containers:
  Developer A: Python 3.12, libpq 15, Ubuntu 22.04
  Developer B: Python 3.11, libpq 14, macOS 14
  CI/CD:       Python 3.12, libpq 16, Debian 12
  Production:  Python 3.10, libpq 15, Amazon Linux 2

With containers:
  Everyone: python:3.12-slim (Debian Bookworm), identical libraries
```

#### 2. Isolation
Containers run in isolated namespaces. Your FastAPI app can't accidentally interfere with
another service's dependencies, and vice versa. Each container gets its own:
- Filesystem (no conflicting Python packages)
- Network stack (no port conflicts during development)
- Process space (clean separation of concerns)

#### 3. Portability
A Docker image built on a MacBook runs identically on:
- A colleague's Windows laptop
- A GitHub Actions CI runner
- An AWS ECS cluster
- A Kubernetes pod on GCP

The image IS the deployment artifact. What you test is what you ship.

---

## Docker Fundamentals

### Images vs Containers

Think of it like object-oriented programming:
- **Image** = Class definition (immutable blueprint)
- **Container** = Instance (running process created from an image)

You can create many containers from one image, each running independently.

### Layers and Caching

Every instruction in a Dockerfile creates a **layer**. Docker caches these layers and
only rebuilds from the point where something changed.

```dockerfile
# Layer 1: Base image (cached after first pull)
FROM python:3.12-slim

# Layer 2: System deps (cached until this line changes)
RUN apt-get update && apt-get install -y libpq-dev

# Layer 3: Python deps (cached until requirements.txt changes)
COPY requirements.txt .
RUN pip install -r requirements.txt

# Layer 4: App code (rebuilt on every code change)
COPY . .
```

**Critical insight**: Order your Dockerfile from least-frequently-changed to
most-frequently-changed. Dependencies change rarely; application code changes constantly.
If you copy your code BEFORE installing dependencies, Docker must reinstall all packages
on every single code change.

### The Build Context

When you run `docker build .`, Docker sends the current directory (the **build context**)
to the Docker daemon. This is why `.dockerignore` matters — without it, Docker sends
your entire directory tree, including `.git/`, `node_modules/`, `__pycache__/`, and
other irrelevant files.

---

## Multi-Stage Builds

### The Problem: Fat Images

A naive Dockerfile might produce an image with:
- C compilers (gcc, g++) needed to build Python packages
- Header files for PostgreSQL, OpenSSL
- pip's download cache
- Build artifacts and intermediate files

These bloat your image from ~150MB to 800MB+, increasing:
- Pull times in CI/CD
- Network transfer costs
- Container startup time
- Attack surface (more binaries = more potential vulnerabilities)

### The Solution: Multi-Stage Builds

```dockerfile
# Stage 1: "builder" — has all the build tools
FROM python:3.12-slim AS builder
RUN apt-get update && apt-get install -y gcc libpq-dev
RUN pip install --no-cache-dir -r requirements.txt

# Stage 2: "production" — only the runtime
FROM python:3.12-slim
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY . /app
```

The final image only contains Stage 2. The builder stage is discarded. Result: a slim
image with only what's needed to RUN (not build) your application.

### Our Approach: Virtual Environment in Multi-Stage

We take this a step further by installing into a **virtualenv** in the builder stage,
then copying the entire virtualenv directory. This is cleaner than copying site-packages
because it preserves scripts (like `uvicorn`, `alembic`) and avoids path conflicts.

---

## Dockerignore Best Practices

The `.dockerignore` file prevents unnecessary files from being sent to the Docker daemon
during builds. Think of it as `.gitignore` for Docker.

**Why it matters:**
1. **Build speed**: Fewer files to send = faster builds
2. **Image size**: Files in the build context can accidentally end up in images
3. **Security**: Prevents `.env` files with secrets from being baked into images
4. **Cache invalidation**: Changes to ignored files won't bust Docker's layer cache

See our annotated `.dockerignore` file for specific patterns and explanations.

---

## Docker Compose for Local Development

### Why Docker Compose?

Your FastAPI app doesn't run in isolation. It needs:
- PostgreSQL for data persistence
- Redis for caching
- Maybe a message broker, search engine, etc.

Docker Compose lets you define ALL of these services in a single YAML file and start
them with one command: `docker compose up`.

### Service Dependencies

```yaml
services:
  api:
    depends_on:
      db:
        condition: service_healthy  # Wait for DB health check to pass
      redis:
        condition: service_healthy  # Wait for Redis health check to pass
```

**Important**: `depends_on` without a condition only waits for the container to START,
not for the service inside to be READY. Always use health check conditions.

---

## Volumes and Hot-Reloading

### The Development Workflow Problem

Without volumes, you'd need to rebuild the Docker image on every code change:
```bash
# Painful workflow:
edit code → docker build → docker run → test → repeat
```

### Bind Mounts for Development

```yaml
volumes:
  - ./app:/app  # Mount local code into the container
```

With this bind mount, changes to files in `./app` on your host are immediately visible
inside the container. Combined with uvicorn's `--reload` flag, your server automatically
restarts when files change.

### Named Volumes for Data Persistence

```yaml
volumes:
  postgres_data:  # Named volume — persists across container restarts
```

Named volumes are managed by Docker and persist even when containers are destroyed.
Use them for database data, Redis data, and other state that should survive restarts.

**Never use bind mounts for database data in production** — named volumes have better
performance and are managed by the Docker storage driver.

---

## Environment Variables and Secrets

### The Configuration Hierarchy

1. **Defaults in code** (config.py) — sensible development defaults
2. **.env file** (docker-compose) — local development overrides
3. **Environment variables** (deployment) — production configuration
4. **Secret managers** (production) — sensitive values like DB passwords

### Best Practices

```yaml
# docker-compose.yml
services:
  api:
    environment:
      - APP_ENV=development        # Hardcoded in compose
      - DATABASE_URL               # Passed through from host
    env_file:
      - .env                       # Loaded from file
```

**Never bake secrets into Docker images.** Images are stored in registries and can be
inspected by anyone with access. Always inject secrets at runtime via environment
variables or mounted secret files.

### The .env.example Pattern

Commit a `.env.example` file with all required variables (but no real values) to your
repository. Add `.env` to `.gitignore` and `.dockerignore`. New developers copy the
example and fill in their local values.

---

## Networking in Docker Compose

### Default Network Behavior

Docker Compose automatically creates a network for your project. Services can reach
each other by their service name:

```python
# Inside the 'api' container, 'db' resolves to the PostgreSQL container's IP
DATABASE_URL = "postgresql+asyncpg://user:pass@db:5432/mydb"
#                                              ^^
#                                     Service name = hostname
```

### Custom Networks

```yaml
networks:
  app_network:
    driver: bridge
```

Custom networks give you:
- **DNS resolution** between services
- **Isolation** from other Docker Compose projects
- **Control** over subnet configuration

### Port Mapping

```yaml
ports:
  - "8000:8000"  # host:container
```

Only expose ports that need to be accessed from the host. Internal services (like the
database) often don't need published ports — other containers reach them via the Docker
network.

---

## Health Checks

### Why Health Checks Matter

A running container doesn't mean a healthy service. Your PostgreSQL container might be
running but still initializing its database. Your API might be running but unable to
connect to its dependencies.

### Docker-Level Health Checks

```dockerfile
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1
```

Docker periodically runs this command inside the container. The container's status
changes to `healthy` or `unhealthy` based on the result.

### Application-Level Health Checks

Our FastAPI app exposes two endpoints:

- **`/health`** (Liveness): "Is the process alive?" Returns 200 if the app can respond.
  Used by Docker/Kubernetes to know if the container should be restarted.

- **`/ready`** (Readiness): "Can this instance handle traffic?" Checks database and
  Redis connectivity. Used by load balancers to know if traffic should be routed here.

---

## Production vs Development Patterns

### Development Dockerfile (`Dockerfile.dev`)
- Single stage (faster builds during development)
- Includes dev tools (pytest, debugpy, linters)
- Code mounted via volume (not copied)
- Hot-reload enabled
- Debug port exposed
- Runs as root (acceptable for local dev)

### Production Dockerfile (`Dockerfile`)
- Multi-stage build (minimal final image)
- Only production dependencies
- Code copied into image (immutable artifact)
- No reload, no debug tools
- Runs as non-root user
- Health check configured
- Resource constraints applied

### Why Two Dockerfiles?

The requirements for development and production are fundamentally different:

| Concern | Development | Production |
|---------|------------|------------|
| Build speed | Critical | Less important |
| Image size | Don't care | Minimize |
| Debug tools | Need them | Security risk |
| Hot reload | Essential | Dangerous |
| Root access | Convenient | Never |
| Code in image | No (volume) | Yes (immutable) |

---

## Common Pitfalls

### 1. Running as Root

```dockerfile
# BAD: Container runs as root by default
CMD ["uvicorn", "main:app"]

# GOOD: Create and switch to non-root user
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser
USER appuser
CMD ["uvicorn", "main:app"]
```

**Why it matters**: If an attacker exploits your app, they get root access inside the
container. With user namespaces not always enabled, this can escalate to host root.

### 2. Large Images

```dockerfile
# BAD: Using full Python image (900MB+)
FROM python:3.12

# BETTER: Using slim variant (150MB)
FROM python:3.12-slim

# BEST: Multi-stage with slim (100MB for final image)
FROM python:3.12-slim AS builder
# ... build stage ...
FROM python:3.12-slim
# ... only runtime ...
```

### 3. Busting Layer Cache

```dockerfile
# BAD: Code changes bust the pip install cache
COPY . .
RUN pip install -r requirements.txt

# GOOD: Install deps first, then copy code
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
```

### 4. Not Using .dockerignore

Without `.dockerignore`, your `.git` directory (often 100MB+), virtual environments,
and test data all get sent to the Docker daemon on every build.

### 5. Storing Secrets in Images

```dockerfile
# BAD: Secret baked into image layer (visible in docker history)
ENV DATABASE_PASSWORD=supersecret

# GOOD: Injected at runtime
# docker run -e DATABASE_PASSWORD=supersecret myapp
```

### 6. Not Pinning Versions

```dockerfile
# BAD: Different builds may get different versions
FROM python:3
RUN pip install fastapi uvicorn

# GOOD: Reproducible builds
FROM python:3.12-slim
RUN pip install fastapi==0.115.0 uvicorn==0.30.0
```

### 7. Running Migrations in Dockerfile

```dockerfile
# BAD: Migrations run at BUILD time (no database available)
RUN alembic upgrade head

# GOOD: Migrations run at STARTUP time (database is available)
CMD ["sh", "-c", "alembic upgrade head && uvicorn main:app"]
```

---

## Hands-On: Running the Project

### Prerequisites
- Docker Desktop installed and running
- Docker Compose v2 (included with Docker Desktop)

### Quick Start (Development)

```bash
# 1. Copy environment file
cp .env.example .env

# 2. Start all services
docker compose up --build

# 3. Visit the app
open http://localhost:8000/docs    # Swagger UI
open http://localhost:8080         # Adminer (DB management)

# 4. Run tests inside the container
docker compose exec api pytest

# 5. Stop everything
docker compose down

# 6. Stop and remove all data
docker compose down -v
```

### Production-Like Setup

```bash
# Build and run with production config
docker compose -f docker-compose.prod.yml up --build

# Check container health
docker compose -f docker-compose.prod.yml ps
```

### Useful Commands

```bash
# View logs for a specific service
docker compose logs -f api

# Open a shell in the running container
docker compose exec api bash

# Rebuild a single service
docker compose up --build api

# View image layers and sizes
docker image history chapter4-api

# Check resource usage
docker stats
```

---

## Key Takeaways

1. **Containerize early** — Don't wait until deployment. Develop in containers from day one.
2. **Multi-stage builds** reduce image size by 70-80% with minimal effort.
3. **Layer ordering matters** — Put rarely-changing steps first for better caching.
4. **Never run as root** in production containers.
5. **Health checks** are not optional — they're essential for reliable deployments.
6. **Separate dev and prod** Dockerfiles serve fundamentally different needs.
7. **Secrets belong at runtime**, never in images or build args.

---

## Next Chapter Preview

In Chapter 5, we'll deploy this containerized application to a cloud platform using
CI/CD pipelines, covering GitHub Actions, container registries, and orchestration
with Kubernetes basics.
