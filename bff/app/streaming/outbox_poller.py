"""Outbox fallback poller used when CDC_MODE=outbox instead of Debezium."""

import asyncio
import logging

from sqlalchemy import select

from app.config import settings
from app.db.models import CdcOutbox
from app.db.postgres import AsyncSessionLocal
from app.logging_config import log_event
from app.streaming.producer import publish_event

logger = logging.getLogger("hotel.bff.outbox")


async def outbox_poller_loop(stop_event: asyncio.Event) -> None:
    """Poll unpublished `cdc_outbox` rows and forward them to Redpanda."""
    if settings.CDC_MODE != "outbox":
        return

    log_event(logger, logging.INFO, "outbox_poller_started", "Running CDC fallback outbox poller")
    while not stop_event.is_set():
        try:
            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        select(CdcOutbox)
                        .where(CdcOutbox.published.is_(False))
                        .order_by(CdcOutbox.created_at.asc())
                        .limit(50)
                    )
                ).scalars().all()

                for row in rows:
                    ok = await publish_event(row.topic, row.payload, key=str(row.aggregate_id))
                    if ok:
                        row.published = True
                if rows:
                    await db.commit()
        except Exception as exc:
            log_event(logger, logging.WARNING, "outbox_poller_error", f"Outbox poll failed: {exc}")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            continue
