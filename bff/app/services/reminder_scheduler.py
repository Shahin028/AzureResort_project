"""Checks upcoming amenity bookings and emits `amenity.reminder` 15 minutes before start."""

import asyncio
import logging
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.db.models import FacilityBooking, FacilitySlot
from app.db.postgres import AsyncSessionLocal
from app.logging_config import log_event
from app.streaming.producer import publish_event

logger = logging.getLogger("hotel.bff.reminders")


async def send_due_amenity_reminders() -> int:
    """Emit reminders for booked slots starting within the next 15 minutes."""
    now_local = datetime.now()
    today = date.today()
    sent_count = 0

    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(FacilityBooking)
                .join(FacilitySlot)
                .where(
                    FacilityBooking.status == "BOOKED",
                    FacilityBooking.reminder_sent.is_(False),
                    FacilitySlot.slot_date == today,
                )
            )
        ).scalars().all()

        for fb in rows:
            slot_dt = datetime.combine(fb.slot.slot_date, fb.slot.start_time)
            minutes_until = (slot_dt - now_local).total_seconds() / 60.0
            if 0 <= minutes_until <= 15:
                await publish_event(
                    "amenity.reminder",
                    {
                        "facility_booking_id": str(fb.id),
                        "booking_id": str(fb.booking_id) if fb.booking_id else None,
                        "guest_id": str(fb.guest_id),
                        "facility_slug": fb.slot.facility.slug,
                        "facility_name": fb.slot.facility.name,
                        "start_time": fb.slot.start_time.strftime("%H:%M"),
                        "minutes_until": round(minutes_until),
                        "sent_at": datetime.now(timezone.utc).isoformat(),
                    },
                    key=str(fb.guest_id),
                )
                fb.reminder_sent = True
                sent_count += 1

        if sent_count:
            await db.commit()
    return sent_count


async def reminder_scheduler_loop(stop_event: asyncio.Event) -> None:
    """Run reminder checks every 30 seconds."""
    while not stop_event.is_set():
        try:
            await send_due_amenity_reminders()
        except Exception as exc:
            log_event(logger, logging.WARNING, "reminder_scheduler_error", f"Reminder loop error: {exc}")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            continue
