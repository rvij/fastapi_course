# Chapter 1: FastAPI Basics

## What is FastAPI?

FastAPI is a modern, high-performance Python web framework for building APIs. It was created
by Sebastian Ramirez and has rapidly become one of the most popular Python frameworks.

### Why FastAPI Matters

1. **ASGI (Asynchronous Server Gateway Interface):** Unlike traditional WSGI frameworks
   (Flask, Django), FastAPI is built on ASGI. This means it natively supports `async`/`await`,
   enabling your server to handle thousands of concurrent connections without blocking.
   Think of WSGI as a single-lane road and ASGI as a multi-lane highway.

2. **Automatic Documentation:** FastAPI generates interactive API docs (Swagger UI at `/docs`
   and ReDoc at `/redoc`) from your code. No extra configuration needed. Your type hints
   and Pydantic models become your documentation.

3. **Type Safety at Runtime:** FastAPI uses Python type hints not just for editor support,
   but for actual request validation, serialization, and documentation generation. A type
   hint like `price: float` means FastAPI will validate that the incoming JSON has a numeric
   price field, return a 422 error if it doesn't, and document it in the OpenAPI schema.

4. **Performance:** FastAPI is one of the fastest Python frameworks available, on par with
   NodeJS and Go for many workloads (thanks to Starlette and Pydantic under the hood).

---

## Core Concepts Covered in This Chapter

### Pydantic Models

Pydantic is the data validation library that powers FastAPI's request/response handling.

```python
from pydantic import BaseModel, Field

class Item(BaseModel):
    name: str = Field(min_length=1, description="The item's name")
    price: float = Field(gt=0, description="Price must be positive")
```

Key Pydantic features we explore:
- **`BaseModel`**: The base class for all data models
- **`Field()`**: Add validation constraints and metadata to fields
- **`@field_validator`**: Custom validation logic (e.g., strip whitespace, normalize data)
- **`model_config`**: Configure model behavior (JSON examples, title, etc.)
- **Model inheritance**: `ItemCreate(ItemBase)` for input, `ItemResponse(ItemBase)` for output

### Type Hinting in Python

FastAPI leverages Python's type hint system extensively:

```python
# Basic types
name: str
price: float
tags: list[str]

# Optional types (Python 3.10+ syntax)
description: str | None = None

# FastAPI uses these hints to:
# 1. Validate incoming request data
# 2. Serialize response data
# 3. Generate OpenAPI documentation
# 4. Provide editor autocompletion
```

### CRUD Operations

We implement a full CRUD (Create, Read, Update, Delete) API backed by an in-memory store:

| Operation | HTTP Method | Endpoint         | Status Code |
|-----------|-------------|------------------|-------------|
| Create    | POST        | `/items`         | 201         |
| Read All  | GET         | `/items`         | 200         |
| Read One  | GET         | `/items/{id}`    | 200         |
| Update    | PUT         | `/items/{id}`    | 200         |
| Delete    | DELETE      | `/items/{id}`    | 204         |

### Dependency Injection

FastAPI has a powerful dependency injection system using `Depends()`:

```python
from fastapi import Depends

# Function-based dependency
def get_db():
    db = Database()
    try:
        yield db        # "yield" makes it a context manager
    finally:
        db.close()      # Cleanup runs after the request

# Class-based dependency
class Pagination:
    def __init__(self, skip: int = 0, limit: int = 10):
        self.skip = skip
        self.limit = limit

# Usage in an endpoint
@app.get("/items")
def list_items(db = Depends(get_db), pagination: Pagination = Depends()):
    return db.get_all(skip=pagination.skip, limit=pagination.limit)
```

Dependencies can depend on other dependencies, forming a graph. FastAPI resolves the
entire dependency tree for each request automatically.

---

## Project Structure

```
chapter_1_fastapi_basics/
    README.md              # This file
    requirements.txt       # Python dependencies
    models.py              # Pydantic models (data validation & serialization)
    database.py            # In-memory data store with CRUD operations
    dependencies.py        # Dependency injection examples
    main.py                # FastAPI application with route handlers
    tests/
        __init__.py        # Makes tests/ a Python package
        test_main.py       # Automated tests using pytest + httpx
```

---

## How to Run

### 1. Set up a virtual environment

```bash
cd chapter_1_fastapi_basics/

# Create a virtual environment
python -m venv venv

# Activate it
source venv/bin/activate        # macOS/Linux
# venv\Scripts\activate         # Windows
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Start the development server

```bash
uvicorn main:app --reload --port 8000
```

- `main:app` tells uvicorn to look for the `app` object in `main.py`
- `--reload` enables auto-reload on code changes (development only!)
- `--port 8000` sets the port (8000 is the default)

### 4. Explore the API

- **Interactive docs (Swagger UI):** http://localhost:8000/docs
- **Alternative docs (ReDoc):** http://localhost:8000/redoc
- **OpenAPI JSON schema:** http://localhost:8000/openapi.json

### 5. Run the tests

```bash
pytest tests/ -v
```

---

## Quick API Tour with curl

```bash
# Create an item
curl -X POST http://localhost:8000/items \
  -H "Content-Type: application/json" \
  -d '{"name": "Laptop", "price": 999.99, "description": "A fast laptop", "tags": ["electronics"]}'

# List all items
curl http://localhost:8000/items

# List with pagination
curl "http://localhost:8000/items?skip=0&limit=5"

# Get a single item
curl http://localhost:8000/items/1

# Update an item
curl -X PUT http://localhost:8000/items/1 \
  -H "Content-Type: application/json" \
  -d '{"name": "Gaming Laptop", "price": 1499.99, "description": "A fast gaming laptop", "tags": ["electronics", "gaming"]}'

# Delete an item
curl -X DELETE http://localhost:8000/items/1
```

---

## Exercises

Try these exercises to deepen your understanding. Solutions are intentionally NOT provided
-- the struggle is where the learning happens.

### Exercise 1: Add a `category` field
Add a `category: str` field to the Item model that must be one of: `"electronics"`,
`"books"`, `"clothing"`, `"food"`. Use `Literal` from `typing` or a Pydantic validator.

### Exercise 2: Search endpoint
Add a `GET /items/search` endpoint that accepts a `q` query parameter and returns items
whose name or description contains the search term (case-insensitive).

### Exercise 3: Bulk create
Add a `POST /items/bulk` endpoint that accepts a list of items and creates them all.
Return the list of created items with their IDs.

### Exercise 4: Add sorting
Modify `GET /items` to accept `sort_by` (name, price, created_at) and `order` (asc, desc)
query parameters.

### Exercise 5: Request logging middleware
Create a middleware that logs every request's method, path, and response time. Research
FastAPI middleware to understand how it works.

### Exercise 6: Add a `User` CRUD
Using the `User` model already defined in `models.py`, create full CRUD endpoints under
`/users`. Reuse the dependency injection patterns from the items endpoints.

---

## Key Takeaways

1. **Type hints are not optional in FastAPI** -- they drive validation, docs, and serialization.
2. **Pydantic models define your API contract** -- separate models for input vs output.
3. **Dependency injection keeps your code modular** -- endpoints stay thin and testable.
4. **HTTP status codes matter** -- 201 for creation, 204 for deletion, 404 for not found.
5. **Auto-generated docs are a superpower** -- they stay in sync with your code by design.
