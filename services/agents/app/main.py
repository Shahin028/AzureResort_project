"""FastAPI entrypoint for Dispatch, Concierge, and Key Guard Agents (:8001)."""

import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any

from aiokafka import AIOKafkaConsumer
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel

from app.concierge_agent import classify_and_assign_service_request, handle_concierge_chat
from app.config import settings
from app.dispatch_agent import assign_staff_for_event, prioritize_dirty_rooms
from app.key_guard_agent import evaluate_key_guard
from app.tools import close_clients


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname,
                "service": "agents",
                "event": getattr(record, "event", record.funcName or "log"),
                "message": record.getMessage(),
            }
        )


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logging.getLogger().handlers = [handler]
logging.getLogger().setLevel(logging.INFO)
logger = logging.getLogger("hotel.agents")

AGENT_INVOCATIONS_TOTAL = Counter(
    "hotel_agent_invocations_total",
    "Total AI agent invocations",
    ["agent"],
)


async def agents_kafka_loop(stop_event: asyncio.Event) -> None:
    """Listen on Redpanda topics to classify service requests and assign staff."""
    topics = ["service.requested", "dining.order.placed", "amenity.booked", "db.rooms"]
    while not stop_event.is_set():
        consumer: AIOKafkaConsumer | None = None
        try:
            consumer = AIOKafkaConsumer(
                *topics,
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                group_id="hotel-agents-workers",
                auto_offset_reset="latest",
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")) if raw else {},
            )
            await consumer.start()
            logger.info("Agents Kafka consumer connected", extra={"event": "agents_kafka_started"})
            while not stop_event.is_set():
                records = await consumer.getmany(timeout_ms=1000, max_records=25)
                for tp, msgs in records.items():
                    for msg in msgs:
                        if not isinstance(msg.value, dict):
                            continue
                        if tp.topic == "service.requested":
                            AGENT_INVOCATIONS_TOTAL.labels(agent="concierge_classify").inc()
                            await classify_and_assign_service_request(msg.value)
                        elif tp.topic in ("dining.order.placed", "amenity.booked"):
                            AGENT_INVOCATIONS_TOTAL.labels(agent="dispatch_staff").inc()
                            await assign_staff_for_event(tp.topic, msg.value)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Agents Kafka retry: %s", exc, extra={"event": "agents_kafka_retry"})
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        finally:
            if consumer is not None:
                try:
                    await consumer.stop()
                except Exception as exc:
                    logger.debug("Ignoring agents consumer stop error: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop_event = asyncio.Event()
    task = asyncio.create_task(agents_kafka_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        await task
        await close_clients()


app = FastAPI(title="Hotel & Resort AI Agents", version="1.0.0", lifespan=lifespan)


class KeyGuardRequest(BaseModel):
    booking_id: str
    guest_id: str
    id_verification_status: str
    room_status: str
    checked_out: bool = False


class ConciergeChatRequest(BaseModel):
    booking_id: str = ""
    guest_id: str = ""
    room_number: str = ""
    message: str
    history: list[dict[str, str]] = []


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "llm_enabled": bool(settings.resolved_gemini_api_key()),
        "llm_model": settings.resolved_gemini_model(),
    }


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/agents/key-guard/validate")
async def key_guard_validate(body: KeyGuardRequest) -> dict[str, Any]:
    AGENT_INVOCATIONS_TOTAL.labels(agent="key_guard").inc()
    return evaluate_key_guard(
        id_verification_status=body.id_verification_status,
        room_status=body.room_status,
        checked_out=body.checked_out,
    )


@app.post("/agents/dispatch/prioritize")
async def dispatch_prioritize() -> dict[str, Any]:
    AGENT_INVOCATIONS_TOTAL.labels(agent="dispatch_rank").inc()
    ranked = await prioritize_dirty_rooms()
    return {"ranked_count": len(ranked), "tasks": ranked}


@app.post("/agents/concierge/chat")
async def concierge_chat(body: ConciergeChatRequest) -> dict[str, Any]:
    AGENT_INVOCATIONS_TOTAL.labels(agent="concierge_chat").inc()
    return await handle_concierge_chat(
        booking_id=body.booking_id,
        guest_id=body.guest_id,
        room_number=body.room_number,
        message=body.message,
        history=body.history,
    )
