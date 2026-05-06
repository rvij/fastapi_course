# Chapter 2: Advanced API Design & Configuration

## Overview

This chapter dives deep into the features that separate a toy FastAPI app from a
production-grade API service. You will learn how to customize documentation,
build reusable middleware, structure large applications with routers, handle
errors gracefully, and manage application lifecycle events.

---

## Table of Contents

1. [Customizing Swagger & ReDoc UI](#1-customizing-swagger--redoc-ui)
2. [OpenAPI Schema Customization](#2-openapi-schema-customization)
3. [Custom Middleware](#3-custom-middleware)
4. [Background Tasks](#4-background-tasks)
5. [Custom Exception Handlers](#5-custom-exception-handlers)
6. [Lifespan Events](#6-lifespan-events)
7. [APIRouter for Modular Routing](#7-apirouter-for-modular-routing)
8. [Response Classes](#8-response-classes)

---

## 1. Customizing Swagger & ReDoc UI

FastAPI auto-generates interactive API docs at `/docs` (Swagger UI) and
`/redoc` (ReDoc). You can customize every aspect of these pages.

### Basic Metadata

```python
app = FastAPI(
    title="My Production API",
    description="A fully documented API with custom branding.",
    version="2.0.0",
    contact={
        "name": "API Support",
        "url": "https://support.example.com",
        "email": "api@example.com",
    },
    license_info={
        "name": "MIT",
        "url": "https://opensource.org/licenses/MIT",
    },
    terms_of_service="https://example.com/terms",
)
```

All of these fields map directly to the OpenAPI `info` object and appear in both
Swagger UI and ReDoc.

### Swagger UI Parameters

FastAPI exposes `swagger_ui_parameters` to control the Swagger UI behaviour:

```python
app = FastAPI(
    swagger_ui_parameters={
        "docExpansion": "none",       # Collapse all sections by default
        "filter": True,               # Show the filter/search box
        "syntaxHighlight.theme": "monokai",
    }
)
```

### Custom Swagger HTML

For full control (custom CSS, logos, analytics), override the Swagger UI HTML
endpoint. See `openapi_config.py` for the implementation.

---

## 2. OpenAPI Schema Customization

### Why Customize the Schema?

- Add `x-` vendor extensions for code generators
- Declare security schemes (OAuth2, API Key, Bearer)
- Add tag descriptions and ordering
- Remove or modify auto-generated components

### Custom Schema Function

```python
def custom_openapi(app: FastAPI):
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )
    # Add custom extensions, security schemes, etc.
    app.openapi_schema = schema
    return schema
```

See `openapi_config.py` for the full implementation with security schemes and
tag metadata.

---

## 3. Custom Middleware

Middleware wraps **every** request/response cycle. FastAPI supports two styles:

### BaseHTTPMiddleware (High-Level)

```python
class TimingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Process-Time"] = str(time.perf_counter() - start)
        return response
```

### Raw ASGI Middleware (Low-Level)

For performance-critical paths, write a pure ASGI middleware that avoids the
`BaseHTTPMiddleware` overhead:

```python
class RawASGIMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # modify scope, send custom headers, etc.
            ...
        await self.app(scope, receive, send)
```

### Execution Order (The Onion Model)

Middleware is added in a **stack** — the **last** middleware added is the
**outermost** layer:

```
Request  -->  Middleware C  -->  Middleware B  -->  Middleware A  -->  Route
Response <--  Middleware C  <--  Middleware B  <--  Middleware A  <--  Route
```

If you call `app.add_middleware(A)`, then `app.add_middleware(B)`, then
`app.add_middleware(C)`, the request hits C first, then B, then A, then
the route handler. Responses flow back in reverse.

See `middleware.py` for complete implementations.

---

## 4. Background Tasks

FastAPI's `BackgroundTasks` lets you schedule work to run **after** the response
is sent. This is ideal for:

- Sending emails or notifications
- Writing audit logs
- Updating caches

```python
@router.post("/items/", status_code=201)
async def create_item(item: Item, background_tasks: BackgroundTasks):
    background_tasks.add_task(send_notification, item.name)
    return item
```

> **Important:** Background tasks run in the same process. For heavy or
> long-running work, use a proper task queue (Celery, ARQ, Dramatiq).

See `routers/items.py` for the working example.

---

## 5. Custom Exception Handlers

### Why Custom Handlers?

The default FastAPI exception responses are fine for development but production
APIs need:

- Consistent error envelope (`{"error_code": ..., "message": ..., "detail": ...}`)
- Machine-readable error codes (not just HTTP status codes)
- Request correlation via request IDs

### Implementation Pattern

```python
class AppException(Exception):
    def __init__(self, status_code, error_code, message):
        self.status_code = status_code
        self.error_code = error_code
        self.message = message

@app.exception_handler(AppException)
async def app_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error_code": exc.error_code, "message": exc.message},
    )
```

See `exception_handlers.py` for the full hierarchy and handler implementations.

---

## 6. Lifespan Events

FastAPI uses an async context manager for startup/shutdown logic via the
`lifespan` parameter. This replaced the older `@app.on_event` decorators.

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- STARTUP ---
    app.state.db_pool = await create_pool()
    yield
    # --- SHUTDOWN ---
    await app.state.db_pool.close()
```

### Common Use Cases

| Phase    | Examples                                      |
|----------|-----------------------------------------------|
| Startup  | DB connection pools, load ML models, warm cache |
| Shutdown | Close connections, flush buffers, cleanup temp files |

See `main.py` for the implementation.

---

## 7. APIRouter for Modular Routing

Large applications should split routes into modules using `APIRouter`:

```
project/
    main.py            # App factory, includes routers
    routers/
        items.py       # APIRouter(prefix="/items", tags=["Items"])
        users.py       # APIRouter(prefix="/users", tags=["Users"])
```

### Router-Level Dependencies

You can apply dependencies to **all** routes in a router:

```python
router = APIRouter(
    prefix="/users",
    tags=["Users"],
    dependencies=[Depends(verify_api_key)],
)
```

See `routers/items.py` and `routers/users.py` for complete examples.

---

## 8. Response Classes

FastAPI defaults to `JSONResponse` (uses Python's `json` module). You can swap
the serializer per-route or app-wide:

| Class            | Backed By   | Use Case                         |
|------------------|-------------|----------------------------------|
| `JSONResponse`   | `json`      | Default, widest compatibility    |
| `ORJSONResponse` | `orjson`    | 2-10x faster JSON serialization  |
| `HTMLResponse`   | raw string  | Return HTML pages                |
| `PlainTextResponse` | raw string | Health checks, plain text     |
| `RedirectResponse` | 307/301   | URL redirects                    |
| `StreamingResponse` | iterator | Large files, SSE                 |
| `FileResponse`   | file path   | Serve static files efficiently   |

```python
from fastapi.responses import ORJSONResponse

app = FastAPI(default_response_class=ORJSONResponse)

@app.get("/html", response_class=HTMLResponse)
async def get_html():
    return "<h1>Hello</h1>"
```

---

## Running This Chapter

```bash
# Install dependencies
pip install -r requirements.txt

# Run the server
uvicorn main:app --reload --port 8000

# Open docs
# Swagger UI:  http://localhost:8000/docs
# ReDoc:       http://localhost:8000/redoc
# OpenAPI JSON: http://localhost:8000/openapi.json

# Run tests
pytest tests/ -v
```

---

## Key Takeaways

1. **Customize your docs** — they are your API's first impression.
2. **Middleware order matters** — think of it as an onion; last added = outermost.
3. **Background tasks are lightweight** — use them for quick fire-and-forget work.
4. **Consistent error responses** — define an error envelope and stick to it.
5. **Lifespan > on_event** — the context manager pattern is cleaner and testable.
6. **APIRouter is essential** — never put all routes in `main.py` at scale.
7. **Choose the right response class** — `ORJSONResponse` is a free performance win.
