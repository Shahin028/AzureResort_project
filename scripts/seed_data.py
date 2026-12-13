"""
Idempotent seed script for Hotel & Resort App.
Creates demo rooms, guests, staff shifts, bookings, housekeeping tasks,
15 dining menu items, 7 facilities with slots for today & tomorrow, sample orders,
and MongoDB preferences + service requests.
"""

import asyncio
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

# Allow running both from repo root and inside /app container
ROOT_DIR = Path(__file__).resolve().parent.parent
BFF_DIR = ROOT_DIR / "bff"
if BFF_DIR.exists() and str(BFF_DIR) not in sys.path:
    sys.path.insert(0, str(BFF_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select  # noqa: E402

from app.db.models import (  # noqa: E402
    AuthAccount,
    BillingFolio,
    Booking,
    Facility,
    FacilitySlot,
    Guest,
    MenuItem,
    Order,
    OrderItem,
    Room,
    StaffShift,
    Task,
)
from app.db.mongo import close_mongo_client, get_mongo_db, init_mongo_indexes  # noqa: E402
from app.db.postgres import AsyncSessionLocal, init_db  # noqa: E402
from app.services.security import hash_password  # noqa: E402


MENU_SEED = [
    # BREAKFAST (3) — prices in INR paise
    ("Masala Dosa & Sambar", "BREAKFAST", "Crispy rice crepe with spiced potato and coconut chutney.", 32000, ["VEG", "GLUTEN_FREE"]),
    ("Avocado Poached Eggs", "BREAKFAST", "Sourdough toast, smashed avocado, poached farm eggs.", 42000, ["NUT_FREE"]),
    ("Tropical Acai Bowl", "BREAKFAST", "Acai blend with banana, berries, and toasted seeds.", 35000, ["VEGAN", "GLUTEN_FREE", "NUT_FREE"]),
    # SNACKS (3)
    ("Truffle Parmesan Fries", "SNACKS", "Hand-cut fries with truffle oil and aged parmesan.", 34000, ["VEG", "NUT_FREE"]),
    ("Crispy Paneer Bites", "SNACKS", "Spiced cottage cheese cubes with mint yogurt dip.", 36000, ["VEG", "GLUTEN_FREE", "NUT_FREE"]),
    ("Hummus & Warm Pita", "SNACKS", "Chickpea hummus, olive oil, za'atar pita triangles.", 31000, ["VEGAN", "NUT_FREE"]),
    # BEVERAGES (3)
    ("Fresh Tender Coconut", "BEVERAGES", "Chilled whole coconut served poolside or in-room.", 16000, ["VEGAN", "GLUTEN_FREE", "NUT_FREE"]),
    ("Iced Matcha Oat Latte", "BEVERAGES", "Ceremonial matcha whisked over creamy oat milk.", 26000, ["VEGAN", "GLUTEN_FREE", "NUT_FREE"]),
    ("Mango Mint Cooler", "BEVERAGES", "Alphonso mango puree with sparkling water and mint.", 22000, ["VEGAN", "GLUTEN_FREE", "NUT_FREE"]),
    # MAIN_COURSE (3)
    ("Grilled Herb Salmon", "MAIN_COURSE", "Atlantic salmon with lemon butter and roasted asparagus.", 95000, ["GLUTEN_FREE", "NUT_FREE"]),
    ("Smoked Butter Chicken & Naan", "MAIN_COURSE", "Tandoori chicken in rich tomato gravy with garlic naan.", 68000, ["NUT_FREE"]),
    ("Wild Mushroom Risotto", "MAIN_COURSE", "Arborio rice slow-cooked with porcini and thyme.", 62000, ["VEG", "GLUTEN_FREE", "NUT_FREE"]),
    # DESSERTS (3)
    ("Belgian Chocolate Lava Cake", "DESSERTS", "Warm molten dark chocolate cake with vanilla gelato.", 38000, ["VEG"]),
    ("Mango Chia Parfait", "DESSERTS", "Layered coconut chia pudding with fresh mango.", 29000, ["VEGAN", "GLUTEN_FREE", "NUT_FREE"]),
    ("Classic Tiramisu", "DESSERTS", "Espresso-soaked savoiardi with mascarpone cream.", 36000, ["VEG", "NUT_FREE"]),
]


FACILITY_SEED = [
    ("pool", "Infinity Swimming Pool", "AQUATICS", time(6, 0), time(21, 0), 60, 20, 0),
    ("badminton", "Indoor Badminton Court", "COURTS", time(7, 0), time(22, 0), 60, 4, 25000),
    ("snooker", "Championship Snooker Lounge", "INDOOR", time(10, 0), time(23, 0), 60, 4, 40000),
    ("table_tennis", "Table Tennis Arena", "INDOOR", time(8, 0), time(22, 0), 60, 4, 0),
    ("game_room", "Arcade & Game Room", "INDOOR", time(10, 0), time(23, 0), 60, 8, 0),
    ("gym", "Oceanview Fitness Studio", "WELLNESS", time(5, 0), time(23, 0), 60, 15, 0),
    ("spa", "Ayurvedic Serenity Spa", "WELLNESS", time(9, 0), time(21, 0), 60, 2, 250000),
]

# 5 rooms per category: 101-105 (STANDARD), 201-205 (DELUXE), 301-305 (SUITE), 401-405 (VILLA)
# Vacant rooms stay CLEAN (cleaned after previous checkout); incoming booked rooms enter PRE_CHECK for pre-arrival check.
ROOMS_CATALOG: list[tuple[str, int, str, str]] = [
    ("101", 1, "STANDARD", "PRE_CHECK"),
    ("102", 1, "STANDARD", "OCCUPIED"),
    ("103", 1, "STANDARD", "CLEAN"),
    ("104", 1, "STANDARD", "CLEAN"),
    ("105", 1, "STANDARD", "CLEAN"),
    ("201", 2, "DELUXE", "OCCUPIED"),
    ("202", 2, "DELUXE", "CLEAN"),
    ("203", 2, "DELUXE", "CLEAN"),
    ("204", 2, "DELUXE", "CLEAN"),
    ("205", 2, "DELUXE", "CLEAN"),
    ("301", 3, "SUITE", "PRE_CHECK"),
    ("302", 3, "SUITE", "CLEAN"),
    ("303", 3, "SUITE", "CLEAN"),
    ("304", 3, "SUITE", "CLEAN"),
    ("305", 3, "SUITE", "CLEAN"),
    ("401", 4, "VILLA", "CLEAN"),
    ("402", 4, "VILLA", "CLEAN"),
    ("403", 4, "VILLA", "CLEAN"),
    ("404", 4, "VILLA", "CLEAN"),
    ("405", 4, "VILLA", "CLEAN"),
]


async def ensure_seed_rooms(db, now: datetime) -> dict[str, Room]:
    """Ensure all 20 canonical rooms (5 per type) exist with matching floor and type."""
    existing_rooms = {
        r.room_number: r for r in (await db.execute(select(Room))).scalars().all()
    }
    room_map: dict[str, Room] = {}
    for num, floor, rtype, default_status in ROOMS_CATALOG:
        room = existing_rooms.get(num)
        if room:
            room.floor = floor
            room.room_type = rtype
        else:
            room = Room(
                room_number=num,
                floor=floor,
                room_type=rtype,
                status=default_status,
                updated_at=now,
            )
            db.add(room)
        room_map[num] = room
    await db.flush()
    return room_map


async def seed_all() -> None:
    try:
        await _seed_impl()
    finally:
        await close_mongo_client()


async def ensure_seed_auth_accounts(db) -> None:
    """Ensure verified login accounts exist for seeded guests & staff (idempotent)."""
    guests = (await db.execute(select(Guest))).scalars().all()
    for g in guests:
        exists = (
            await db.execute(select(AuthAccount).where(AuthAccount.email == g.email.lower()))
        ).scalar_one_or_none()
        if not exists:
            db.add(
                AuthAccount(
                    email=g.email.lower(),
                    password_hash=hash_password("Guest@1234"),
                    role="GUEST",
                    display_name=g.full_name,
                    is_email_verified=True,
                    guest_id=g.id,
                )
            )

    staff_rows = (await db.execute(select(StaffShift))).scalars().all()
    for s in staff_rows:
        slug = s.staff_name.lower().replace(" ", ".")
        email = f"{slug}@resort.local"
        exists = (
            await db.execute(select(AuthAccount).where(AuthAccount.email == email))
        ).scalar_one_or_none()
        if not exists:
            db.add(
                AuthAccount(
                    email=email,
                    password_hash=hash_password("Staff@1234"),
                    role=s.role,
                    display_name=s.staff_name,
                    is_email_verified=True,
                    staff_shift_id=s.id,
                )
            )

    mgr_email = "manager@resort.local"
    if not (
        await db.execute(select(AuthAccount).where(AuthAccount.email == mgr_email))
    ).scalar_one_or_none():
        db.add(
            AuthAccount(
                email=mgr_email,
                password_hash=hash_password("Staff@1234"),
                role="MANAGER",
                display_name="Duty Manager",
                is_email_verified=True,
            )
        )
    await db.commit()


async def ensure_inr_catalog_and_phones(db) -> None:
    """Idempotently align seeded menu/facility rates to INR paise and guest phones to +91."""
    menu_price_by_name = {name: price for name, _, _, price, _ in MENU_SEED}
    menu_rows = (await db.execute(select(MenuItem))).scalars().all()
    for mi in menu_rows:
        target_price = menu_price_by_name.get(mi.name)
        if target_price and mi.price_cents < 10000:
            mi.price_cents = target_price

    fac_price_by_slug = {slug: price for slug, _, _, _, _, _, _, price in FACILITY_SEED}
    fac_rows = (await db.execute(select(Facility))).scalars().all()
    for fac in fac_rows:
        target_price = fac_price_by_slug.get(fac.slug)
        if target_price and fac.price_cents < 10000:
            fac.price_cents = target_price

    phone_updates = {
        "liam.chen@example.com": "+91-9820145678",
        "sofia.patel@example.com": "+91-9845012345",
    }
    guest_rows = (
        await db.execute(select(Guest).where(Guest.email.in_(list(phone_updates.keys()))))
    ).scalars().all()
    for g in guest_rows:
        if not (g.phone or "").startswith("+91"):
            g.phone = phone_updates[g.email]

    await db.commit()


async def _seed_impl() -> None:
    await init_db()
    await init_mongo_indexes()

    now = datetime.now(timezone.utc)
    today = date.today()
    tomorrow = today + timedelta(days=1)

    async with AsyncSessionLocal() as db:
        existing_booking = (
            await db.execute(select(Booking).where(Booking.booking_ref == "RESORT-101"))
        ).scalar_one_or_none()
        if existing_booking:
            await ensure_seed_rooms(db, now)
            await ensure_seed_auth_accounts(db)
            await ensure_inr_catalog_and_phones(db)
            print("Seed data already present (RESORT-101 found); ensured 20 rooms, INR rates, +91 phones & AuthAccount logins.")
            return

        # 1. Rooms (5 per category: 101-105, 201-205, 301-305, 401-405)
        room_map = await ensure_seed_rooms(db, now)

        # 2. Guests
        guests_data = [
            ("Aarav Mehta", "aarav.mehta@example.com", "+91-9876543210", "PENDING", "PLATINUM"),
            ("Priya Nair", "priya.nair@example.com", "+91-9811122233", "ID_VERIFIED", "GOLD"),
            ("Liam Chen", "liam.chen@example.com", "+91-9820145678", "ID_VERIFIED", "GOLD"),
            ("Sofia Patel", "sofia.patel@example.com", "+91-9845012345", "PENDING", "SILVER"),
        ]
        guests: list[Guest] = []
        for name, email, phone, id_stat, tier in guests_data:
            g = Guest(
                full_name=name,
                email=email,
                phone=phone,
                id_verification_status=id_stat,
                loyalty_tier=tier,
            )
            db.add(g)
            guests.append(g)
        await db.flush()

        # 3. Bookings (Aarav arrives earliest -> highest housekeeping priority)
        bookings_spec = [
            ("RESORT-101", guests[0], room_map["101"], now + timedelta(minutes=20), False, "CONFIRMED"),
            ("RESORT-102", guests[1], room_map["102"], now + timedelta(hours=1), True, "CHECKED_IN"),
            ("RESORT-201", guests[2], room_map["201"], now - timedelta(hours=4), True, "CHECKED_IN"),
            ("RESORT-301", guests[3], room_map["301"], now + timedelta(hours=3), False, "CONFIRMED"),
        ]
        booking_map: dict[str, Booking] = {}
        for ref, guest, room, eta, checked_in, bstatus in bookings_spec:
            b = Booking(
                booking_ref=ref,
                guest_id=guest.id,
                room_id=room.id,
                eta_at=eta,
                check_in_at=now - timedelta(hours=2) if checked_in else None,
                check_out_at=now + timedelta(days=3),
                checked_in=checked_in,
                checked_out=False,
                status=bstatus,
            )
            db.add(b)
            booking_map[ref] = b
        await db.flush()

        # Initial room charges in folio (INR paise)
        for ref, booking in booking_map.items():
            db.add(
                BillingFolio(
                    booking_id=booking.id,
                    description=f"Resort stay deposit ({ref})",
                    category="ROOM",
                    amount_cents=450000,
                )
            )

        # 4. Staff Shifts
        staff_spec = [
            ("Maya Sharma", "HOUSEKEEPING", 2),
            ("Rohan Das", "HOUSEKEEPING", 1),
            ("Chef Kabir", "KITCHEN", 1),
            ("Elena Cruz", "CONCIERGE", 1),
            ("Vikram Rao", "AMENITIES", 0),
        ]
        staff_map: dict[str, StaffShift] = {}
        for sname, srole, load in staff_spec:
            s = StaffShift(
                staff_name=sname,
                role=srole,
                shift_start=now - timedelta(hours=2),
                shift_end=now + timedelta(hours=6),
                is_active=True,
                active_load=load,
            )
            db.add(s)
            staff_map[sname] = s
        await db.flush()

        # 5. Housekeeping Tasks ordered by guest ETA (only booked incoming rooms need pre-checkin inspection)
        tasks_spec = [
            (room_map["101"], booking_map["RESORT-101"], staff_map["Maya Sharma"], "PRE_CHECKIN", 95, "PENDING", "Early VIP arrival pre-arrival clean & check (ETA 20 min)"),
            (room_map["301"], booking_map["RESORT-301"], staff_map["Maya Sharma"], "PRE_CHECKIN", 60, "PENDING", "Suite arrival pre-arrival clean & check (ETA 3 hours)"),
        ]
        for r, b, st, ttype, prio, tstatus, notes in tasks_spec:
            db.add(
                Task(
                    room_id=r.id,
                    booking_id=b.id if b else None,
                    assigned_staff_id=st.id if st else None,
                    task_type=ttype,
                    priority_score=prio,
                    status=tstatus,
                    notes=notes,
                )
            )

        # 6. 15 Menu Items
        menu_items: list[MenuItem] = []
        for name, cat, desc, price, tags in MENU_SEED:
            mi = MenuItem(
                name=name,
                category=cat,
                description=desc,
                price_cents=price,
                dietary_tags=tags,
                in_stock=True,
            )
            db.add(mi)
            menu_items.append(mi)
        await db.flush()

        # 7. 7 Facilities + slots for today & tomorrow
        for slug, fname, cat, open_h, close_h, mins, cap, price in FACILITY_SEED:
            fac = Facility(
                slug=slug,
                name=fname,
                category=cat,
                open_hour=open_h,
                close_hour=close_h,
                slot_minutes=mins,
                capacity=cap,
                price_cents=price,
                is_active=True,
            )
            db.add(fac)
            await db.flush()

            for day in (today, tomorrow):
                cur_hour = open_h.hour
                while cur_hour < close_h.hour:
                    # Seed realistic baseline pool occupancy (14/20) on midday slot
                    baseline_booked = 14 if (slug == "pool" and day == today and cur_hour == 16) else 0
                    db.add(
                        FacilitySlot(
                            facility_id=fac.id,
                            slot_date=day,
                            start_time=time(cur_hour, 0),
                            end_time=time(cur_hour + 1, 0),
                            booked_count=baseline_booked,
                            capacity=cap,
                        )
                    )
                    cur_hour += 1

        # 8. Sample Dining Orders
        order1 = Order(
            booking_id=booking_map["RESORT-102"].id,
            guest_id=guests[1].id,
            room_number="102",
            status="PLACED",
            total_cents=menu_items[0].price_cents + menu_items[6].price_cents,
            assigned_staff_id=staff_map["Chef Kabir"].id,
            items=[
                OrderItem(menu_item_id=menu_items[0].id, quantity=1, unit_price_cents=menu_items[0].price_cents),
                OrderItem(menu_item_id=menu_items[6].id, quantity=1, unit_price_cents=menu_items[6].price_cents),
            ],
        )
        order2 = Order(
            booking_id=booking_map["RESORT-201"].id,
            guest_id=guests[2].id,
            room_number="201",
            status="PREPARING",
            total_cents=menu_items[9].price_cents,
            assigned_staff_id=staff_map["Chef Kabir"].id,
            items=[
                OrderItem(menu_item_id=menu_items[9].id, quantity=1, unit_price_cents=menu_items[9].price_cents),
            ],
        )
        db.add_all([order1, order2])
        await db.flush()

        db.add_all(
            [
                BillingFolio(
                    booking_id=booking_map["RESORT-102"].id,
                    description=f"In-room dining order #{str(order1.id)[:8]}",
                    category="DINING",
                    amount_cents=order1.total_cents,
                ),
                BillingFolio(
                    booking_id=booking_map["RESORT-201"].id,
                    description=f"In-room dining order #{str(order2.id)[:8]}",
                    category="DINING",
                    amount_cents=order2.total_cents,
                ),
            ]
        )
        await db.commit()
        await ensure_seed_auth_accounts(db)

    # 9. MongoDB Preferences, Order Status Logs & Sample Service Requests
    mongo = get_mongo_db()
    await mongo.guest_preferences.update_one(
        {"guest_id": str(guests[0].id)},
        {
            "$set": {
                "guest_id": str(guests[0].id),
                "dietary_restrictions": ["VEG"],
                "allergies": ["PEANUTS"],
                "room_temp_c": 21,
                "pillow_type": "FIRM",
                "notes": "Prefers quiet wing near pool.",
                "updated_at": now,
            }
        },
        upsert=True,
    )
    await mongo.guest_preferences.update_one(
        {"guest_id": str(guests[1].id)},
        {
            "$set": {
                "guest_id": str(guests[1].id),
                "dietary_restrictions": ["GLUTEN_FREE"],
                "allergies": [],
                "room_temp_c": 22,
                "pillow_type": "SOFT",
                "notes": "Morning masala dosa fan.",
                "updated_at": now,
            }
        },
        upsert=True,
    )

    await mongo.order_status_log.insert_many(
        [
            {"order_id": str(order1.id), "previous_status": None, "new_status": "PLACED", "actor": "SEED", "timestamp": now},
            {"order_id": str(order2.id), "previous_status": "PLACED", "new_status": "PREPARING", "actor": "KITCHEN", "timestamp": now},
        ]
    )

    await mongo.service_requests.insert_many(
        [
            {
                "booking_id": str(booking_map["RESORT-102"].id),
                "guest_id": str(guests[1].id),
                "room_number": "102",
                "category": "TOWELS",
                "description": "Two extra pool towels please",
                "status": "ASSIGNED",
                "assigned_staff_id": str(staff_map["Elena Cruz"].id),
                "assigned_staff_name": "Elena Cruz",
                "created_at": now - timedelta(minutes=5),
                "updated_at": now,
            },
            {
                "booking_id": str(booking_map["RESORT-201"].id),
                "guest_id": str(guests[2].id),
                "room_number": "201",
                "category": "AC_REPAIR",
                "description": "AC thermostat stuck at 25C",
                "status": "OPEN",
                "assigned_staff_id": None,
                "assigned_staff_name": None,
                "created_at": now - timedelta(seconds=30),
                "updated_at": now,
            },
        ]
    )

    print("Seeded 20 rooms (101-105 STANDARD, 201-205 DELUXE, 301-305 SUITE, 401-405 VILLA), 4 guests/bookings, 5 staff, 4 tasks, 15 menu items, 7 facilities, 2 orders, and MongoDB docs.")


if __name__ == "__main__":
    asyncio.run(seed_all())
