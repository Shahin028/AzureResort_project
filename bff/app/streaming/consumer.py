"""Redpanda/Kafka consumers bridging CDC & domain events to Redis invalidation and WebSockets."""

import asyncio
import contextlib
import json
import logging
import uuid
from typing import Any

from aiokafka import AIOKafkaConsumer
from sqlalchemy import select

from app.config import settings
from app.db.models import Booking
from app.db.postgres import AsyncSessionLocal
from app.db.redis_cache import cache_invalidate, room_readiness_key
from app.logging_config import log_event
from app.routers.ws import ws_manager
from app.services.key_service import issue_digital_key_if_eligible
from app.streaming.producer import publish_event

logger = logging.getLogger("hotel.bff.consumer")

ALL_TOPICS = [
    "db.rooms",
    "housekeeping.priority",
    "service.requested",
    "service.status",
    "key.issued",
    "dining.order.placed",
    "dining.order.status",
    "amenity.booked",
    "amenity.reminder",
    "amenity.capacity.changed",
]


def parse_room_cdc_event(raw_payload: dict[str, Any]) -> dict[str, Any] | None:
    """
    Normalize Debezium CDC events (both schema-less and envelope forms)
    as well as CdcOutbox payloads into `{op, id, room_number, status}`.
    """
    body = raw_payload.get("payload", raw_payload)
    if not isinstance(body, dict):
        return None
    op = body.get("op")
    after = body.get("after")
    if not isinstance(after, dict):
        return None
    room_id = after.get("id")
    status = after.get("status")
    if not room_id or not status:
        return None
    return {
        "op": op,
        "id": str(room_id),
        "room_number": after.get("room_number"),
        "status": str(status).upper(),
    }


async def handle_room_cdc_event(raw_payload: dict[str, Any]) -> None:
    """Handle `db.rooms` CDC change: invalidate Redis, push WS, and issue key if CLEAN."""
    parsed = parse_room_cdc_event(raw_payload)
    if not parsed:
        return

    room_id = parsed["id"]
    room_status = parsed["status"]
    op = parsed.get("op")

    # Always invalidate Redis cache so reads stay fresh
    await cache_invalidate(room_readiness_key(room_id))

    # Ignore Debezium initial snapshot reads (`op == "r"`) for live push/key triggers
    if op == "r":
        return

    room_event = {
        "type": "room_status_changed",
        "room_id": room_id,
        "room_number": parsed.get("room_number"),
        "status": room_status,
    }
    await ws_manager.broadcast("staff:housekeeping", room_event)

    try:
        room_uuid = uuid.UUID(room_id)
    except ValueError:
        return

    async with AsyncSessionLocal() as db:
        booking = (
            await db.execute(
                select(Booking).where(
                    Booking.room_id == room_uuid,
                    Booking.checked_out.is_(False),
                )
            )
        ).scalar_one_or_none()

        if not booking:
            return

        guest_channel = f"guest:{booking.id}"
        await ws_manager.broadcast(guest_channel, room_event)

        if room_status == "CLEAN":
            key_res = await issue_digital_key_if_eligible(db, booking)
            if key_res.get("issued") and key_res.get("token"):
                await publish_event(
                    "key.issued",
                    {
                        "booking_id": str(booking.id),
                        "booking_ref": booking.booking_ref,
                        "room_number": booking.room.room_number,
                        "token": key_res["token"],
                        "expires_at": key_res["expires_at"].isoformat()
                        if key_res.get("expires_at")
                        else None,
                    },
                    key=str(booking.id),
                )


async def dispatch_kafka_message(topic: str, payload: dict[str, Any]) -> None:
    """Route a consumed Kafka message to the appropriate domain handler and WebSocket channels."""
    log_event(logger, logging.INFO, "kafka_consumed", f"Consumed {topic}", topic=topic)

    if topic == "db.rooms":
        await handle_room_cdc_event(payload)
        return

    booking_id = payload.get("booking_id")
    guest_ch = f"guest:{booking_id}" if booking_id else None

    if topic == "housekeeping.priority":
        await ws_manager.broadcast("staff:housekeeping", {"type": "housekeeping_priority", **payload})
    elif topic == "key.issued":
        if guest_ch:
            await ws_manager.broadcast(guest_ch, {"type": "key_issued", **payload})
    elif topic == "service.requested":
        channels = ["staff:concierge"]
        if guest_ch:
            channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, {"type": "service_requested", **payload})
    elif topic == "service.status":
        channels = ["staff:concierge"]
        if guest_ch:
            channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, {"type": "service_status", **payload})
    elif topic == "dining.order.placed":
        channels = ["staff:kitchen"]
        if guest_ch:
            channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, {"type": "dining_order_placed", **payload})
    elif topic == "dining.order.status":
        channels = ["staff:kitchen"]
        if guest_ch:
            channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, {"type": "dining_order_status", **payload})
    elif topic == "amenity.booked":
        channels = ["amenities:live"]
        if guest_ch:
            channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, {"type": "amenity_booked", **payload})
    elif topic == "amenity.reminder":
        if guest_ch:
            await ws_manager.broadcast(guest_ch, {"type": "amenity_reminder", **payload})
    elif topic == "amenity.capacity.changed":
        await ws_manager.broadcast("amenities:live", {"type": "amenity_capacity_changed", **payload})


async def kafka_consumer_loop(stop_event: asyncio.Event) -> None:
    """Resilient background consumer loop across all 10 hotel topics."""
    while not stop_event.is_set():
        consumer: AIOKafkaConsumer | None = None
        try:
            consumer = AIOKafkaConsumer(
                *ALL_TOPICS,
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                group_id="hotel-bff-realtime",
                auto_offset_reset="latest",
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")) if raw else {},
            )
            await consumer.start()
            log_event(
                logger,
                logging.INFO,
                "kafka_consumer_started",
                "BFF Kafka consumer subscribed to all topics",
                topics=ALL_TOPICS,
            )
            while not stop_event.is_set():
                records = await consumer.getmany(timeout_ms=1000, max_records=50)
                for tp, msgs in records.items():
                    for msg in msgs:
                        if isinstance(msg.value, dict):
                            await dispatch_kafka_message(tp.topic, msg.value)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            log_event(
                logger,
                logging.WARNING,
                "kafka_consumer_retry",
                f"Kafka consumer error, retrying in 3s: {exc}",
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        finally:
            if consumer is not None:
                try:
                    await consumer.stop()
                except Exception as exc:
                    logger.debug("Ignoring consumer stop error: %s", exc)
