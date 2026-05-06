"""
Redis Cache Helper
===================

This module provides async Redis operations for caching in our FastAPI app.

Why Redis in containers?
  - Redis runs as its own container alongside the app container
  - Docker Compose networking lets the app reach Redis by service name ("redis")
  - Redis data can be persisted via Docker volumes or treated as ephemeral cache
  - In production, you'd use a managed Redis service (ElastiCache, Redis Cloud)

Caching strategy:
  We implement the "cache-aside" (lazy-loading) pattern:
  1. Check cache first
  2. If cache hit → return cached value (fast: ~1ms)
  3. If cache miss → query database, store result in cache, return
  4. On write → invalidate relevant cache entries

  This is the simplest and most common caching pattern. It works well for
  read-heavy workloads where data doesn't change every second.

TTL (Time-To-Live):
  Every cached value has an expiration time. This provides:
  - Automatic cache invalidation (eventual consistency)
  - Memory management (expired keys are cleaned up by Redis)
  - Protection against stale data

  Common TTL values:
  - 10-60 seconds: Rapidly changing data (stock prices, live scores)
  - 5-15 minutes: Moderately changing data (product catalogs, user profiles)
  - 1-24 hours: Slowly changing data (configuration, reference data)

Connection resilience:
  The cache helper is designed to be NON-CRITICAL. If Redis is down:
  - get_cached() returns None (cache miss, falls through to database)
  - set_cached() silently fails (data just isn't cached)
  - The application continues working, just slower

  This is a deliberate design choice for containers: Redis might be
  restarting, being replaced, or experiencing network issues during
  deployments. The app should degrade gracefully, not crash.
"""

import functools
import json
from typing import Any, Callable, Optional

import redis.asyncio as redis

from config import settings


# ---------------------------------------------------------------------------
# Redis Client
# ---------------------------------------------------------------------------
# We create a single Redis client instance that's shared across the application.
#
# redis.asyncio.from_url() parameters:
#
# decode_responses=True:
#   Automatically decode bytes to strings. Without this, Redis returns
#   bytes (b"value") which you'd need to decode manually everywhere.
#
# socket_connect_timeout=5:
#   Maximum time (seconds) to wait for a connection to Redis. In containers,
#   Redis might not be ready immediately after docker-compose starts, even
#   with depends_on. A reasonable timeout prevents the app from hanging.
#
# socket_timeout=5:
#   Maximum time for individual Redis operations. Prevents a slow Redis
#   from blocking request processing indefinitely.
#
# retry_on_timeout=True:
#   Automatically retry operations that time out. Useful during brief
#   network blips that are common in container environments.
# ---------------------------------------------------------------------------

redis_client = redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=5,
    socket_timeout=5,
    retry_on_timeout=True,
)


# ---------------------------------------------------------------------------
# Core Cache Operations
# ---------------------------------------------------------------------------
# These functions wrap Redis operations with error handling. They catch ALL
# exceptions from Redis and return graceful defaults, ensuring the application
# continues functioning even if Redis is completely unavailable.
# ---------------------------------------------------------------------------


async def get_cached(key: str) -> Optional[str]:
    """
    Retrieve a value from the cache.

    Args:
        key: The cache key to look up.

    Returns:
        The cached string value, or None if:
        - Key doesn't exist (cache miss)
        - Key has expired (TTL elapsed)
        - Redis is unavailable (graceful degradation)

    Example:
        cached_items = await get_cached("items:all")
        if cached_items:
            return json.loads(cached_items)
        # else: fetch from database
    """
    try:
        return await redis_client.get(key)
    except redis.RedisError as e:
        # Log the error but don't crash — cache is non-critical.
        # In production, you'd use structured logging here.
        print(f"[cache] WARNING: Redis GET failed for key '{key}': {e}")
        return None


async def set_cached(key: str, value: str, ttl: int = 60) -> bool:
    """
    Store a value in the cache with a TTL.

    Args:
        key:   The cache key.
        value: The string value to cache (serialize objects to JSON first).
        ttl:   Time-to-live in seconds. After this, Redis automatically
               deletes the key. Default is 60 seconds.

    Returns:
        True if the value was cached successfully, False otherwise.

    Why TTL is mandatory:
        Without TTL, cached values live forever, causing:
        1. Memory growth (Redis runs out of memory)
        2. Stale data (cached values never refresh)
        3. Inconsistency (database has new data, cache has old)

    Example:
        items_json = json.dumps([{"id": 1, "name": "Widget"}])
        await set_cached("items:all", items_json, ttl=60)
    """
    try:
        await redis_client.setex(key, ttl, value)
        return True
    except redis.RedisError as e:
        print(f"[cache] WARNING: Redis SET failed for key '{key}': {e}")
        return False


async def delete_cached(key: str) -> bool:
    """
    Delete a key from the cache (cache invalidation).

    Args:
        key: The cache key to delete.

    Returns:
        True if the operation succeeded (even if the key didn't exist),
        False if Redis is unavailable.

    When to use:
        Call this after CREATE, UPDATE, or DELETE operations to ensure
        subsequent reads get fresh data from the database.

    Example:
        # After creating a new item:
        await delete_cached("items:all")  # Invalidate the list cache
    """
    try:
        await redis_client.delete(key)
        return True
    except redis.RedisError as e:
        print(f"[cache] WARNING: Redis DELETE failed for key '{key}': {e}")
        return False


async def clear_pattern(pattern: str) -> int:
    """
    Delete all keys matching a pattern.

    Args:
        pattern: Redis glob pattern (e.g., "items:*" matches "items:1",
                 "items:all", "items:42", etc.)

    Returns:
        Number of keys deleted, or 0 if Redis is unavailable.

    WARNING: SCAN is O(N) where N is the total number of keys in Redis.
    Use sparingly and only when you need to invalidate a group of related
    cache entries. For single-key invalidation, use delete_cached().

    In production with large Redis instances, consider using Redis keyspace
    notifications or a more targeted invalidation strategy.

    Example:
        # Invalidate all item-related caches:
        deleted = await clear_pattern("items:*")
        print(f"Invalidated {deleted} cache entries")
    """
    try:
        deleted = 0
        # SCAN iterates through keys without blocking Redis (unlike KEYS).
        # It returns results in batches, making it safe for production use.
        async for key in redis_client.scan_iter(match=pattern, count=100):
            await redis_client.delete(key)
            deleted += 1
        return deleted
    except redis.RedisError as e:
        print(f"[cache] WARNING: Redis SCAN/DELETE failed for pattern '{pattern}': {e}")
        return 0


# ---------------------------------------------------------------------------
# Cache Decorator
# ---------------------------------------------------------------------------
# A decorator that automatically caches function results. This is a more
# ergonomic alternative to manually calling get_cached/set_cached in every
# endpoint.
#
# Usage:
#   @cached(key_prefix="items", ttl=60)
#   async def get_all_items():
#       return await db.query(...)
#
# How it works:
#   1. Builds a cache key from the prefix and function arguments
#   2. Checks Redis for a cached result
#   3. If cache hit: deserializes and returns the cached value
#   4. If cache miss: calls the function, serializes and caches the result
#
# Limitations:
#   - Only works with JSON-serializable return values
#   - Key generation is simplistic (uses str() on all args)
#   - Not suitable for functions with complex, non-hashable arguments
# ---------------------------------------------------------------------------


def cached(key_prefix: str, ttl: int = 60) -> Callable:
    """
    Decorator that caches async function results in Redis.

    Args:
        key_prefix: Prefix for the cache key. Combined with function args
                    to create unique keys per call signature.
        ttl:        Cache duration in seconds.

    Returns:
        Decorated function with automatic caching.

    Example:
        @cached(key_prefix="user", ttl=300)
        async def get_user(user_id: int):
            # This database query only runs on cache miss
            return await db.query(User).get(user_id)

        # First call: queries database, caches result
        user = await get_user(42)

        # Second call (within 300s): returns cached result, no DB query
        user = await get_user(42)

        # Different args = different cache key
        other = await get_user(99)  # Cache miss, queries DB
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Build a unique cache key from the prefix and all arguments.
            # Example: key_prefix="user", args=(42,) → "user:42"
            key_parts = [key_prefix]
            key_parts.extend(str(a) for a in args)
            key_parts.extend(f"{k}={v}" for k, v in sorted(kwargs.items()))
            cache_key = ":".join(key_parts)

            # Try to get from cache.
            cached_value = await get_cached(cache_key)
            if cached_value is not None:
                try:
                    return json.loads(cached_value)
                except json.JSONDecodeError:
                    # Corrupted cache entry — delete it and fall through to
                    # the actual function call.
                    await delete_cached(cache_key)

            # Cache miss — call the actual function.
            result = await func(*args, **kwargs)

            # Cache the result. We serialize to JSON for storage in Redis.
            try:
                serialized = json.dumps(result, default=str)
                await set_cached(cache_key, serialized, ttl=ttl)
            except (TypeError, ValueError) as e:
                # If serialization fails, skip caching but still return result.
                print(f"[cache] WARNING: Could not serialize result for '{cache_key}': {e}")

            return result
        return wrapper
    return decorator
