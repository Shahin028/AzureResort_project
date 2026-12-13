"""Async Redpanda/Kafka producer with graceful lifecycle and JSON serialization."""

import json
import logging
from datetime import datetime, timezone
from typing import Any

from aiokafka import AIOKafkaProducer

from app.config import settings
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.producer")

_producer: AIOKafkaProducer | None = None


async def start_producer() -> None:
    global _producer
    if _producer is not None:
        return
    try:
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            value_serializer=lambda v: json.dumps(v, default=str).encode("utf-8"),
            key_serializer=lambda k: k.encode("utf-8") if k else None,
        )
        await producer.start()
        _producer = producer
        log_event(
            logger,
            logging.INFO,
            "kafka_producer_started",
            f"Connected Kafka producer to {settings.KAFKA_BOOTSTRAP_SERVERS}",
        )
    except Exception as exc:
        _producer = None
        log_event(
            logger,
            logging.WARNING,
            "kafka_producer_unavailable",
            f"Kafka producer start failed (will retry on publish): {exc}",
        )


async def stop_producer() -> None:
    global _producer
    if _producer is not None:
        try:
            await _producer.stop()
        finally:
            _producer = None


async def publish_event(
    topic: str,
    payload: dict[str, Any],
    key: str | None = None,
) -> bool:
    """Publish a JSON domain event to Redpanda/Kafka."""
    global _producer
    if _producer is None:
        await start_producer()
    if _producer is None:
        log_event(
            logger,
            logging.WARNING,
            "kafka_publish_skipped",
            f"Skipped publishing to {topic}; producer unavailable",
            topic=topic,
        )
        return False

    envelope = {
        "event_ts": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    try:
        await _producer.send_and_wait(topic, value=envelope, key=key)
        log_event(
            logger,
            logging.INFO,
            "kafka_published",
            f"Published event to {topic}",
            topic=topic,
            key=key,
        )
        return True
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "kafka_publish_error",
            f"Failed publishing to {topic}: {exc}",
            topic=topic,
        )
        return False
