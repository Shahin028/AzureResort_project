"""Async MongoDB client and collection helpers for operational logs & preferences."""

import logging

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.config import settings
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.mongo")

_client: AsyncIOMotorClient | None = None


def get_mongo_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        _client = AsyncIOMotorClient(settings.MONGO_URI)
    return _client


def get_mongo_db() -> AsyncIOMotorDatabase:
    return get_mongo_client()[settings.MONGO_DB]


async def init_mongo_indexes() -> None:
    """Create lightweight indexes for service requests, chat, and guest preferences."""
    db = get_mongo_db()
    await db.service_requests.create_index("booking_id")
    await db.service_requests.create_index("status")
    await db.chat_messages.create_index([("booking_id", 1), ("created_at", 1)])
    await db.id_verification_logs.create_index("guest_id")
    await db.order_status_log.create_index("order_id")
    await db.guest_preferences.create_index("guest_id", unique=True)
    log_event(logger, logging.INFO, "mongo_ready", "MongoDB indexes initialized")


async def close_mongo_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
