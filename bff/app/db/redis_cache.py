"""Redis caching layer with 30s TTL, explicit invalidation, and hit/miss metrics."""

import json
import logging
from typing import Any

import redis.asyncio as aioredis

from app.config import settings
from app.logging_config import log_event
from app.metrics import CACHE_HITS_TOTAL, CACHE_MISSES_TOTAL

logger = logging.getLogger("hotel.bff.redis")

_redis: aioredis.Redis | None = None

MENU_OUT_OF_STOCK_KEY = "menu:out_of_stock"


def room_readiness_key(room_id: str) -> str:
    return f"room:readiness:{room_id}"


def facility_availability_key(slug: str, slot_date: str) -> str:
    return f"facility:availability:{slug}:{slot_date}"


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


async def cache_get_json(namespace: str, key: str) -> Any | None:
    """Read JSON value from Redis, logging cache_hit / cache_miss and updating Prometheus."""
    client = get_redis()
    try:
        raw = await client.get(key)
    except Exception as exc:
        log_event(logger, logging.WARNING, "cache_error", f"Redis GET failed: {exc}", key=key)
        return None

    if raw is not None:
        CACHE_HITS_TOTAL.labels(namespace=namespace).inc()
        log_event(logger, logging.INFO, "cache_hit", "Redis cache hit", namespace=namespace, key=key)
        return json.loads(raw)

    CACHE_MISSES_TOTAL.labels(namespace=namespace).inc()
    log_event(logger, logging.INFO, "cache_miss", "Redis cache miss", namespace=namespace, key=key)
    return None


async def cache_set_json(
    namespace: str,
    key: str,
    value: Any,
    ttl_seconds: int | None = None,
) -> None:
    """Store JSON value in Redis with configured TTL (default 30s)."""
    client = get_redis()
    ttl = ttl_seconds or settings.REDIS_CACHE_TTL_SECONDS
    try:
        await client.set(key, json.dumps(value, default=str), ex=ttl)
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "cache_error",
            f"Redis SET failed: {exc}",
            namespace=namespace,
            key=key,
        )


async def cache_invalidate(*keys: str) -> None:
    """Delete one or more exact cache keys immediately on domain state change."""
    if not keys:
        return
    client = get_redis()
    try:
        await client.delete(*keys)
        log_event(logger, logging.INFO, "cache_invalidate", "Invalidated Redis keys", keys=list(keys))
    except Exception as exc:
        log_event(logger, logging.WARNING, "cache_error", f"Redis DEL failed: {exc}", keys=list(keys))


async def cache_invalidate_prefix(prefix: str) -> None:
    """Scan and delete keys matching a prefix (e.g. facility:availability:pool:*)."""
    client = get_redis()
    try:
        keys = [k async for k in client.scan_iter(match=f"{prefix}*")]
        if keys:
            await client.delete(*keys)
            log_event(
                logger,
                logging.INFO,
                "cache_invalidate",
                "Invalidated Redis prefix",
                prefix=prefix,
                count=len(keys),
            )
    except Exception as exc:
        log_event(logger, logging.WARNING, "cache_error", f"Redis scan/del failed: {exc}", prefix=prefix)
