"""Background SLA & pool occupancy collector feeding Prometheus gauges."""

import asyncio
import logging
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.config import settings
from app.db.models import Facility, FacilitySlot, Order
from app.db.mongo import get_mongo_db
from app.db.postgres import AsyncSessionLocal
from app.logging_config import log_event
from app.metrics import (
    ORDER_OLDEST_UNACCEPTED_SECONDS,
    ORDER_UNACCEPTED_THRESHOLD_MINUTES,
    POOL_OCCUPANCY_RATIO,
    SERVICE_REQUEST_OLDEST_UNASSIGNED_SECONDS,
    SERVICE_UNASSIGNED_THRESHOLD_MINUTES,
)

logger = logging.getLogger("hotel.bff.sla")


async def refresh_sla_metrics_once() -> None:
    """Compute live SLA ages and pool occupancy ratio for Prometheus alert rules."""
    SERVICE_UNASSIGNED_THRESHOLD_MINUTES.set(settings.SERVICE_UNASSIGNED_ALERT_MINUTES)
    ORDER_UNACCEPTED_THRESHOLD_MINUTES.set(settings.ORDER_UNACCEPTED_ALERT_MINUTES)

    now = datetime.now(timezone.utc)

    # 1. Oldest unassigned service request in MongoDB
    try:
        mongo = get_mongo_db()
        oldest_req = await mongo.service_requests.find_one(
            {"status": "OPEN"},
            sort=[("created_at", 1)],
        )
        if oldest_req and oldest_req.get("created_at"):
            created_at = oldest_req["created_at"]
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            age_sec = max(0.0, (now - created_at).total_seconds())
            SERVICE_REQUEST_OLDEST_UNASSIGNED_SECONDS.set(age_sec)
        else:
            SERVICE_REQUEST_OLDEST_UNASSIGNED_SECONDS.set(0.0)
    except Exception as exc:
        log_event(logger, logging.WARNING, "sla_mongo_error", f"Mongo SLA poll failed: {exc}")

    # 2. Oldest PLACED dining order & Swimming Pool occupancy in PostgreSQL
    try:
        async with AsyncSessionLocal() as db:
            oldest_order_res = await db.execute(
                select(Order.created_at)
                .where(Order.status == "PLACED")
                .order_by(Order.created_at.asc())
                .limit(1)
            )
            oldest_order_ts = oldest_order_res.scalar_one_or_none()
            if oldest_order_ts:
                if oldest_order_ts.tzinfo is None:
                    oldest_order_ts = oldest_order_ts.replace(tzinfo=timezone.utc)
                ORDER_OLDEST_UNACCEPTED_SECONDS.set(
                    max(0.0, (now - oldest_order_ts).total_seconds())
                )
            else:
                ORDER_OLDEST_UNACCEPTED_SECONDS.set(0.0)

            pool_res = await db.execute(select(Facility).where(Facility.slug == "pool"))
            pool = pool_res.scalar_one_or_none()
            if pool:
                today = date.today()
                slots_res = await db.execute(
                    select(FacilitySlot).where(
                        FacilitySlot.facility_id == pool.id,
                        FacilitySlot.slot_date == today,
                    )
                )
                slots = slots_res.scalars().all()
                ratios = [
                    (s.booked_count / s.capacity) for s in slots if s.capacity > 0
                ]
                POOL_OCCUPANCY_RATIO.set(max(ratios) if ratios else 0.0)
    except Exception as exc:
        log_event(logger, logging.WARNING, "sla_pg_error", f"Postgres SLA poll failed: {exc}")


async def sla_monitor_loop(stop_event: asyncio.Event) -> None:
    """Periodic loop updating Prometheus gauges every 10 seconds."""
    while not stop_event.is_set():
        await refresh_sla_metrics_once()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            continue
