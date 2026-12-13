"""Shared DB, Kafka, and BFF GraphQL tool-calling helpers for Agents."""

import json
import logging
from datetime import date, timedelta
from typing import Any

import httpx
from aiokafka import AIOKafkaProducer
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

logger = logging.getLogger("hotel.agents.tools")

def _async_pg_config(raw_url: str) -> tuple[str, dict]:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    connect_args: dict = {}
    if "supabase" in url.lower():
        connect_args["ssl"] = "require"
        connect_args["statement_cache_size"] = 0
    return url, connect_args


_pg_url, _pg_connect_args = _async_pg_config(settings.DATABASE_URL)
engine = create_async_engine(
    _pg_url,
    pool_pre_ping=False,
    pool_size=2,
    max_overflow=1,
    pool_recycle=300,
    connect_args=_pg_connect_args,
)
AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

_mongo_client: AsyncIOMotorClient | None = None
_producer: AIOKafkaProducer | None = None


def get_mongo_db() -> AsyncIOMotorDatabase:
    global _mongo_client
    if _mongo_client is None:
        _mongo_client = AsyncIOMotorClient(settings.MONGO_URI)
    return _mongo_client[settings.MONGO_DB]


async def close_clients() -> None:
    global _mongo_client, _producer
    if _producer is not None:
        try:
            await _producer.stop()
        finally:
            _producer = None
    if _mongo_client is not None:
        _mongo_client.close()
        _mongo_client = None


async def publish_kafka_event(topic: str, payload: dict[str, Any], key: str | None = None) -> None:
    global _producer
    try:
        if _producer is None:
            _producer = AIOKafkaProducer(
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                value_serializer=lambda v: json.dumps(v, default=str).encode("utf-8"),
                key_serializer=lambda k: k.encode("utf-8") if k else None,
            )
            await _producer.start()
        await _producer.send_and_wait(topic, value=payload, key=key)
    except Exception as exc:
        logger.warning("Kafka publish failed (%s): %s", topic, exc)


async def bff_graphql(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Tool transport calling the BFF GraphQL API so all mutations preserve invariants."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.post(
            f"{settings.BFF_URL}/graphql",
            headers={"X-Internal-Service-Key": settings.INTERNAL_SERVICE_KEY},
            json={"query": query, "variables": variables or {}},
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("errors"):
            raise ValueError(body["errors"][0].get("message", "GraphQL tool error"))
        return body["data"]


async def tool_check_availability(
    slot_date: str | None = None,
    facility_slug: str | None = None,
) -> list[dict[str, Any]]:
    """Tool: Check resort facility availability via BFF GraphQL."""
    target_date = slot_date or date.today().isoformat()
    data = await bff_graphql(
        """query($d: Date!) {
          facilities(slotDate: $d) {
            id slug name category capacity priceCents liveStatus occupancyPct
            slots { id slotDate startTime endTime bookedCount capacity availableSpots }
          }
        }""",
        {"d": target_date},
    )
    facs = data["facilities"]
    if facility_slug:
        return [f for f in facs if f["slug"] == facility_slug]
    return facs


async def tool_create_booking(
    slot_id: str,
    guest_id: str,
    booking_id: str | None = None,
    guests_count: int = 1,
) -> dict[str, Any]:
    """Tool: Atomically book a facility slot via BFF GraphQL."""
    data = await bff_graphql(
        """mutation($slotId: UUID!, $guestId: UUID!, $bookingId: UUID, $guestsCount: Int!) {
          bookFacilitySlot(slotId: $slotId, guestId: $guestId, bookingId: $bookingId, guestsCount: $guestsCount) {
            id facilitySlug facilityName slotDate startTime endTime guestsCount status
          }
        }""",
        {
            "slotId": slot_id,
            "guestId": guest_id,
            "bookingId": booking_id or None,
            "guestsCount": max(1, int(guests_count)),
        },
    )
    return data["bookFacilitySlot"]


async def tool_place_order(
    booking_id: str,
    guest_id: str,
    room_number: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Tool: Place an in-room dining order via BFF GraphQL."""
    data = await bff_graphql(
        """mutation($input: PlaceOrderInput!) {
          placeDiningOrder(input: $input) {
            id status totalCents
          }
        }""",
        {
            "input": {
                "bookingId": booking_id,
                "guestId": guest_id,
                "roomNumber": room_number,
                "items": items,
            }
        },
    )
    return data["placeDiningOrder"]


async def tool_get_menu_and_prefs(guest_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if guest_id:
        data = await bff_graphql(
            """query($gid: UUID!) {
              menuItems { id name category description priceCents dietaryTags inStock }
              guestPreferences(guestId: $gid) { dietaryRestrictions allergies notes }
            }""",
            {"gid": guest_id},
        )
        return data["menuItems"], data.get("guestPreferences")

    data = await bff_graphql(
        """query {
          menuItems { id name category description priceCents dietaryTags inStock }
        }"""
    )
    return data["menuItems"], None


async def tool_get_room_inventory_and_rates(
    check_in_date: str | None = None,
    check_out_date: str | None = None,
    guests_count: int = 1,
    room_type: str | None = None,
) -> dict[str, Any]:
    """Fetch live room availability and INR rates from the BFF."""
    today = date.today()
    ci = check_in_date or today.isoformat()
    co = check_out_date or (today + timedelta(days=2)).isoformat()
    params: dict[str, Any] = {
        "check_in_date": ci,
        "check_out_date": co,
        "guests_count": max(1, min(6, int(guests_count))),
    }
    if room_type:
        params["room_type"] = room_type.upper()

    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(
            f"{settings.BFF_URL}/api/bookings/rooms/availability",
            headers={"X-Internal-Service-Key": settings.INTERNAL_SERVICE_KEY},
            params=params,
        )
        resp.raise_for_status()
        rooms = resp.json().get("rooms", [])

    # Return safe guest-facing availability summary (never internal housekeeping/PII fields)
    return {
        "check_in": ci,
        "check_out": co,
        "guests_count": params["guests_count"],
        "rooms": [
            {
                "room_number": r["room_number"],
                "floor": r["floor"],
                "room_type": r["room_type"],
                "available": r["available"],
                "unavailable_reason": r.get("unavailable_reason"),
                "base_nightly_inr": (r.get("base_nightly_rate_cents") or r["nightly_rate_cents"]) / 100,
                "extra_guest_inr": (r.get("extra_guest_rate_cents") or 0) / 100,
                "effective_nightly_inr": r["nightly_rate_cents"] / 100,
                "max_guests": r["max_guests"],
            }
            for r in rooms
        ],
    }


async def tool_get_guest_stay(booking_id: str) -> dict[str, Any] | None:
    """Fetch current guest stay status and itemized INR billing summary from Postgres."""
    if not booking_id:
        return None
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    """
                    SELECT
                        b.id::text AS booking_id,
                        b.booking_ref,
                        b.status AS booking_status,
                        b.checked_in,
                        b.checked_out,
                        b.eta_at,
                        b.check_out_at,
                        b.digital_key_jti IS NOT NULL AS has_digital_key,
                        r.room_number,
                        r.room_type,
                        r.status AS room_status
                    FROM bookings b
                    JOIN rooms r ON r.id = b.room_id
                    WHERE b.id = CAST(:bid AS uuid)
                    """
                ),
                {"bid": booking_id},
            )
        ).mappings().first()
        if not row:
            return None

        folio_rows = (
            await db.execute(
                text(
                    """
                    SELECT description, category, amount_cents
                    FROM billing_folios
                    WHERE booking_id = CAST(:bid AS uuid)
                    ORDER BY created_at ASC
                    """
                ),
                {"bid": booking_id},
            )
        ).mappings().all()
        paid_cents = (
            await db.execute(
                text(
                    """
                    SELECT COALESCE(SUM(amount_cents), 0)
                    FROM payments
                    WHERE booking_id = CAST(:bid AS uuid) AND status = 'PAID'
                    """
                ),
                {"bid": booking_id},
            )
        ).scalar_one()

    total_cents = sum(int(f["amount_cents"]) for f in folio_rows)
    balance_cents = max(0, total_cents - int(paid_cents or 0))
    return {
        "booking_ref": row["booking_ref"],
        "booking_status": row["booking_status"],
        "room_number": row["room_number"],
        "room_type": row["room_type"],
        "room_status": row["room_status"],
        "checked_in": bool(row["checked_in"]),
        "checked_out": bool(row["checked_out"]),
        "has_digital_key": bool(row["has_digital_key"]),
        "folio_total_inr": total_cents / 100,
        "paid_inr": int(paid_cents or 0) / 100,
        "balance_due_inr": balance_cents / 100,
        "folio_items": [
            {
                "category": f["category"],
                "description": f["description"],
                "amount_inr": int(f["amount_cents"]) / 100,
            }
            for f in folio_rows
        ],
    }


async def assign_least_loaded_staff(roles: list[str]) -> dict[str, str] | None:
    """Pick active staff in matching role(s) with lowest active_load and increment it."""
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    """
                    SELECT id, staff_name, role
                    FROM staff_shifts
                    WHERE is_active = true AND role = ANY(:roles)
                    ORDER BY active_load ASC, staff_name ASC
                    LIMIT 1
                    """
                ),
                {"roles": roles},
            )
        ).mappings().first()
        if not row:
            return None

        await db.execute(
            text("UPDATE staff_shifts SET active_load = active_load + 1 WHERE id = :sid"),
            {"sid": row["id"]},
        )
        await db.commit()
        return {
            "id": str(row["id"]),
            "staff_name": row["staff_name"],
            "role": row["role"],
        }
