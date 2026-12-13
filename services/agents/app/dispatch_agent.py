"""
Dispatch Agent:
1. Ranks dirty/cleaning rooms by guest ETA so early arrivals get cleaned first.
2. Assigns housekeeping, kitchen, and amenities staff by lowest active shift load.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from app.tools import AsyncSessionLocal, assign_least_loaded_staff, publish_kafka_event

logger = logging.getLogger("hotel.agents.dispatch")


def compute_eta_priority(eta_at: datetime | None, now: datetime | None = None) -> int:
    """Pure priority scoring helper: earlier guest ETA -> higher score (40..100)."""
    if eta_at is None:
        return 45
    ref = now or datetime.now(timezone.utc)
    if eta_at.tzinfo is None:
        eta_at = eta_at.replace(tzinfo=timezone.utc)
    minutes_away = (eta_at - ref).total_seconds() / 60.0
    if minutes_away <= 30:
        return 100
    if minutes_away <= 90:
        return 85
    if minutes_away <= 180:
        return 70
    return 55


async def prioritize_dirty_rooms() -> list[dict[str, Any]]:
    """Re-rank all non-CLEAN housekeeping tasks by guest ETA and emit priority events."""
    now = datetime.now(timezone.utc)
    ranked: list[dict[str, Any]] = []

    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    """
                    SELECT
                        t.id AS task_id,
                        r.id AS room_id,
                        r.room_number,
                        r.status AS room_status,
                        b.eta_at,
                        t.assigned_staff_id
                    FROM tasks t
                    JOIN rooms r ON r.id = t.room_id
                    LEFT JOIN bookings b ON b.id = t.booking_id AND b.checked_out = false
                    WHERE t.status != 'DONE'
                    """
                )
            )
        ).mappings().all()

        for row in rows:
            score = compute_eta_priority(row["eta_at"], now)
            staff_id = row["assigned_staff_id"]
            staff_name = None
            if staff_id is None:
                staff = await assign_least_loaded_staff(["HOUSEKEEPING"])
                if staff:
                    staff_id = staff["id"]
                    staff_name = staff["staff_name"]

            await db.execute(
                text(
                    """
                    UPDATE tasks
                    SET priority_score = :score,
                        assigned_staff_id = COALESCE(assigned_staff_id, :staff_id),
                        updated_at = :now
                    WHERE id = :task_id
                    """
                ),
                {"score": score, "staff_id": staff_id, "now": now, "task_id": row["task_id"]},
            )
            item = {
                "task_id": str(row["task_id"]),
                "room_id": str(row["room_id"]),
                "room_number": row["room_number"],
                "priority_score": score,
                "guest_eta": row["eta_at"].isoformat() if row["eta_at"] else None,
                "assigned_staff": staff_name,
            }
            ranked.append(item)

        await db.commit()

    ranked.sort(key=lambda x: x["priority_score"], reverse=True)
    for item in ranked:
        await publish_kafka_event("housekeeping.priority", item, key=item["room_id"])
    return ranked


async def assign_staff_for_event(topic: str, payload: dict[str, Any]) -> None:
    """Auto-assign kitchen or amenities staff when new orders/bookings arrive."""
    if topic == "dining.order.placed" and payload.get("order_id"):
        staff = await assign_least_loaded_staff(["KITCHEN"])
        if staff:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    text("UPDATE orders SET assigned_staff_id = :sid WHERE id = :oid"),
                    {"sid": staff["id"], "oid": payload["order_id"]},
                )
                await db.commit()
    elif topic == "amenity.booked" and payload.get("facility_slug") in ("pool", "game_room"):
        await assign_least_loaded_staff(["AMENITIES"])
