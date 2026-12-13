"""Async GraphQL domain resolvers backed by PostgreSQL, MongoDB, and Redis."""

import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone

from bson import ObjectId
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.config import settings
from app.db.models import (
    BillingFolio,
    Booking,
    CdcOutbox,
    Facility,
    FacilityBooking,
    FacilitySlot,
    Guest,
    MenuItem,
    Order,
    OrderItem,
    Payment,
    Room,
    StaffShift,
    Task,
)
from app.db.mongo import get_mongo_db
from app.db.postgres import AsyncSessionLocal
from app.db.redis_cache import (
    MENU_OUT_OF_STOCK_KEY,
    cache_get_json,
    cache_invalidate,
    cache_invalidate_prefix,
    cache_set_json,
    facility_availability_key,
    room_readiness_key,
)
from app.graphql.types import (
    BookingStayType,
    ChatMessageType,
    CheckoutResultType,
    DiningOrderType,
    FacilityBookingType,
    FacilitySlotType,
    FacilityType,
    FolioLineType,
    GuestPreferencesType,
    GuestType,
    HousekeepingTaskType,
    MenuItemType,
    OrderItemType,
    PaymentLineType,
    PlaceOrderInput,
    RoomType,
    ServiceRequestInput,
    ServiceRequestType,
    SlotReservationType,
    StaffShiftType,
)
from app.logging_config import log_event
from app.routers.ws import ws_manager
from app.services.key_service import issue_digital_key_if_eligible
from app.services.pms_adapter import sync_checkout_to_pms
from app.services.sla_monitor import refresh_sla_metrics_once
from app.services.staff_assignment import assign_staff_inline, roles_for_service_category
from app.streaming.producer import publish_event

logger = logging.getLogger("hotel.bff.resolvers")


def _bg(awaitable) -> None:
    async def _runner() -> None:
        try:
            await awaitable
        except Exception as exc:
            logger.warning("Background task error: %s", exc)

    asyncio.create_task(_runner())


def _to_room_type(
    room: Room,
    cached_status: str | None = None,
    is_booked: bool = False,
    booking_id: uuid.UUID | None = None,
    booking_ref: str | None = None,
    guest_name: str | None = None,
    guest_email: str | None = None,
    guest_phone: str | None = None,
    booking_dates: str | None = None,
    future_booking_dates: str | None = None,
) -> RoomType:
    return RoomType(
        id=room.id,
        room_number=room.room_number,
        floor=room.floor,
        room_type=room.room_type,
        status=cached_status or room.status,
        updated_at=room.updated_at,
        is_booked=is_booked,
        booking_id=booking_id,
        booking_ref=booking_ref,
        guest_name=guest_name,
        guest_email=guest_email,
        guest_phone=guest_phone,
        booking_dates=booking_dates,
        future_booking_dates=future_booking_dates,
    )


def _to_order_type(order: Order, assigned_staff_name: str | None = None) -> DiningOrderType:
    return DiningOrderType(
        id=order.id,
        booking_id=order.booking_id,
        room_number=order.room_number,
        status=order.status,
        total_cents=order.total_cents,
        assigned_staff_name=assigned_staff_name,
        created_at=order.created_at,
        items=[
            OrderItemType(
                id=item.id,
                menu_item_id=item.menu_item_id,
                menu_item_name=item.menu_item.name if item.menu_item else "Menu Item",
                quantity=item.quantity,
                unit_price_cents=item.unit_price_cents,
            )
            for item in order.items
        ],
    )


async def resolve_my_stay(db: AsyncSession, booking_ref: str) -> BookingStayType | None:
    booking = (
        await db.execute(
            select(Booking).where(Booking.booking_ref == booking_ref.strip().upper())
        )
    ).scalar_one_or_none()
    if not booking:
        return None

    # Check Redis cache for live room readiness + fetch folio & payments in parallel
    rkey = room_readiness_key(str(booking.room_id))

    async def _fetch_folios():
        async with AsyncSessionLocal() as s1:
            return (
                await s1.execute(
                    select(BillingFolio)
                    .where(BillingFolio.booking_id == booking.id)
                    .order_by(BillingFolio.created_at.asc())
                )
            ).scalars().all()

    async def _fetch_payments():
        async with AsyncSessionLocal() as s2:
            return (
                await s2.execute(
                    select(Payment)
                    .where(Payment.booking_id == booking.id, Payment.status == "PAID")
                    .order_by(Payment.created_at.asc())
                )
            ).scalars().all()

    cached, folio_rows, payment_rows = await asyncio.gather(
        cache_get_json("room_readiness", rkey),
        _fetch_folios(),
        _fetch_payments(),
    )

    room_status = booking.room.status
    if cached and isinstance(cached, dict):
        room_status = cached.get("status", room_status)
    else:
        await cache_set_json(
            "room_readiness",
            rkey,
            {"status": booking.room.status, "updated_at": booking.room.updated_at.isoformat()},
        )

    folio_total = sum(row.amount_cents for row in folio_rows)
    paid_cents = sum(p.amount_cents for p in payment_rows)
    balance_due_cents = max(0, folio_total - paid_cents)

    return BookingStayType(
        booking_id=booking.id,
        booking_ref=booking.booking_ref,
        status=booking.status,
        checked_in=booking.checked_in,
        checked_out=booking.checked_out,
        eta_at=booking.eta_at,
        check_out_at=booking.check_out_at,
        guest=GuestType(
            id=booking.guest.id,
            full_name=booking.guest.full_name,
            email=booking.guest.email,
            phone=booking.guest.phone,
            id_verification_status=booking.guest.id_verification_status,
            loyalty_tier=booking.guest.loyalty_tier,
        ),
        room=_to_room_type(booking.room, cached_status=room_status),
        digital_key_token=booking.digital_key_token,
        digital_key_expires_at=booking.digital_key_expires_at,
        folio_total_cents=folio_total,
        paid_cents=paid_cents,
        balance_due_cents=balance_due_cents,
        folio_items=[
            FolioLineType(
                id=row.id,
                description=row.description,
                category=row.category,
                amount_cents=row.amount_cents,
                pms_synced=row.pms_synced,
                created_at=row.created_at,
            )
            for row in folio_rows
        ],
        payments=[
            PaymentLineType(
                id=p.id,
                amount_cents=p.amount_cents,
                method=p.method,
                status=p.status,
                receipt_ref=p.receipt_ref,
                created_at=p.created_at,
            )
            for p in payment_rows
        ],
    )


async def resolve_rooms(db: AsyncSession) -> list[RoomType]:
    rows = (await db.execute(select(Room).order_by(Room.room_number.asc()))).scalars().all()
    active_bookings = (
        await db.execute(
            select(Booking)
            .options(joinedload(Booking.guest))
            .where(
                Booking.checked_out.is_(False),
                Booking.status.notin_(["CANCELLED", "CHECKED_OUT"]),
            )
            .order_by(Booking.eta_at.asc())
        )
    ).scalars().all()

    local_cutoff = datetime.now(timezone.utc).date() + timedelta(days=1)
    current_by_room: dict[uuid.UUID, Booking] = {}
    future_by_room: dict[uuid.UUID, Booking] = {}
    for b in active_bookings:
        if b.checked_in or b.eta_at.date() <= local_cutoff:
            current_by_room.setdefault(b.room_id, b)
        else:
            future_by_room.setdefault(b.room_id, b)

    result: list[RoomType] = []
    for r in rows:
        current_b = current_by_room.get(r.id)
        future_b = future_by_room.get(r.id)
        effective_status = (
            "OCCUPIED"
            if (current_b and current_b.checked_in and r.status == "CLEAN")
            else r.status
        )
        future_dates = (
            f"{future_b.eta_at.date().isoformat()} to {future_b.check_out_at.date().isoformat()}"
            if future_b
            else None
        )
        display_b = current_b or future_b
        current_dates = (
            f"{current_b.eta_at.date().isoformat()} to {current_b.check_out_at.date().isoformat()}"
            if current_b
            else future_dates
        )
        result.append(
            _to_room_type(
                r,
                cached_status=effective_status,
                is_booked=bool(current_b),
                booking_id=display_b.id if display_b else None,
                booking_ref=display_b.booking_ref if display_b else None,
                guest_name=display_b.guest.full_name if (display_b and display_b.guest) else None,
                guest_email=display_b.guest.email if (display_b and display_b.guest) else None,
                guest_phone=display_b.guest.phone if (display_b and display_b.guest) else None,
                booking_dates=current_dates,
                future_booking_dates=future_dates,
            )
        )
    return result


async def resolve_housekeeping_board(db: AsyncSession) -> list[HousekeepingTaskType]:
    rows = (
        await db.execute(
            select(Task)
            .where(Task.status != "DONE")
            .options(
                joinedload(Task.room),
                joinedload(Task.booking),
                joinedload(Task.assigned_staff),
            )
            .order_by(Task.priority_score.desc(), Task.created_at.asc())
        )
    ).scalars().all()
    return [
        HousekeepingTaskType(
            id=t.id,
            task_type=t.task_type,
            priority_score=t.priority_score,
            status=t.status,
            notes=t.notes,
            room_id=t.room_id,
            room_number=t.room.room_number if t.room else None,
            room_status=t.room.status if t.room else None,
            booking_ref=t.booking.booking_ref if t.booking else None,
            guest_eta=t.booking.eta_at if t.booking else None,
            assigned_staff_name=t.assigned_staff.staff_name if t.assigned_staff else None,
        )
        for t in rows
    ]


async def resolve_kitchen_queue(db: AsyncSession) -> list[DiningOrderType]:
    rows = (
        await db.execute(
            select(Order)
            .options(joinedload(Order.items).joinedload(OrderItem.menu_item))
            .where(Order.status.in_(["PLACED", "PREPARING", "OUT_FOR_DELIVERY"]))
            .order_by(Order.created_at.asc())
        )
    ).unique().scalars().all()
    staff_ids = [o.assigned_staff_id for o in rows if o.assigned_staff_id]
    staff_map: dict[uuid.UUID, str] = {}
    if staff_ids:
        staff_rows = (
            await db.execute(select(StaffShift).where(StaffShift.id.in_(staff_ids)))
        ).scalars().all()
        staff_map = {s.id: s.staff_name for s in staff_rows}
    return [_to_order_type(o, staff_map.get(o.assigned_staff_id)) for o in rows]


MENU_ITEMS_CACHE_KEY = "menu:items:all"
FACILITY_CATALOG_CACHE_KEY = "facility:catalog:all"


async def resolve_menu_items(
    db: AsyncSession,
    category: str | None = None,
    include_out_of_stock: bool = False,
) -> list[MenuItemType]:
    cached_oos, cached_menu = await asyncio.gather(
        cache_get_json("menu_stock", MENU_OUT_OF_STOCK_KEY),
        cache_get_json("menu_catalog", MENU_ITEMS_CACHE_KEY),
    )

    if cached_menu is None:
        items = (
            await db.execute(select(MenuItem).order_by(MenuItem.category.asc(), MenuItem.name.asc()))
        ).scalars().all()
        cached_menu = [
            {
                "id": str(m.id),
                "name": m.name,
                "category": m.category,
                "description": m.description,
                "price_cents": m.price_cents,
                "dietary_tags": m.dietary_tags or [],
                "in_stock": m.in_stock,
            }
            for m in items
        ]
        oos_ids = [m["id"] for m in cached_menu if not m["in_stock"]]
        await asyncio.gather(
            cache_set_json("menu_catalog", MENU_ITEMS_CACHE_KEY, cached_menu, ttl_seconds=60),
            cache_set_json("menu_stock", MENU_OUT_OF_STOCK_KEY, oos_ids),
        )
    else:
        oos_ids = (
            cached_oos
            if cached_oos is not None
            else [m["id"] for m in cached_menu if not m["in_stock"]]
        )

    oos_set = set(oos_ids)
    cat_filter = category.upper() if category else None
    result: list[MenuItemType] = []
    for item in cached_menu:
        if cat_filter and item["category"] != cat_filter:
            continue
        in_stock = bool(item["in_stock"]) and (item["id"] not in oos_set)
        if not include_out_of_stock and not in_stock:
            continue
        result.append(
            MenuItemType(
                id=uuid.UUID(item["id"]),
                name=item["name"],
                category=item["category"],
                description=item["description"],
                price_cents=int(item["price_cents"]),
                dietary_tags=list(item["dietary_tags"]),
                in_stock=in_stock,
            )
        )
    return result


async def resolve_facilities(db: AsyncSession, slot_date: date) -> list[FacilityType]:
    cached_facs = await cache_get_json("facility_catalog", FACILITY_CATALOG_CACHE_KEY)
    if cached_facs is None:
        fac_rows = (
            await db.execute(
                select(Facility).where(Facility.is_active.is_(True)).order_by(Facility.name.asc())
            )
        ).scalars().all()
        cached_facs = [
            {
                "id": str(f.id),
                "slug": f.slug,
                "name": f.name,
                "category": f.category,
                "slot_minutes": f.slot_minutes,
                "capacity": f.capacity,
                "price_cents": f.price_cents,
            }
            for f in fac_rows
        ]
        await cache_set_json("facility_catalog", FACILITY_CATALOG_CACHE_KEY, cached_facs, ttl_seconds=120)

    date_iso = slot_date.isoformat()
    fkeys = [facility_availability_key(f["slug"], date_iso) for f in cached_facs]
    cached_slots_list = await asyncio.gather(
        *(cache_get_json("facility_availability", k) for k in fkeys)
    )

    missing_fac_ids = [
        uuid.UUID(cached_facs[i]["id"])
        for i, c in enumerate(cached_slots_list)
        if c is None
    ]
    slots_by_fac: dict[str, list[dict]] = {}
    if missing_fac_ids:
        all_missing_slots = (
            await db.execute(
                select(FacilitySlot)
                .where(
                    FacilitySlot.facility_id.in_(missing_fac_ids),
                    FacilitySlot.slot_date == slot_date,
                )
                .order_by(FacilitySlot.start_time.asc())
            )
        ).scalars().all()
        for s in all_missing_slots:
            fid = str(s.facility_id)
            slots_by_fac.setdefault(fid, []).append(
                {
                    "id": str(s.id),
                    "slot_date": s.slot_date.isoformat(),
                    "start_time": s.start_time.isoformat(),
                    "end_time": s.end_time.isoformat(),
                    "booked_count": s.booked_count,
                    "capacity": s.capacity,
                }
            )

    all_slot_ids: list[uuid.UUID] = []
    for idx, fac in enumerate(cached_facs):
        slot_list = cached_slots_list[idx]
        if slot_list is None:
            slot_list = slots_by_fac.get(fac["id"], [])
        for s in slot_list:
            if int(s.get("booked_count", 0)) > 0:
                all_slot_ids.append(uuid.UUID(s["id"]))

    res_by_slot: dict[uuid.UUID, list[SlotReservationType]] = {}
    if all_slot_ids:
        fb_rows = (
            await db.execute(
                select(FacilityBooking)
                .where(
                    FacilityBooking.slot_id.in_(all_slot_ids),
                    FacilityBooking.status == "BOOKED",
                )
                .order_by(FacilityBooking.created_at.asc())
            )
        ).scalars().all()
        fb_guest_ids = {fb.guest_id for fb in fb_rows}
        fb_booking_ids = {fb.booking_id for fb in fb_rows if fb.booking_id}
        fb_guests: dict[uuid.UUID, Guest] = {}
        fb_bookings: dict[uuid.UUID, Booking] = {}
        if fb_guest_ids:
            g_rows = (
                await db.execute(select(Guest).where(Guest.id.in_(fb_guest_ids)))
            ).scalars().all()
            fb_guests = {g.id: g for g in g_rows}
        if fb_booking_ids:
            b_rows = (
                await db.execute(
                    select(Booking)
                    .options(joinedload(Booking.room))
                    .where(Booking.id.in_(fb_booking_ids))
                )
            ).scalars().all()
            fb_bookings = {b.id: b for b in b_rows}
        for fb in fb_rows:
            guest_obj = fb_guests.get(fb.guest_id)
            booking_obj = fb_bookings.get(fb.booking_id) if fb.booking_id else None
            room_num = booking_obj.room.room_number if (booking_obj and booking_obj.room) else None
            res_by_slot.setdefault(fb.slot_id, []).append(
                SlotReservationType(
                    id=fb.id,
                    guest_name=guest_obj.full_name if guest_obj else "Guest",
                    room_number=room_num,
                    booking_ref=booking_obj.booking_ref if booking_obj else None,
                    guests_count=fb.guests_count,
                )
            )

    set_tasks = []
    output: list[FacilityType] = []
    for idx, fac in enumerate(cached_facs):
        cached_slots = cached_slots_list[idx]
        if cached_slots is None:
            cached_slots = slots_by_fac.get(fac["id"], [])
            set_tasks.append(cache_set_json("facility_availability", fkeys[idx], cached_slots))

        slot_views = []
        for s in cached_slots:
            sid = uuid.UUID(s["id"])
            slot_views.append(
                FacilitySlotType(
                    id=sid,
                    slot_date=date.fromisoformat(s["slot_date"]),
                    start_time=time.fromisoformat(s["start_time"]),
                    end_time=time.fromisoformat(s["end_time"]),
                    booked_count=int(s["booked_count"]),
                    capacity=int(s["capacity"]),
                    available_spots=max(0, int(s["capacity"]) - int(s["booked_count"])),
                    reservations=res_by_slot.get(sid, []),
                )
            )

        total_cap = sum(s.capacity for s in slot_views)
        total_booked = sum(s.booked_count for s in slot_views)
        peak_pct = max(
            [int((s.booked_count / s.capacity) * 100) for s in slot_views if s.capacity > 0],
            default=0,
        )
        avg_pct = int((total_booked / total_cap) * 100) if total_cap > 0 else 0
        occupancy_pct = peak_pct if fac["slug"] == "pool" else avg_pct
        live_status = "Busy" if occupancy_pct >= 80 else "Available now"

        output.append(
            FacilityType(
                id=uuid.UUID(fac["id"]),
                slug=fac["slug"],
                name=fac["name"],
                category=fac["category"],
                slot_minutes=int(fac["slot_minutes"]),
                capacity=int(fac["capacity"]),
                price_cents=int(fac["price_cents"]),
                live_status=live_status,
                occupancy_pct=occupancy_pct,
                slots=slot_views,
            )
        )
    if set_tasks:
        await asyncio.gather(*set_tasks)
    return output


async def resolve_service_requests(
    status: str | None = None,
    booking_id: uuid.UUID | None = None,
) -> list[ServiceRequestType]:
    mongo = get_mongo_db()
    query: dict = {}
    if status:
        query["status"] = status.upper()
    if booking_id:
        query["booking_id"] = str(booking_id)

    docs = await mongo.service_requests.find(query).sort("created_at", -1).to_list(length=100)
    return [
        ServiceRequestType(
            id=str(doc["_id"]),
            booking_id=doc["booking_id"],
            room_number=doc["room_number"],
            category=doc["category"],
            description=doc["description"],
            status=doc["status"],
            assigned_staff_name=doc.get("assigned_staff_name"),
            created_at=doc["created_at"],
        )
        for doc in docs
    ]


async def resolve_guest_preferences(guest_id: uuid.UUID) -> GuestPreferencesType | None:
    mongo = get_mongo_db()
    doc = await mongo.guest_preferences.find_one({"guest_id": str(guest_id)})
    if not doc:
        return None
    return GuestPreferencesType(
        guest_id=doc["guest_id"],
        dietary_restrictions=doc.get("dietary_restrictions", []),
        allergies=doc.get("allergies", []),
        room_temp_c=doc.get("room_temp_c"),
        pillow_type=doc.get("pillow_type"),
        notes=doc.get("notes"),
    )


async def resolve_chat_history(booking_id: uuid.UUID) -> list[ChatMessageType]:
    mongo = get_mongo_db()
    docs = (
        await mongo.chat_messages.find({"booking_id": str(booking_id)})
        .sort("created_at", 1)
        .to_list(length=100)
    )
    return [
        ChatMessageType(
            id=str(d["_id"]),
            booking_id=d["booking_id"],
            sender=d["sender"],
            message=d["message"],
            created_at=d["created_at"],
        )
        for d in docs
    ]


async def resolve_staff_shifts(db: AsyncSession) -> list[StaffShiftType]:
    rows = (
        await db.execute(select(StaffShift).order_by(StaffShift.role.asc(), StaffShift.staff_name.asc()))
    ).scalars().all()
    return [
        StaffShiftType(
            id=s.id,
            staff_name=s.staff_name,
            role=s.role,
            is_active=s.is_active,
            active_load=s.active_load,
        )
        for s in rows
    ]


async def mutate_room_status(db: AsyncSession, room_id: uuid.UUID, status: str) -> RoomType:
    """
    Update room status in Postgres, invalidate Redis, push immediately over WebSockets
    (so Guest UI transitions DIRTY -> CLEANING -> CLEAN at 0ms latency), and issue key if CLEAN.
    """
    normalized = status.strip().upper()
    room = (await db.execute(select(Room).where(Room.id == room_id))).scalar_one_or_none()
    if not room:
        raise ValueError("Room not found")

    now = datetime.now(timezone.utc)
    room.status = normalized
    room.updated_at = now

    open_tasks = (
        await db.execute(select(Task).where(Task.room_id == room.id, Task.status != "DONE"))
    ).scalars().all()
    if normalized in ("CLEANING", "PRE_CHECK", "LIGHT_CLEANING"):
        for task in open_tasks:
            task.status = "IN_PROGRESS"
            task.updated_at = now
    elif normalized == "CLEAN":
        for task in open_tasks:
            task.status = "DONE"
            task.updated_at = now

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

    room_event = {
        "type": "room_status_changed",
        "room_id": str(room.id),
        "room_number": room.room_number,
        "status": normalized,
        "updated_at": now.isoformat(),
    }
    channels = ["staff:housekeeping"]

    active_booking = (
        await db.execute(
            select(Booking)
            .where(
                Booking.room_id == room.id,
                Booking.checked_out.is_(False),
            )
            .order_by(Booking.eta_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if active_booking:
        guest_ch = f"guest:{active_booking.id}"
        channels.append(guest_ch)
        await ws_manager.broadcast_many(channels, room_event)

        if normalized == "CLEAN":
            key_res = await issue_digital_key_if_eligible(db, active_booking)
            if key_res.get("issued") and key_res.get("token"):
                key_payload = {
                    "booking_id": str(active_booking.id),
                    "booking_ref": active_booking.booking_ref,
                    "room_number": room.room_number,
                    "token": key_res["token"],
                    "expires_at": key_res["expires_at"].isoformat()
                    if key_res.get("expires_at")
                    else None,
                }
                await ws_manager.broadcast(guest_ch, {"type": "key_issued", **key_payload})
                asyncio.create_task(publish_event("key.issued", key_payload, key=str(active_booking.id)))
    else:
        await ws_manager.broadcast_many(channels, room_event)

    log_event(
        logger,
        logging.INFO,
        "room_status_updated",
        f"Room {room.room_number} updated to {normalized}",
        room_id=str(room.id),
        status=normalized,
    )
    return _to_room_type(room)


async def mutate_create_service_request(
    db: AsyncSession,
    input_data: ServiceRequestInput,
) -> ServiceRequestType:
    """Create service request and assign the matching active staff member inline (0ms latency)."""
    mongo = get_mongo_db()
    now = datetime.now(timezone.utc)
    roles = roles_for_service_category(input_data.category, input_data.description)
    staff = await assign_staff_inline(db, roles)
    if staff:
        await db.commit()

    status = "ASSIGNED" if staff else "OPEN"
    doc = {
        "booking_id": str(input_data.booking_id),
        "guest_id": str(input_data.guest_id),
        "room_number": input_data.room_number,
        "category": input_data.category.upper(),
        "description": input_data.description,
        "status": status,
        "assigned_staff_id": str(staff.id) if staff else None,
        "assigned_staff_name": staff.staff_name if staff else None,
        "created_at": now,
        "updated_at": now,
    }
    res = await mongo.service_requests.insert_one(doc)
    _bg(refresh_sla_metrics_once())

    event_payload = {
        "request_id": str(res.inserted_id),
        "booking_id": doc["booking_id"],
        "guest_id": doc["guest_id"],
        "room_number": doc["room_number"],
        "category": doc["category"],
        "description": doc["description"],
        "status": status,
        "assigned_staff_name": doc["assigned_staff_name"],
    }
    await ws_manager.broadcast_many(
        ["staff:concierge", "staff:housekeeping", f"guest:{doc['booking_id']}"],
        {"type": "service_requested", **event_payload},
    )
    _bg(publish_event("service.status" if staff else "service.requested", event_payload, key=doc["booking_id"]))
    return ServiceRequestType(
        id=str(res.inserted_id),
        booking_id=doc["booking_id"],
        room_number=doc["room_number"],
        category=doc["category"],
        description=doc["description"],
        status=status,
        assigned_staff_name=doc["assigned_staff_name"],
        created_at=now,
    )


async def mutate_update_service_request_status(
    db: AsyncSession,
    request_id: str,
    status: str,
    staff_id: uuid.UUID | None = None,
) -> ServiceRequestType:
    mongo = get_mongo_db()
    now = datetime.now(timezone.utc)
    update_fields: dict = {"status": status.upper(), "updated_at": now}

    if staff_id:
        staff = (
            await db.execute(select(StaffShift).where(StaffShift.id == staff_id))
        ).scalar_one_or_none()
        if staff:
            update_fields["assigned_staff_id"] = str(staff.id)
            update_fields["assigned_staff_name"] = staff.staff_name

    doc = await mongo.service_requests.find_one_and_update(
        {"_id": ObjectId(request_id)},
        {"$set": update_fields},
        return_document=True,
    )
    if not doc:
        raise ValueError("Service request not found")

    _bg(refresh_sla_metrics_once())
    _bg(
        publish_event(
            "service.status",
            {
                "request_id": str(doc["_id"]),
                "booking_id": doc["booking_id"],
                "room_number": doc["room_number"],
                "category": doc["category"],
                "status": doc["status"],
                "assigned_staff_name": doc.get("assigned_staff_name"),
            },
            key=doc["booking_id"],
        )
    )
    return ServiceRequestType(
        id=str(doc["_id"]),
        booking_id=doc["booking_id"],
        room_number=doc["room_number"],
        category=doc["category"],
        description=doc["description"],
        status=doc["status"],
        assigned_staff_name=doc.get("assigned_staff_name"),
        created_at=doc["created_at"],
    )


async def mutate_place_dining_order(
    db: AsyncSession,
    input_data: PlaceOrderInput,
) -> DiningOrderType:
    if not input_data.items:
        raise ValueError("Order must contain at least one item")

    item_ids = [i.menu_item_id for i in input_data.items]
    menu_rows = (
        await db.execute(select(MenuItem).where(MenuItem.id.in_(item_ids)))
    ).scalars().all()
    menu_map = {m.id: m for m in menu_rows}

    total_cents = 0
    order_items: list[OrderItem] = []
    for req_item in input_data.items:
        menu_item = menu_map.get(req_item.menu_item_id)
        if not menu_item:
            raise ValueError(f"Menu item {req_item.menu_item_id} not found")
        if not menu_item.in_stock:
            raise ValueError(f"Item '{menu_item.name}' is currently out of stock")
        if req_item.quantity <= 0:
            raise ValueError("Item quantity must be greater than zero")

        total_cents += menu_item.price_cents * req_item.quantity
        order_items.append(
            OrderItem(
                menu_item_id=menu_item.id,
                quantity=req_item.quantity,
                unit_price_cents=menu_item.price_cents,
            )
        )

    now = datetime.now(timezone.utc)
    kitchen_staff = await assign_staff_inline(db, ["KITCHEN"])
    order_id = uuid.uuid4()
    order = Order(
        id=order_id,
        booking_id=input_data.booking_id,
        guest_id=input_data.guest_id,
        room_number=input_data.room_number,
        status="PLACED",
        total_cents=total_cents,
        assigned_staff_id=kitchen_staff.id if kitchen_staff else None,
        created_at=now,
        updated_at=now,
        items=order_items,
    )
    db.add(order)
    db.add(
        BillingFolio(
            booking_id=input_data.booking_id,
            description=f"In-room dining order #{str(order_id)[:8]}",
            category="DINING",
            amount_cents=total_cents,
        )
    )
    await db.commit()

    mongo = get_mongo_db()
    _bg(
        mongo.order_status_log.insert_one(
            {
                "order_id": str(order_id),
                "previous_status": None,
                "new_status": "PLACED",
                "actor": "GUEST",
                "timestamp": now,
            }
        )
    )
    _bg(refresh_sla_metrics_once())
    built_items = [
        OrderItemType(
            id=i.id or uuid.uuid4(),
            menu_item_id=i.menu_item_id,
            menu_item_name=menu_map[i.menu_item_id].name,
            quantity=i.quantity,
            unit_price_cents=i.unit_price_cents,
        )
        for i in order_items
    ]
    order_event = {
        "order_id": str(order_id),
        "booking_id": str(input_data.booking_id),
        "guest_id": str(input_data.guest_id),
        "room_number": input_data.room_number,
        "status": "PLACED",
        "total_cents": total_cents,
        "assigned_staff_name": kitchen_staff.staff_name if kitchen_staff else None,
        "items": [
            {
                "menu_item_id": str(i.menu_item_id),
                "name": menu_map[i.menu_item_id].name,
                "quantity": i.quantity,
            }
            for i in order_items
        ],
    }
    await ws_manager.broadcast_many(
        ["staff:kitchen", f"guest:{input_data.booking_id}"],
        {"type": "dining_order_placed", **order_event},
    )
    _bg(publish_event("dining.order.placed", order_event, key=str(input_data.booking_id)))
    return DiningOrderType(
        id=order_id,
        booking_id=input_data.booking_id,
        room_number=input_data.room_number,
        status="PLACED",
        total_cents=total_cents,
        assigned_staff_name=kitchen_staff.staff_name if kitchen_staff else None,
        created_at=now,
        items=built_items,
    )


async def mutate_update_order_status(
    db: AsyncSession,
    order_id: uuid.UUID,
    status: str,
) -> DiningOrderType:
    normalized = status.strip().upper()
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise ValueError("Order not found")

    prev = order.status
    now = datetime.now(timezone.utc)
    order.status = normalized
    order.updated_at = now
    await db.commit()

    mongo = get_mongo_db()
    _bg(
        mongo.order_status_log.insert_one(
            {
                "order_id": str(order.id),
                "previous_status": prev,
                "new_status": normalized,
                "actor": "KITCHEN",
                "timestamp": now,
            }
        )
    )
    _bg(refresh_sla_metrics_once())
    order_status_event = {
        "order_id": str(order.id),
        "booking_id": str(order.booking_id),
        "room_number": order.room_number,
        "previous_status": prev,
        "status": normalized,
    }
    await ws_manager.broadcast_many(
        ["staff:kitchen", f"guest:{order.booking_id}"],
        {"type": "dining_order_status", **order_status_event},
    )
    _bg(publish_event("dining.order.status", order_status_event, key=str(order.booking_id)))
    return _to_order_type(order)


async def mutate_toggle_menu_stock(
    db: AsyncSession,
    menu_item_id: uuid.UUID,
    in_stock: bool,
) -> MenuItemType:
    item = (
        await db.execute(select(MenuItem).where(MenuItem.id == menu_item_id))
    ).scalar_one_or_none()
    if not item:
        raise ValueError("Menu item not found")

    item.in_stock = in_stock
    await db.commit()
    await db.refresh(item)
    await cache_invalidate(MENU_OUT_OF_STOCK_KEY, MENU_ITEMS_CACHE_KEY)
    await ws_manager.broadcast_many(
        ["staff:kitchen", "amenities:live"],
        {
            "type": "menu_stock_changed",
            "menu_item_id": str(item.id),
            "name": item.name,
            "in_stock": item.in_stock,
        },
    )

    return MenuItemType(
        id=item.id,
        name=item.name,
        category=item.category,
        description=item.description,
        price_cents=item.price_cents,
        dietary_tags=item.dietary_tags or [],
        in_stock=item.in_stock,
    )


async def _publish_amenity_capacity_event(slot: FacilitySlot) -> None:
    occupancy_pct = int((slot.booked_count / slot.capacity) * 100) if slot.capacity > 0 else 0
    await publish_event(
        "amenity.capacity.changed",
        {
            "facility_slug": slot.facility.slug,
            "slot_id": str(slot.id),
            "slot_date": slot.slot_date.isoformat(),
            "booked_count": slot.booked_count,
            "capacity": slot.capacity,
            "occupancy_pct": occupancy_pct,
            "live_status": "Busy" if occupancy_pct >= 80 else "Available now",
        },
        key=slot.facility.slug,
    )


async def mutate_book_facility_slot(
    db: AsyncSession,
    slot_id: uuid.UUID,
    guest_id: uuid.UUID,
    booking_id: uuid.UUID | None = None,
    guests_count: int = 1,
) -> FacilityBookingType:
    """
    Transactional amenity booking using SELECT ... FOR UPDATE on facility_slots
    plus DB unique/check constraints to prevent any double-booking or overbooking.
    """
    if guests_count <= 0:
        raise ValueError("guests_count must be positive")

    try:
        slot = (
            await db.execute(
                select(FacilitySlot)
                .where(FacilitySlot.id == slot_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not slot:
            raise ValueError("Facility slot not found")

        if slot.booked_count + guests_count > slot.capacity:
            raise ValueError(
                f"Slot only has {max(0, slot.capacity - slot.booked_count)}/{slot.capacity} spots free; please adjust members or pick another slot"
            )

        existing_fb = (
            await db.execute(
                select(FacilityBooking).where(
                    FacilityBooking.slot_id == slot.id,
                    FacilityBooking.guest_id == guest_id,
                )
            )
        ).scalar_one_or_none()

        if existing_fb and existing_fb.status == "BOOKED":
            raise ValueError(
                "You already booked this slot — use + / - on My Amenity Reservations to change member count"
            )

        slot.booked_count += guests_count
        if existing_fb:
            existing_fb.status = "BOOKED"
            existing_fb.booking_id = booking_id
            existing_fb.guests_count = guests_count
            fb_id = existing_fb.id
        else:
            fb_id = uuid.uuid4()
            fb = FacilityBooking(
                id=fb_id,
                slot_id=slot.id,
                guest_id=guest_id,
                booking_id=booking_id,
                guests_count=guests_count,
                status="BOOKED",
            )
            db.add(fb)

        fac = slot.facility
        fac_slug = fac.slug
        fac_name = fac.name
        slot_date_val = slot.slot_date
        slot_start_val = slot.start_time
        slot_end_val = slot.end_time
        slot_booked = slot.booked_count
        slot_cap = slot.capacity
        if fac.price_cents > 0 and booking_id is not None:
            db.add(
                BillingFolio(
                    booking_id=booking_id,
                    description=(
                        f"Amenity: {fac_name} ({slot_date_val} {slot_start_val.strftime('%H:%M')} • "
                        f"{guests_count} {'member' if guests_count == 1 else 'members'})"
                    ),
                    category="AMENITY",
                    amount_cents=fac.price_cents * guests_count,
                )
            )

        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Duplicate or capacity-violating facility booking rejected") from exc

    await cache_invalidate(facility_availability_key(fac_slug, slot_date_val.isoformat()))
    _bg(refresh_sla_metrics_once())
    booked_payload = {
        "facility_booking_id": str(fb_id),
        "booking_id": str(booking_id) if booking_id else None,
        "guest_id": str(guest_id),
        "facility_slug": fac_slug,
        "facility_name": fac_name,
        "slot_id": str(slot.id),
        "booked_count": slot_booked,
        "capacity": slot_cap,
    }
    channels = ["amenities:live", "staff:housekeeping"]
    if booking_id:
        channels.append(f"guest:{booking_id}")
    await ws_manager.broadcast_many(channels, {"type": "amenity_booked", **booked_payload})
    _bg(publish_event("amenity.booked", booked_payload, key=fac_slug))
    _bg(_publish_amenity_capacity_event(slot))

    return FacilityBookingType(
        id=fb_id,
        slot_id=slot.id,
        facility_slug=fac_slug,
        facility_name=fac_name,
        slot_date=slot_date_val,
        start_time=slot_start_val,
        end_time=slot_end_val,
        guests_count=guests_count,
        status="BOOKED",
    )


async def mutate_cancel_or_reschedule_facility(
    db: AsyncSession,
    facility_booking_id: uuid.UUID,
    new_slot_id: uuid.UUID | None = None,
    guests_count: int | None = None,
) -> FacilityBookingType:
    fb = (
        await db.execute(
            select(FacilityBooking).where(FacilityBooking.id == facility_booking_id)
        )
    ).scalar_one_or_none()
    if not fb:
        raise ValueError("Facility booking not found")
    if fb.status == "CANCELLED":
        raise ValueError("Facility booking is already cancelled")
    if guests_count is not None and guests_count <= 0:
        raise ValueError("guests_count must be positive")

    # Lock slots in deterministic UUID order to prevent deadlocks during reschedule
    slot_ids = sorted({fb.slot_id, new_slot_id} if new_slot_id else {fb.slot_id})
    locked_slots = (
        await db.execute(
            select(FacilitySlot)
            .where(FacilitySlot.id.in_(slot_ids))
            .order_by(FacilitySlot.id.asc())
            .with_for_update()
        )
    ).scalars().all()
    slot_map = {s.id: s for s in locked_slots}

    old_slot = slot_map[fb.slot_id]
    prev_guests = fb.guests_count
    old_slot.booked_count = max(0, old_slot.booked_count - prev_guests)
    keys_to_invalidate = [
        facility_availability_key(old_slot.facility.slug, old_slot.slot_date.isoformat())
    ]

    if new_slot_id is None and guests_count is None:
        fb.status = "CANCELLED"
        target_slot = old_slot
        fac = old_slot.facility
        if fac.price_cents > 0 and fb.booking_id is not None:
            db.add(
                BillingFolio(
                    booking_id=fb.booking_id,
                    description=(
                        f"Cancelled amenity refund: {fac.name} ({old_slot.slot_date} "
                        f"{old_slot.start_time.strftime('%H:%M')} • {prev_guests} "
                        f"{'member' if prev_guests == 1 else 'members'})"
                    ),
                    category="AMENITY",
                    amount_cents=-(fac.price_cents * prev_guests),
                )
            )
    else:
        desired_guests = guests_count if guests_count is not None else prev_guests
        target_slot = slot_map.get(new_slot_id) if new_slot_id is not None else old_slot
        if not target_slot:
            raise ValueError("Target facility slot not found")
        if target_slot.booked_count + desired_guests > target_slot.capacity:
            remaining = max(0, target_slot.capacity - target_slot.booked_count)
            raise ValueError(
                f"Slot only has {remaining} spots remaining (requested {desired_guests})"
            )
        target_slot.booked_count += desired_guests
        fb.slot_id = target_slot.id
        fb.guests_count = desired_guests
        fb.status = "BOOKED"
        fac = target_slot.facility
        if (
            guests_count is not None
            and guests_count != prev_guests
            and fac.price_cents > 0
            and fb.booking_id is not None
        ):
            delta = guests_count - prev_guests
            db.add(
                BillingFolio(
                    booking_id=fb.booking_id,
                    description=(
                        f"Amenity adjustment ({fac.name}: {prev_guests} → {guests_count} members)"
                    ),
                    category="AMENITY",
                    amount_cents=fac.price_cents * delta,
                )
            )
        keys_to_invalidate.append(
            facility_availability_key(target_slot.facility.slug, target_slot.slot_date.isoformat())
        )

    target_fac_slug = target_slot.facility.slug
    target_fac_name = target_slot.facility.name
    target_slot_date = target_slot.slot_date
    target_start = target_slot.start_time
    target_end = target_slot.end_time

    await db.commit()
    await cache_invalidate(*set(keys_to_invalidate))
    _bg(refresh_sla_metrics_once())
    _bg(_publish_amenity_capacity_event(old_slot))
    if new_slot_id is not None:
        _bg(_publish_amenity_capacity_event(target_slot))

    return FacilityBookingType(
        id=fb.id,
        slot_id=target_slot.id,
        facility_slug=target_fac_slug,
        facility_name=target_fac_name,
        slot_date=target_slot_date,
        start_time=target_start,
        end_time=target_end,
        guests_count=fb.guests_count,
        status=fb.status,
    )


async def mutate_checkout_guest(
    db: AsyncSession,
    booking_id: uuid.UUID,
    payment_method: str | None = None,
) -> CheckoutResultType:
    import secrets

    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id).with_for_update())
    ).scalar_one_or_none()
    if not booking:
        raise ValueError("Booking not found")

    now = datetime.now(timezone.utc)
    folio_rows = (
        await db.execute(
            select(BillingFolio).where(BillingFolio.booking_id == booking.id)
        )
    ).scalars().all()
    folio_total = sum(r.amount_cents for r in folio_rows)

    if booking.checked_out:
        existing_task = (
            await db.execute(
                select(Task)
                .where(Task.booking_id == booking.id, Task.task_type == "TURNOVER")
                .order_by(Task.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return CheckoutResultType(
            booking_id=booking.id,
            booking_ref=booking.booking_ref,
            room_number=booking.room.room_number,
            room_status=booking.room.status,
            folio_total_cents=folio_total,
            turnover_task_id=existing_task.id if existing_task else uuid.uuid4(),
            pms_synced=True,
        )

    paid_rows = (
        await db.execute(
            select(Payment).where(Payment.booking_id == booking.id, Payment.status == "PAID")
        )
    ).scalars().all()
    paid_total = sum(p.amount_cents for p in paid_rows)
    balance_due = max(0, folio_total - paid_total)

    if balance_due > 0:
        if payment_method:
            db.add(
                Payment(
                    booking_id=booking.id,
                    amount_cents=balance_due,
                    method=payment_method.strip().upper(),
                    status="PAID",
                    receipt_ref=f"PAY-{secrets.token_hex(4).upper()}",
                )
            )
        else:
            raise ValueError(
                f"Outstanding folio balance ₹{balance_due / 100:,.2f} must be paid before checkout"
            )

    booking.checked_out = True
    booking.status = "CHECKED_OUT"
    booking.check_out_at = now
    booking.digital_key_token = None
    booking.digital_key_expires_at = now

    room = booking.room
    room.status = "DIRTY"
    room.updated_at = now

    prior_open_tasks = (
        await db.execute(select(Task).where(Task.room_id == room.id, Task.status != "DONE"))
    ).scalars().all()
    for prev_task in prior_open_tasks:
        prev_task.status = "DONE"
        prev_task.updated_at = now

    hk_staff = await assign_staff_inline(db, ["HOUSEKEEPING"])
    turnover_task = Task(
        room_id=room.id,
        booking_id=booking.id,
        assigned_staff_id=hk_staff.id if hk_staff else None,
        task_type="TURNOVER",
        priority_score=85,
        status="PENDING",
        notes=f"Checkout turnover for {booking.booking_ref}",
        created_at=now,
        updated_at=now,
    )
    db.add(turnover_task)
    if settings.CDC_MODE == "outbox":
        db.add(
            CdcOutbox(
                aggregate_type="room",
                aggregate_id=room.id,
                topic="db.rooms",
                payload={
                    "op": "u",
                    "after": {"id": str(room.id), "room_number": room.room_number, "status": "DIRTY"},
                },
            )
        )
    await db.commit()

    await asyncio.gather(
        cache_invalidate(room_readiness_key(str(room.id))),
        cache_invalidate_prefix("room:availability:"),
    )
    pms_synced = await sync_checkout_to_pms(db, booking, folio_rows)
    hk_payload = {
        "task_id": str(turnover_task.id),
        "room_id": str(room.id),
        "room_number": room.room_number,
        "priority_score": turnover_task.priority_score,
        "status": turnover_task.status,
        "assigned_staff": hk_staff.staff_name if hk_staff else None,
        "notes": turnover_task.notes,
    }
    await ws_manager.broadcast_many(
        ["staff:housekeeping", f"guest:{booking.id}"],
        {
            "type": "room_status_changed",
            "room_id": str(room.id),
            "room_number": room.room_number,
            "status": "DIRTY",
            "updated_at": now.isoformat(),
        },
    )
    await ws_manager.broadcast("staff:housekeeping", {"type": "housekeeping_priority", **hk_payload})
    asyncio.create_task(publish_event("housekeeping.priority", hk_payload, key=str(room.id)))
    return CheckoutResultType(
        booking_id=booking.id,
        booking_ref=booking.booking_ref,
        room_number=room.room_number,
        room_status=room.status,
        folio_total_cents=folio_total,
        turnover_task_id=turnover_task.id,
        pms_synced=pms_synced,
    )
