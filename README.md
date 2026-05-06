# FastAPI Mastery: From Local Code to Scalable Kubernetes Microservices

> A hands-on, production-grade course that takes you from writing your first endpoint to deploying observable microservices on Kubernetes.

---

## Course Overview

This course is structured as a progressive journey through 6 phases. Each chapter builds on the previous one, introducing new concepts while reinforcing earlier patterns. By the end, you will have built a complete, production-ready microservices platform.

```
fastapi_mastery/
├── chapter_1_fastapi_basics/          # Phase 1: Foundation
├── chapter_2_advanced_api_design/     # Phase 2: Professional APIs
├── chapter_3_security_and_auth/       # Phase 3: Security
├── chapter_4_containerization/        # Phase 4: Docker
├── chapter_5_multi_pod_communication/ # Phase 5: Kubernetes & gRPC
├── chapter_6_observability/           # Phase 6: Production Readiness
└── README.md                          # You are here
```

---

## Prerequisites

| Tool        | Minimum Version | Purpose                        |
|-------------|-----------------|--------------------------------|
| Python      | 3.11+           | Runtime                        |
| Docker      | 24+             | Containerization               |
| kubectl     | 1.28+           | Kubernetes CLI                 |
| Minikube    | 1.32+           | Local K8s cluster              |
| grpcurl     | 1.8+            | gRPC debugging (optional)      |
| git         | 2.40+           | Version control                |

---

## Phase 1: FastAPI Basics (`chapter_1_fastapi_basics/`)

**Goal:** Understand FastAPI's core building blocks.

| Concept              | What You'll Learn                                         |
|----------------------|-----------------------------------------------------------|
| Pydantic Models      | Data validation, serialization, custom validators         |
| Type Hinting         | How Python types drive auto-docs and validation           |
| CRUD Operations      | Full Create/Read/Update/Delete with proper HTTP semantics |
| Dependency Injection | FastAPI's DI system for clean, testable code              |

**Run it:**
```bash
cd chapter_1_fastapi_basics
pip install -r requirements.txt
uvicorn main:app --reload
# Visit http://localhost:8000/docs
```

---

## Phase 2: Advanced API Design (`chapter_2_advanced_api_design/`)

**Goal:** Build professional-grade APIs with custom docs, middleware, and error handling.

| Concept               | What You'll Learn                                    |
|-----------------------|------------------------------------------------------|
| Swagger/ReDoc UI      | Custom branding, expanded docs, API versioning       |
| OpenAPI Customization | Schema extensions, security declarations             |
| Middleware            | Timing, request IDs, logging, CORS (onion model)    |
| Error Handling        | Structured errors, custom exception classes          |
| Background Tasks      | Fire-and-forget operations after response            |

---

## Phase 3: Security & Auth (`chapter_3_security_and_auth/`)

**Goal:** Implement production-grade authentication and authorization.

| Concept          | What You'll Learn                                      |
|------------------|--------------------------------------------------------|
| OAuth2 + JWT     | Token-based auth with password flow                    |
| Password Hashing | bcrypt, why salting matters, timing attacks             |
| RBAC             | Role-based access control with dependency injection    |
| Token Refresh    | Access/refresh token rotation pattern                  |

---

## Phase 4: Containerization (`chapter_4_containerization/`)

**Goal:** Package your application for any environment.

| Concept             | What You'll Learn                                    |
|---------------------|------------------------------------------------------|
| Multi-Stage Builds  | Minimize image size (from 1GB+ to ~150MB)            |
| Docker Compose      | Full local stack: API + PostgreSQL + Redis            |
| Health Checks       | Container-level health verification                  |
| Dev vs Prod Configs | Hot-reload in dev, optimized in prod                 |

**Run it:**
```bash
cd chapter_4_containerization
docker compose up --build
# API: http://localhost:8000
# Adminer: http://localhost:8080
```

---

## Phase 5: Multi-Pod Communication (`chapter_5_multi_pod_communication/`)

**Goal:** Deploy and connect multiple services on Kubernetes.

| Concept              | What You'll Learn                                    |
|----------------------|------------------------------------------------------|
| K8s Deployments      | Pods, ReplicaSets, rolling updates                   |
| Service Discovery    | DNS-based routing between pods                       |
| REST vs gRPC         | When to use each, performance tradeoffs              |
| HPA                  | Auto-scaling based on CPU/memory metrics             |
| Ingress              | External traffic routing                             |

**Architecture:**
```
                    ┌─────────────┐
    External ──────►│  Ingress    │
    Traffic         └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │  Service A  │  (API Gateway)
                    │  (FastAPI)  │
                    └──┬──────┬──┘
                       │      │
              REST ────┘      └──── gRPC
                       │              │
                ┌──────▼──────┐ ┌────▼────────┐
                │  Service B  │ │  Service C   │
                │  (Orders)   │ │  (Inventory) │
                │  (FastAPI)  │ │  (gRPC/Py)   │
                └─────────────┘ └──────────────┘
```

---

## Phase 6: Troubleshooting & Observability (`chapter_6_observability/`)

**Goal:** Make your services debuggable and monitorable in production.

| Concept              | What You'll Learn                                    |
|----------------------|------------------------------------------------------|
| Structured Logging   | JSON logs, correlation IDs, sensitive field redaction |
| Health Checks        | Liveness vs Readiness vs Startup probes              |
| OpenTelemetry        | Distributed tracing, metrics, context propagation    |
| Monitoring Stack     | Jaeger + Prometheus + Grafana integration            |

**Run the full observability stack:**
```bash
cd chapter_6_observability
docker compose up --build
# API:        http://localhost:8000
# Jaeger:     http://localhost:16686
# Prometheus: http://localhost:9090
# Grafana:    http://localhost:3000
```

---

## Learning Path

```
Phase 1 ──► Phase 2 ──► Phase 3 ──► Phase 4 ──► Phase 5 ──► Phase 6
  │            │            │            │            │            │
  │  FastAPI   │  Pro APIs  │  Security  │  Docker    │  K8s +     │  Production
  │  basics    │  & docs    │  & auth    │  & Compose │  gRPC      │  observability
  │            │            │            │            │            │
  └────────────┴────────────┴────────────┴────────────┴────────────┘
          Each phase builds on the previous one.
```

---

## Quick Start

```bash
# Clone and start from Phase 1
cd fastapi_mastery/chapter_1_fastapi_basics
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open http://localhost:8000/docs to see the interactive Swagger UI.

---

## Running Tests

Each chapter includes tests. Run them with:

```bash
cd chapter_X_topic
pip install -r requirements.txt
pytest -v
```

---

## Tips for Maximum Learning

1. **Type every example by hand** - don't just copy-paste. Muscle memory matters.
2. **Read the auto-generated docs** - visit `/docs` and `/redoc` after every change.
3. **Break things intentionally** - remove a type hint, skip a validator, and see what happens.
4. **Check the terminal output** - FastAPI and uvicorn give detailed error messages.
5. **Use the debugger** - add `import debugpy; debugpy.listen(5678)` in the dev Dockerfile.

---

## License

This course material is provided for educational purposes. Use it, modify it, learn from it.
