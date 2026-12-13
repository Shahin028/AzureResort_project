"""FastAPI BFF entrypoint with Strawberry GraphQL, REST routes, Prometheus, and health."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from strawberry.fastapi import GraphQLRouter

from app.config import settings
from app.db.mongo import close_mongo_client, get_mongo_db, init_mongo_indexes
from app.db.postgres import AsyncSessionLocal, init_db
from app.db.redis_cache import close_redis, get_redis
from app.graphql.schema import get_graphql_context, schema
from app.logging_config import log_event, setup_logging
from app.metrics import HTTP_REQUEST_DURATION_SECONDS
from app.routers import alerts, auth, billing, bookings, checkin, concierge, keys, pms, ws
from app.services.pms_adapter import pms_reconciliation_loop
from app.services.reminder_scheduler import reminder_scheduler_loop
from app.services.sla_monitor import sla_monitor_loop
from app.streaming.consumer import kafka_consumer_loop
from app.streaming.debezium_setup import ensure_debezium_connector
from app.streaming.outbox_poller import outbox_poller_loop
from app.streaming.producer import start_producer, stop_producer

logger = setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await init_mongo_indexes()
    await start_producer()
    await ensure_debezium_connector()

    stop_event = asyncio.Event()
    tasks = [
        asyncio.create_task(sla_monitor_loop(stop_event)),
        asyncio.create_task(kafka_consumer_loop(stop_event)),
        asyncio.create_task(outbox_poller_loop(stop_event)),
        asyncio.create_task(reminder_scheduler_loop(stop_event)),
        asyncio.create_task(pms_reconciliation_loop(stop_event)),
    ]
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))
    log_event(logger, logging.INFO, "bff_started", "Hotel & Resort BFF started")
    try:
        yield
    finally:
        stop_event.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await stop_producer()
        await close_redis()
        await close_mongo_client()
        log_event(logger, logging.INFO, "bff_stopped", "Hotel & Resort BFF stopped")


app = FastAPI(
    title="Hotel & Resort BFF",
    version="0.3.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def prometheus_latency_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    if request.url.path != "/metrics":
        HTTP_REQUEST_DURATION_SECONDS.labels(
            method=request.method,
            path=request.url.path,
            status_code=str(response.status_code),
        ).observe(elapsed)
    return response


@app.get("/health", tags=["ops"])
async def health_check() -> dict:
    """Verify live connectivity to PostgreSQL, MongoDB, and Redis concurrently."""

    async def _check_pg() -> bool:
        try:
            async with AsyncSessionLocal() as db:
                await db.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def _check_mongo() -> bool:
        try:
            await get_mongo_db().command("ping")
            return True
        except Exception:
            return False

    async def _check_redis() -> bool:
        try:
            return bool(await get_redis().ping())
        except Exception:
            return False

    pg_ok, mongo_ok, redis_ok = await asyncio.gather(
        _check_pg(), _check_mongo(), _check_redis()
    )

    status = "ok" if (pg_ok and mongo_ok and redis_ok) else "degraded"
    return {
        "status": status,
        "postgres": pg_ok,
        "mongodb": mongo_ok,
        "redis": redis_ok,
    }


@app.get("/metrics", tags=["ops"])
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


graphql_app = GraphQLRouter(schema, context_getter=get_graphql_context)
app.include_router(graphql_app, prefix="/graphql")
app.include_router(auth.router)
app.include_router(bookings.router)
app.include_router(billing.router)
app.include_router(checkin.router)
app.include_router(keys.router)
app.include_router(alerts.router)
app.include_router(ws.router)
app.include_router(pms.router)
app.include_router(concierge.router)
