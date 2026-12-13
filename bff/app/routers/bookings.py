"""Live room availability checking and atomic reservation endpoints."""

import asyncio
import logging
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import (
    BillingFolio,
    Booking,
    CdcOutbox,
    Guest,
    Room,
    Task,
)
from app.db.mongo import get_mongo_db
from app.db.postgres import AsyncSessionLocal, get_db
from app.db.redis_cache import (
    cache_get_json,
    cache_invalidate,
    cache_invalidate_prefix,
    cache_set_json,
    room_readiness_key,
)
from app.logging_config import log_event
from app.routers.ws import ws_manager
from app.services.pms_adapter import sync_checkin_to_pms
from app.services.security import (
    Principal,
    create_access_token,
    ensure_booking_access,
    require_auth,
)
from app.services.staff_assignment import assign_staff_inline
from app.streaming.producer import publish_event

router = APIRouter(prefix="/api/bookings", tags=["bookings"])
logger = logging.getLogger("hotel.bff.bookings")

# Base nightly rates & extra-guest supplements in INR paise (stored in *_cents columns)
NIGHTLY_RATE_CENTS: dict[str, int] = {
    "STANDARD": 450000,
    "DELUXE": 680000,
    "SUITE": 950000,
    "VILLA": 1400000,
}

EXTRA_GUEST_NIGHTLY_CENTS: dict[str, int] = {
    "STANDARD": 80000,
    "DELUXE": 110000,
    "SUITE": 150000,
    "VILLA": 200000,
}

MAX_GUESTS_BY_TYPE: dict[str, int] = {
    "STANDARD": 2,
    "DELUXE": 3,
    "SUITE": 4,
    "VILLA": 6,
}


def calculate_stay_pricing(
    room_type: str,
    nights: int,
    guests_count: int,
) -> tuple[int, int, int, int]:
    """Return (base_nightly, extra_per_guest, effective_nightly, total_cents)."""
    base_nightly = NIGHTLY_RATE_CENTS.get(room_type, 450000)
    extra_per_guest = EXTRA_GUEST_NIGHTLY_CENTS.get(room_type, 80000)
    extra_guests = max(0, guests_count - 1)
    effective_nightly = base_nightly + extra_guests * extra_per_guest
    return base_nightly, extra_per_guest, effective_nightly, effective_nightly * max(1, nights)


class ReserveRoomRequest(BaseModel):
    room_id: uuid.UUID
    check_in_date: date
    check_out_date: date
    guests_count: int = Field(default=1, ge=1, le=20)


def check_room_availability(
    room: Room,
    active_bookings: list[Booking],
    check_in_date: date,
    check_out_date: date,
    today_utc: date | None = None,
    guests_count: int = 1,
) -> tuple[bool, str | None]:
    """
    Determine whether a room can be reserved for [check_in_date, check_out_date) and party size.
    A room is unavailable if an active booking overlaps the requested dates, if the room is
    currently OCCUPIED for a window covering today, or if guests_count exceeds room max capacity.
    """
    today = today_utc or datetime.now(timezone.utc).date()

    for b in active_bookings:
        if b.room_id != room.id or b.checked_out or b.status in ("CANCELLED", "CHECKED_OUT"):
            continue
        b_start = b.eta_at.date()
        b_end = max(b.check_out_at.date(), b_start + timedelta(days=1))
        if b_start < check_out_date and b_end > check_in_date:
            return False, f"Booked ({b_start.isoformat()} to {b_end.isoformat()})"

    if room.status == "OCCUPIED" and check_in_date <= today < check_out_date:
        return False, "Currently occupied"

    max_guests = MAX_GUESTS_BY_TYPE.get(getattr(room, "room_type", "STANDARD"), 2)
    if guests_count > max_guests:
        return False, f"Max {max_guests} guests allowed in {room.room_type}"

    return True, None


def _fire_and_forget(awaitable) -> None:
    async def _runner() -> None:
        try:
            await awaitable
        except Exception as exc:
            logger.warning("Background task error: %s", exc)

    asyncio.create_task(_runner())


@router.get("/rooms/availability")
async def list_room_availability(
    response: Response,
    check_in_date: date = Query(...),
    check_out_date: date = Query(...),
    room_type: str | None = Query(default=None),
    guests_count: int = Query(default=1, ge=1, le=20),
    _principal: Principal = Depends(require_auth),
) -> dict:
    """Return every room with live bookability for the requested date range and party size."""
    response.headers["Cache-Control"] = "no-store"
    if check_out_date <= check_in_date:
        raise HTTPException(status_code=400, detail="Check-out date must be after check-in date")

    normalized_type = room_type.strip().upper() if room_type else None
    cache_key = (
        f"room:availability:{normalized_type or 'ALL'}:"
        f"{check_in_date.isoformat()}:{check_out_date.isoformat()}:{guests_count}"
    )
    cached = await cache_get_json("room_availability", cache_key)
    if cached is not None:
        return cached

    async def _fetch_rooms():
        async with AsyncSessionLocal() as s1:
            stmt = select(Room).order_by(Room.room_number.asc())
            if normalized_type:
                stmt = stmt.where(Room.room_type == normalized_type)
            return (await s1.execute(stmt)).scalars().all()

    async def _fetch_active_bookings():
        async with AsyncSessionLocal() as s2:
            return (
                await s2.execute(
                    select(Booking).where(
                        Booking.checked_out.is_(False),
                        Booking.status.notin_(["CANCELLED", "CHECKED_OUT"]),
                    )
                )
            ).scalars().all()

    rooms, active_bookings = await asyncio.gather(_fetch_rooms(), _fetch_active_bookings())

    items = []
    for r in rooms:
        available, reason = check_room_availability(
            r, active_bookings, check_in_date, check_out_date, guests_count=guests_count
        )
        base_rate, extra_rate, effective_rate, _ = calculate_stay_pricing(
            r.room_type, 1, guests_count
        )
        items.append(
            {
                "id": str(r.id),
                "room_number": r.room_number,
                "floor": r.floor,
                "room_type": r.room_type,
                "status": r.status,
                "available": available,
                "unavailable_reason": reason,
                "base_nightly_rate_cents": base_rate,
                "extra_guest_rate_cents": extra_rate,
                "nightly_rate_cents": effective_rate,
                "max_guests": MAX_GUESTS_BY_TYPE.get(r.room_type, 2),
            }
        )

    payload = {
        "check_in_date": check_in_date.isoformat(),
        "check_out_date": check_out_date.isoformat(),
        "nights": (check_out_date - check_in_date).days,
        "rooms": items,
    }
    await cache_set_json("room_availability", cache_key, payload, ttl_seconds=15)
    return payload


@router.post("/reserve")
async def reserve_specific_room(
    body: ReserveRoomRequest,
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Atomically reserve a specific free room for the requested dates, charge the folio,
    dispatch housekeeping cleaning & inspection instructions, and refresh the guest JWT.
    """
    if principal.role != "GUEST":
        raise HTTPException(status_code=403, detail="Only guest accounts can reserve rooms")
    if body.check_out_date <= body.check_in_date:
        raise HTTPException(status_code=400, detail="Check-out date must be after check-in date")

    guest_id = uuid.UUID(principal.sub)

    async def _fetch_guest():
        async with AsyncSessionLocal() as s1:
            return (await s1.execute(select(Guest).where(Guest.id == guest_id))).scalar_one_or_none()

    # Lock the target room row while concurrently reading guest profile
    guest, room_res = await asyncio.gather(
        _fetch_guest(),
        db.execute(select(Room).where(Room.id == body.room_id).with_for_update()),
    )
    room = room_res.scalar_one_or_none()
    if not guest:
        raise HTTPException(status_code=404, detail="Guest profile not found")
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    existing_bookings = (
        await db.execute(
            select(Booking).where(
                Booking.room_id == room.id,
                Booking.checked_out.is_(False),
                Booking.status.notin_(["CANCELLED", "CHECKED_OUT"]),
            )
        )
    ).scalars().all()

    available, reason = check_room_availability(
        room,
        existing_bookings,
        body.check_in_date,
        body.check_out_date,
        guests_count=body.guests_count,
    )
    if not available:
        status_code = 400 if reason and "Max" in reason else 409
        raise HTTPException(
            status_code=status_code,
            detail=f"Room {room.room_number} cannot be booked: {reason}",
        )

    now = datetime.now(timezone.utc)
    today = now.date()
    eta_at = (
        now + timedelta(minutes=20)
        if body.check_in_date <= today
        else datetime.combine(body.check_in_date, time(14, 0), tzinfo=timezone.utc)
    )
    check_out_at = datetime.combine(body.check_out_date, time(11, 0), tzinfo=timezone.utc)
    nights = max(1, (body.check_out_date - body.check_in_date).days)
    _, _, effective_nightly, total_cents = calculate_stay_pricing(
        room.room_type, nights, body.guests_count
    )

    assigned_staff = await assign_staff_inline(db, ["HOUSEKEEPING"])

    booking_id = uuid.uuid4()
    booking_ref = f"RESORT-{room.room_number}-{secrets.token_hex(2).upper()}"
    booking = Booking(
        id=booking_id,
        booking_ref=booking_ref,
        guest_id=guest.id,
        room_id=room.id,
        eta_at=eta_at,
        check_out_at=check_out_at,
        checked_in=False,
        checked_out=False,
        status="CONFIRMED",
        digital_key_jti=None,
        digital_key_token=None,
        digital_key_expires_at=None,
    )
    db.add(booking)
    await db.flush([booking])

    db.add(
        BillingFolio(
            booking_id=booking_id,
            description=(
                f"{room.room_type} Room {room.room_number} "
                f"({nights} night{'s' if nights > 1 else ''}, "
                f"{body.guests_count} guest{'s' if body.guests_count > 1 else ''} @ ₹{effective_nightly / 100:,.2f}/night)"
            ),
            category="ROOM",
            amount_cents=total_cents,
        )
    )

    # On checkout, rooms become DIRTY. When a guest books an upcoming arrival within 24h
    # (today/tomorrow), a CLEAN room enters PRE_CHECK; future bookings (>1 day ahead) or
    # currently OCCUPIED rooms keep their live physical status untouched until turnover/arrival.
    is_near_arrival = body.check_in_date <= now.date() + timedelta(days=1)
    needs_turnover = room.status in ("DIRTY", "CLEANING")
    if is_near_arrival and room.status == "CLEAN":
        room.status = "PRE_CHECK"
    room.updated_at = now
    if is_near_arrival:
        task = Task(
            id=uuid.uuid4(),
            room_id=room.id,
            booking_id=booking_id,
            assigned_staff_id=assigned_staff.id if assigned_staff else None,
            task_type="HOUSEKEEPING" if needs_turnover else "PRE_CHECKIN",
            priority_score=95,
            status="PENDING",
            notes=(
                (
                    f"Turnover clean & inspect Room {room.room_number} for {guest.full_name} "
                    if needs_turnover
                    else f"Pre-check & refresh Room {room.room_number} before {guest.full_name} moves in "
                )
                + f"({body.check_in_date.isoformat()} to {body.check_out_date.isoformat()})"
            ),
            created_at=now,
            updated_at=now,
        )
        db.add(task)
    else:
        task = None

    if settings.CDC_MODE == "outbox":
        db.add(
            CdcOutbox(
                aggregate_type="room",
                aggregate_id=room.id,
                topic="db.rooms",
                payload={
                    "op": "u",
                    "after": {
                        "id": str(room.id),
                        "room_number": room.room_number,
                        "status": room.status,
                    },
                },
            )
        )

    await db.commit()
    await asyncio.gather(
        cache_invalidate(room_readiness_key(str(room.id))),
        cache_invalidate_prefix("room:availability:"),
    )

    if guest.id_verification_status == "ID_VERIFIED":
        _fire_and_forget(sync_checkin_to_pms(booking))

    if task:
        await ws_manager.broadcast(
            "staff:housekeeping",
            {
                "type": "housekeeping_priority",
                "task_id": str(task.id),
                "room_id": str(room.id),
                "room_number": room.room_number,
                "priority_score": task.priority_score,
                "assigned_staff": assigned_staff.staff_name if assigned_staff else None,
            },
        )
        _fire_and_forget(
            publish_event(
                "housekeeping.priority",
                {
                    "task_id": str(task.id),
                    "room_id": str(room.id),
                    "room_number": room.room_number,
                    "booking_id": str(booking.id),
                    "priority_score": task.priority_score,
                },
                key=str(room.id),
            )
        )
    await ws_manager.broadcast(
        "staff:housekeeping",
        {
            "type": "room_status_changed",
            "room_id": str(room.id),
            "room_number": room.room_number,
            "status": room.status,
            "updated_at": now.isoformat(),
        },
    )

    log_event(
        logger,
        logging.INFO,
        "room_reserved",
        f"Reserved Room {room.room_number} ({booking_ref}) and dispatched housekeeping",
        booking_id=str(booking.id),
        room_number=room.room_number,
        nights=nights,
    )

    refreshed_token = create_access_token(
        {
            "sub": str(guest.id),
            "role": "GUEST",
            "booking_id": str(booking.id),
            "booking_ref": booking.booking_ref,
        }
    )

    return {
        "access_token": refreshed_token,
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "room_id": str(room.id),
        "room_number": room.room_number,
        "room_type": room.room_type,
        "room_status": room.status,
        "nights": nights,
        "total_cents": total_cents,
        "assigned_staff_name": assigned_staff.staff_name if assigned_staff else None,
        "id_verification_status": guest.id_verification_status,
    }


LATE_CHECKOUT_FEES_CENTS: dict[str, int] = {
    "11:00": 0,
    "14:00": 100000,   # ₹1,000.00 until 2:00 PM
    "17:00": 200000,   # ₹2,000.00 until 5:00 PM
}


class ModifyStayRequest(BaseModel):
    add_days: int | None = Field(default=None, ge=-30, le=30)
    new_check_out_date: date | None = None
    late_checkout_until: str | None = Field(default=None, max_length=8)  # "11:00" | "14:00" | "17:00"
    notes: str = Field(default="", max_length=250)


def compute_stay_modification(
    check_in_date: date,
    old_check_out_date: date,
    per_night_cents: int,
    add_days: int | None = None,
    new_check_out_date: date | None = None,
    late_checkout_until: str | None = None,
) -> tuple[date, int, int, int, int]:
    """
    Compute (target_check_out_date, delta_nights, delta_room_cents, late_fee_cents, checkout_hour).
    Raises ValueError for invalid date adjustments.
    """
    if add_days is not None:
        target_date = old_check_out_date + timedelta(days=add_days)
    elif new_check_out_date is not None:
        target_date = new_check_out_date
    else:
        target_date = old_check_out_date

    if target_date <= check_in_date:
        raise ValueError("Check-out date must be at least 1 night after check-in date.")

    delta_nights = (target_date - old_check_out_date).days
    delta_room_cents = delta_nights * per_night_cents

    checkout_hour = 11
    late_fee_cents = 0
    if late_checkout_until:
        slot = late_checkout_until.strip()
        if slot not in LATE_CHECKOUT_FEES_CENTS:
            raise ValueError("Late checkout slot must be '11:00', '14:00', or '17:00'.")
        checkout_hour = int(slot.split(":")[0])
        late_fee_cents = LATE_CHECKOUT_FEES_CENTS[slot]

    if delta_nights == 0 and late_fee_cents == 0 and not late_checkout_until:
        raise ValueError("Specify add_days, a new check-out date, or a late checkout time.")

    return target_date, delta_nights, delta_room_cents, late_fee_cents, checkout_hour


@router.post("/{booking_id}/modify-stay")
async def modify_booking_checkout(
    booking_id: uuid.UUID,
    body: ModifyStayRequest,
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Extend/change check-out date or add same-day late checkout and update the billing folio."""
    ensure_booking_access(principal, str(booking_id))
    now = datetime.now(timezone.utc)

    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id).with_for_update())
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if booking.checked_out or booking.status in ("CHECKED_OUT", "CANCELLED"):
        raise HTTPException(status_code=400, detail="Checked-out or cancelled stay cannot be modified")

    room = booking.room
    old_check_in = booking.eta_at.date()
    old_check_out = max(booking.check_out_at.date(), old_check_in + timedelta(days=1))
    old_nights = max(1, (old_check_out - old_check_in).days)

    folio_rows = (
        await db.execute(select(BillingFolio).where(BillingFolio.booking_id == booking.id))
    ).scalars().all()
    room_folio_sum = sum(r.amount_cents for r in folio_rows if r.category == "ROOM")
    inferred_per_night = (
        round(room_folio_sum / old_nights)
        if room_folio_sum > 0
        else NIGHTLY_RATE_CENTS.get(room.room_type, 450000)
    )

    try:
        target_date, delta_nights, delta_room_cents, late_fee_cents, checkout_hour = (
            compute_stay_modification(
                check_in_date=old_check_in,
                old_check_out_date=old_check_out,
                per_night_cents=inferred_per_night,
                add_days=body.add_days,
                new_check_out_date=body.new_check_out_date,
                late_checkout_until=body.late_checkout_until,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Verify extending into future dates doesn't overlap another booking for this room
    if target_date > old_check_out:
        other_bookings = (
            await db.execute(
                select(Booking).where(
                    Booking.room_id == booking.room_id,
                    Booking.id != booking.id,
                    Booking.checked_out.is_(False),
                )
            )
        ).scalars().all()
        for other in other_bookings:
            if other.status in ("CANCELLED", "CHECKED_OUT"):
                continue
            o_start = other.eta_at.date()
            o_end = max(other.check_out_at.date(), o_start + timedelta(days=1))
            if o_start < target_date and o_end > old_check_out:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Room {room.room_number} is already reserved from "
                        f"{o_start.isoformat()} to {o_end.isoformat()}."
                    ),
                )

    booking.check_out_at = datetime.combine(target_date, time(checkout_hour, 0), tzinfo=timezone.utc)
    if delta_room_cents != 0:
        if delta_nights > 0:
            desc = (
                f"Stay extended (+{delta_nights} night{'s' if delta_nights > 1 else ''}: "
                f"{old_check_out.isoformat()} to {target_date.isoformat()} @ ₹{inferred_per_night / 100:,.2f}/night)"
            )
        else:
            desc = (
                f"Stay shortened ({abs(delta_nights)} night{'s' if abs(delta_nights) > 1 else ''}: "
                f"{target_date.isoformat()} to {old_check_out.isoformat()} @ ₹{inferred_per_night / 100:,.2f}/night credit)"
            )
        db.add(
            BillingFolio(
                booking_id=booking.id,
                description=desc,
                category="ROOM",
                amount_cents=delta_room_cents,
            )
        )

    if late_fee_cents > 0:
        db.add(
            BillingFolio(
                booking_id=booking.id,
                description=f"Late checkout until {checkout_hour:02d}:00 ({target_date.isoformat()})",
                category="SERVICE",
                amount_cents=late_fee_cents,
            )
        )

    assigned_staff = await assign_staff_inline(db, ["CONCIERGE", "HOUSEKEEPING"])
    await db.commit()
    await cache_invalidate_prefix("room:availability:")

    # Record confirmation in MongoDB service_requests so Live Request Tracker shows the change
    summary_parts: list[str] = []
    if delta_nights != 0:
        summary_parts.append(
            f"Checkout changed {old_check_out.isoformat()} -> {target_date.isoformat()} "
            f"({'+' if delta_room_cents > 0 else ''}₹{delta_room_cents / 100:,.2f})"
        )
    if late_fee_cents > 0:
        summary_parts.append(
            f"Late checkout until {checkout_hour:02d}:00 (+₹{late_fee_cents / 100:,.2f})"
        )
    if body.notes.strip():
        summary_parts.append(body.notes.strip())
    summary_text = " • ".join(summary_parts) or f"Checkout updated to {target_date.isoformat()}"

    try:
        mongo = get_mongo_db()
        await mongo.service_requests.insert_one(
            {
                "booking_id": str(booking.id),
                "guest_id": str(booking.guest_id),
                "room_number": room.room_number,
                "category": "LATE_CHECKOUT",
                "description": summary_text,
                "status": "DONE",
                "assigned_staff_id": str(assigned_staff.id) if assigned_staff else None,
                "assigned_staff_name": assigned_staff.staff_name if assigned_staff else "Concierge Desk",
                "created_at": now,
                "updated_at": now,
            }
        )
    except Exception as exc:
        logger.warning("Could not write modify-stay log to MongoDB: %s", exc)

    total_change_cents = delta_room_cents + late_fee_cents
    await ws_manager.broadcast(
        f"guest:{booking.id}",
        {
            "type": "stay_modified",
            "booking_id": str(booking.id),
            "check_out_date": target_date.isoformat(),
            "delta_cents": total_change_cents,
        },
    )
    await ws_manager.broadcast(
        "staff:housekeeping",
        {
            "type": "room_status_changed",
            "room_id": str(room.id),
            "room_number": room.room_number,
            "status": room.status,
            "updated_at": now.isoformat(),
        },
    )

    return {
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "room_number": room.room_number,
        "old_check_out_date": old_check_out.isoformat(),
        "new_check_out_date": target_date.isoformat(),
        "checkout_hour": checkout_hour,
        "delta_nights": delta_nights,
        "delta_room_cents": delta_room_cents,
        "late_fee_cents": late_fee_cents,
        "total_change_cents": total_change_cents,
        "per_night_cents": inferred_per_night,
        "summary": summary_text,
    }
