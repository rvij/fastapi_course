"""
Async Database Setup with SQLAlchemy
=====================================

This module sets up SQLAlchemy's async engine and session factory for
PostgreSQL via asyncpg. It demonstrates patterns that work well in
containerized environments.

Why async matters in containers:
  - Containers often have limited CPU/memory allocations
  - Async I/O lets a single worker handle many concurrent requests
  - Fewer workers = less memory = smaller containers = lower cost
  - A single uvicorn worker with async can handle 1000+ concurrent
    connections vs. ~10 for a sync worker

Connection pooling in containers:
  - Each container gets its own connection pool
  - If you scale to N containers, you get N * pool_size connections
  - PostgreSQL has a max_connections limit (typically 100-200)
  - Always calculate: max_containers * pool_size < max_connections
  - Consider using PgBouncer as a connection proxy for large deployments

Key environment interaction:
  - DATABASE_URL comes from environment variables (see config.py)
  - In Docker Compose: host is "db" (the service name)
  - In Kubernetes: host might be "postgresql.database.svc.cluster.local"
  - The application code doesn't change — only the config does
"""

from datetime import datetime

from sqlalchemy import Column, Integer, String, Float, DateTime, func
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from config import settings


# ---------------------------------------------------------------------------
# Async Engine
# ---------------------------------------------------------------------------
# The engine manages the connection pool. In a containerized environment,
# we carefully tune pool settings to balance performance and resource usage.
#
# create_async_engine parameters explained:
#
# pool_size=5:
#   Number of persistent connections kept open. Each connection uses ~10MB
#   of memory on the PostgreSQL server. With 10 containers × 5 connections
#   = 50 connections, well within PostgreSQL's default 100.
#
# max_overflow=10:
#   Additional connections created under high load, beyond pool_size.
#   These connections are closed when load decreases. Total max connections
#   per container = pool_size + max_overflow = 15.
#
# pool_pre_ping=True:
#   Before using a connection from the pool, SQLAlchemy sends a lightweight
#   "ping" to verify the connection is still alive. This prevents errors
#   from stale connections that were closed by the database server or a
#   network interruption (common during container restarts/deployments).
#
# pool_recycle=300:
#   Recycle (close and reopen) connections after 5 minutes. This prevents
#   issues with connections that have been idle too long, which can happen
#   when database proxies (like PgBouncer) or cloud providers close idle
#   connections.
#
# echo:
#   When True, logs all SQL statements. Useful for debugging but VERY noisy
#   in production. We enable it only in development.
# ---------------------------------------------------------------------------

async_engine = create_async_engine(
    settings.DATABASE_URL,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
    pool_recycle=300,
    echo=settings.APP_ENV == "development",
)


# ---------------------------------------------------------------------------
# Async Session Factory
# ---------------------------------------------------------------------------
# async_sessionmaker creates a factory that produces AsyncSession instances.
# Each request gets its own session (via the get_session dependency).
#
# expire_on_commit=False:
#   After a commit, SQLAlchemy normally "expires" all loaded objects, meaning
#   accessing their attributes triggers a new database query. With async,
#   this causes issues because the session might be closed by then. Setting
#   this to False keeps the data available after commit.
# ---------------------------------------------------------------------------

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ---------------------------------------------------------------------------
# Declarative Base
# ---------------------------------------------------------------------------
# All ORM models inherit from this base class. SQLAlchemy uses it to track
# all models and their table mappings.
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""
    pass


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
# A simple Item model demonstrating the ORM pattern. In a real application,
# models would live in a separate models/ directory, but we keep it here
# for the chapter's simplicity.
# ---------------------------------------------------------------------------

class Item(Base):
    """
    Represents an item in our inventory.

    This model maps to the 'items' table in PostgreSQL. SQLAlchemy handles
    the translation between Python objects and SQL rows transparently.

    Columns:
      id:          Auto-incrementing primary key (generated by PostgreSQL)
      name:        Item name, required, indexed for fast lookups
      description: Optional longer description
      price:       Item price as a floating-point number
      created_at:  Timestamp set automatically by PostgreSQL on insert

    The server_default for created_at uses PostgreSQL's now() function,
    ensuring the timestamp is set by the database server (not the app server).
    This is important in distributed systems where app server clocks might
    not be perfectly synchronized.
    """

    __tablename__ = "items"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(255), nullable=False, index=True)
    description = Column(String(1000), nullable=True)
    price = Column(Float, nullable=False)
    created_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"<Item(id={self.id}, name='{self.name}', price={self.price})>"
