"""
Azure & Oak Resort AI Chatbot & Concierge Agent:
1. Powered by Google Gemini (`google-genai` Interactions API, `gemini-3.8-flash`) with live resort tools
   to answer any query about the hotel, rooms, tariffs, availability, dining menu, amenities,
   location/contact details, billing folio, digital keys, and to perform bookings/orders.
2. Falls back cleanly to a comprehensive live-DB deterministic resort assistant if no API key is configured.
3. Classifies & assigns incoming service requests (`service.requested` -> `service.status`).
"""

import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timezone
from typing import Any

from bson import ObjectId
from google import genai

from app.config import settings
from app.tools import (
    assign_least_loaded_staff,
    get_mongo_db,
    publish_kafka_event,
    tool_check_availability,
    tool_create_booking,
    tool_get_guest_stay,
    tool_get_menu_and_prefs,
    tool_get_room_inventory_and_rates,
    tool_place_order,
)

logger = logging.getLogger("hotel.agents.concierge")

RESORT_ABOUT_INFO: dict[str, Any] = {
    "resort_name": "Azure & Oak Home Stays",
    "address": "42 Cliffside Promenade, Kovalam Bay, Kerala 695527",
    "front_desk_phone": "+91 98470 55194",
    "reservations_whatsapp": "+91 98470 55148",
    "email": "concierge@azureandoak-stays.in",
    "check_in_time": "2:00 PM",
    "check_out_time": "11:00 AM (early checkout supported anytime after paying folio)",
    "currency": "INR (₹)",
    "payment_methods": ["UPI", "CARD", "CASH"],
    "digital_key_flow": (
        "Upload your Government ID during booking. Once Housekeeping completes pre-arrival room "
        "inspection and pushes your key, tap Unlock Room inside Stay & Key."
    ),
    "wifi": "Complimentary high-speed coastal fiber across all rooms, pool deck, and game lounge.",
    "room_tiers": [
        {"tier": "STANDARD", "name": "Olive Courtyard Studio", "rooms": "101-105", "base_inr": 4500, "extra_guest_inr": 800, "max_guests": 2},
        {"tier": "DELUXE", "name": "Azure Veranda Deluxe", "rooms": "201-205", "base_inr": 6800, "extra_guest_inr": 1100, "max_guests": 3},
        {"tier": "SUITE", "name": "Seaside Terrace Suite", "rooms": "301-305", "base_inr": 9500, "extra_guest_inr": 1500, "max_guests": 4},
        {"tier": "VILLA", "name": "Caldera Ocean Villa", "rooms": "401-405", "base_inr": 14000, "extra_guest_inr": 2000, "max_guests": 6},
    ],
}

FACILITY_ALIASES = {
    "pool": "pool",
    "swim": "pool",
    "swimming": "pool",
    "badminton": "badminton",
    "snooker": "snooker",
    "billiards": "snooker",
    "table tennis": "table_tennis",
    "ping pong": "table_tennis",
    "game room": "game_room",
    "arcade": "game_room",
    "games": "game_room",
    "gym": "gym",
    "fitness": "gym",
    "spa": "spa",
    "massage": "spa",
    "ayurvedic": "spa",
}


def classify_service_category(category: str, description: str) -> tuple[str, list[str]]:
    """Classify request and map to staff shift roles."""
    text = f"{category} {description}".upper()
    if "AC" in text or "MAINTENANCE" in text or "LEAK" in text or "LIGHT" in text:
        return "MAINTENANCE", ["MAINTENANCE", "CONCIERGE", "HOUSEKEEPING"]
    if "TOWEL" in text or "PILLOW" in text or "CLEAN" in text:
        return category.upper() if category else "TOWELS", ["HOUSEKEEPING", "CONCIERGE"]
    if "LATE_CHECKOUT" in text or "CHECKOUT" in text:
        return "LATE_CHECKOUT", ["CONCIERGE"]
    return category.upper() if category else "OTHER", ["CONCIERGE", "HOUSEKEEPING"]


def parse_hour_from_text(message: str) -> int | None:
    """Parse requested hour (0..23) from phrases like 'at 6', 'at 6pm', '18:00'."""
    m = re.search(r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", message.lower())
    if not m:
        return None
    hour = int(m.group(1))
    ampm = m.group(3)
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    elif ampm is None and 1 <= hour <= 9:
        hour += 12
    return hour if 0 <= hour <= 23 else None


def detect_facility_slug(message: str) -> str | None:
    lower = message.lower()
    for alias, slug in FACILITY_ALIASES.items():
        if alias in lower:
            return slug
    return None


def filter_menu_by_time_and_prefs(
    menu_items: list[dict[str, Any]],
    prefs: dict[str, Any] | None,
    hour: int | None = None,
) -> list[dict[str, Any]]:
    """Recommend dishes matching time of day, dietary restrictions, and allergy guardrails."""
    cur_hour = datetime.now().hour if hour is None else hour
    if 5 <= cur_hour < 11:
        target_cats = {"BREAKFAST", "BEVERAGES"}
    elif 11 <= cur_hour < 17:
        target_cats = {"SNACKS", "BEVERAGES", "MAIN_COURSE"}
    else:
        target_cats = {"MAIN_COURSE", "DESSERTS", "BEVERAGES"}

    restrictions = set((prefs or {}).get("dietaryRestrictions", []))
    allergies = [a.lower() for a in (prefs or {}).get("allergies", [])]

    matches: list[dict[str, Any]] = []
    for item in menu_items:
        if not item.get("inStock", True):
            continue
        if item["category"] not in target_cats:
            continue
        tags = set(item.get("dietaryTags", []))
        if restrictions and not restrictions.issubset(tags):
            continue
        desc_lower = f"{item['name']} {item.get('description', '')}".lower()
        if any(allergen in desc_lower for allergen in allergies):
            continue
        matches.append(item)

    return matches[:4]


async def classify_and_assign_service_request(payload: dict[str, Any]) -> None:
    """Kafka handler for `service.requested` -> assigns staff & publishes `service.status`."""
    req_id = payload.get("request_id")
    if not req_id:
        return

    norm_cat, roles = classify_service_category(
        str(payload.get("category", "")),
        str(payload.get("description", "")),
    )
    staff = await assign_least_loaded_staff(roles)
    now = datetime.now(timezone.utc)

    mongo = get_mongo_db()
    update_fields: dict[str, Any] = {
        "category": norm_cat,
        "status": "ASSIGNED" if staff else "OPEN",
        "updated_at": now,
    }
    if staff:
        update_fields["assigned_staff_id"] = staff["id"]
        update_fields["assigned_staff_name"] = staff["staff_name"]

    await mongo.service_requests.update_one(
        {"_id": ObjectId(req_id)},
        {"$set": update_fields},
    )

    await publish_kafka_event(
        "service.status",
        {
            "request_id": req_id,
            "booking_id": payload.get("booking_id"),
            "room_number": payload.get("room_number"),
            "category": norm_cat,
            "status": update_fields["status"],
            "assigned_staff_name": update_fields.get("assigned_staff_name"),
        },
        key=payload.get("booking_id"),
    )


def _gemini_tool_declarations() -> list[dict[str, Any]]:
    """Gemini Interactions API function declarations for Azure & Oak Resort."""
    return [
        {
            "type": "function",
            "name": "get_resort_overview",
            "description": (
                "Returns Azure & Oak Home Stays overview: location/address, +91 contact numbers, "
                "email, check-in/out timings, digital key unlock instructions, Wi-Fi, payment methods (UPI/Card/Cash), "
                "and all 4 room tiers with base and extra-guest INR rates."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "get_room_tiers_and_availability",
            "description": (
                "Checks live room availability, room numbers (101-405), capacities, and INR pricing "
                "for specific check-in/check-out dates and member count."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "check_in_date": {"type": "string", "description": "YYYY-MM-DD optional"},
                    "check_out_date": {"type": "string", "description": "YYYY-MM-DD optional"},
                    "guests_count": {"type": "integer", "description": "Party size 1-6"},
                    "room_type": {"type": "string", "description": "Optional: STANDARD, DELUXE, SUITE, or VILLA"},
                },
            },
        },
        {
            "type": "function",
            "name": "get_dining_menu",
            "description": (
                "Fetches the live resort dining menu (15 dishes across Breakfast, Snacks, Beverages, "
                "Main Course, Desserts) with INR prices, dietary tags, and guest preferences."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "Optional filter: BREAKFAST, SNACKS, BEVERAGES, MAIN_COURSE, DESSERTS"},
                },
            },
        },
        {
            "type": "function",
            "name": "get_facilities_and_slots",
            "description": (
                "Checks live resort amenities/games (pool, badminton, snooker, table_tennis, game_room, gym, spa), "
                "opening hours, INR fees, capacities, and open time slots for a date."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "slot_date": {"type": "string", "description": "YYYY-MM-DD (defaults to today)"},
                    "facility_slug": {"type": "string", "description": "Optional slug: pool, badminton, snooker, table_tennis, game_room, gym, spa"},
                },
            },
        },
        {
            "type": "function",
            "name": "get_my_stay_and_bill",
            "description": (
                "Returns the current guest's booking ref, room number, room status, digital key readiness, "
                "and itemized INR billing folio (total, paid, balance due)."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "book_facility_slot",
            "description": "Reserves an amenity or game time slot for the active guest.",
            "parameters": {
                "type": "object",
                "properties": {
                    "facility_slug": {"type": "string", "description": "One of pool, badminton, snooker, table_tennis, game_room, gym, spa"},
                    "hour": {"type": "integer", "description": "24-hour start hour e.g. 18 for 6 PM"},
                    "slot_date": {"type": "string", "description": "YYYY-MM-DD optional (defaults to today)"},
                    "players_count": {"type": "integer", "description": "Number of members joining (default 1)"},
                },
                "required": ["facility_slug", "hour"],
            },
        },
        {
            "type": "function",
            "name": "place_dining_order",
            "description": "Places a room-billed in-room dining order when the guest explicitly asks to order food or beverages.",
            "parameters": {
                "type": "object",
                "properties": {
                    "item_name": {"type": "string", "description": "Exact or partial dish name from the menu"},
                    "quantity": {"type": "integer", "description": "Quantity to order (default 1)"},
                },
                "required": ["item_name"],
            },
        },
    ]


async def _execute_tool_call(
    name: str,
    arguments: dict[str, Any],
    booking_id: str,
    guest_id: str,
    room_number: str,
    tool_calls_log: list[str],
) -> Any:
    """Execute one declared chatbot tool against live BFF/DB services."""
    tool_calls_log.append(name)

    if name == "get_resort_overview":
        return RESORT_ABOUT_INFO

    if name == "get_room_tiers_and_availability":
        return await tool_get_room_inventory_and_rates(
            check_in_date=arguments.get("check_in_date"),
            check_out_date=arguments.get("check_out_date"),
            guests_count=int(arguments.get("guests_count") or 1),
            room_type=arguments.get("room_type"),
        )

    if name == "get_dining_menu":
        items, prefs = await tool_get_menu_and_prefs(guest_id or None)
        cat = str(arguments.get("category") or "").upper()
        if cat:
            items = [m for m in items if m["category"] == cat]
        return {
            "currency": "INR (₹)",
            "guest_preferences": prefs,
            "items": [
                {
                    "name": m["name"],
                    "category": m["category"],
                    "price_inr": m["priceCents"] / 100,
                    "dietary_tags": m.get("dietaryTags", []),
                    "in_stock": m.get("inStock", True),
                    "description": m.get("description", ""),
                }
                for m in items
            ],
        }

    if name == "get_facilities_and_slots":
        facs = await tool_check_availability(
            slot_date=arguments.get("slot_date") or date.today().isoformat(),
            facility_slug=arguments.get("facility_slug"),
        )
        return [
            {
                "slug": f["slug"],
                "name": f["name"],
                "category": f.get("category"),
                "fee_inr": (f.get("priceCents") or 0) / 100,
                "hours": (
                    f"{f['slots'][0]['startTime'][:5]}-{f['slots'][-1]['endTime'][:5]}"
                    if f.get("slots")
                    else "06:00-22:00"
                ),
                "capacity_per_slot": f.get("capacity"),
                "live_status": f.get("liveStatus"),
                "open_slots": [
                    f"{s['startTime'][:5]} ({s['availableSpots']}/{s['capacity']} spots)"
                    for s in f.get("slots", [])
                    if s.get("availableSpots", 0) > 0
                ][:8],
            }
            for f in facs
        ]

    if name == "get_my_stay_and_bill":
        if not booking_id:
            return {"has_active_booking": False, "note": "Guest has not reserved a room yet."}
        stay = await tool_get_guest_stay(booking_id)
        return stay or {"has_active_booking": False}

    if name == "book_facility_slot":
        if not guest_id or not booking_id:
            return {"error": "Please reserve a room first in the Explore tab before booking amenity slots."}
        slug = str(arguments.get("facility_slug") or "")
        hour = int(arguments.get("hour") or 18)
        slot_date = arguments.get("slot_date") or date.today().isoformat()
        players = max(1, int(arguments.get("players_count") or 1))
        facs = await tool_check_availability(slot_date=slot_date, facility_slug=slug)
        if not facs or not facs[0].get("slots"):
            return {"error": f"No slots found for {slug} on {slot_date}."}
        prefix = f"{hour:02d}:"
        chosen = next((s for s in facs[0]["slots"] if s["startTime"].startswith(prefix)), None)
        if not chosen or chosen["availableSpots"] < players:
            return {
                "error": f"Requested hour {prefix}00 is unavailable for {players} guest(s).",
                "open_slots": [
                    f"{s['startTime'][:5]} ({s['availableSpots']} spots)"
                    for s in facs[0]["slots"]
                    if s["availableSpots"] >= players
                ][:5],
            }
        booked = await tool_create_booking(chosen["id"], guest_id, booking_id, guests_count=players)
        return {"booked": booked}

    if name == "place_dining_order":
        if not guest_id or not booking_id or not room_number:
            return {"error": "Please reserve a room first so kitchen orders can be delivered and billed to your room."}
        item_query = str(arguments.get("item_name") or "").lower().strip()
        qty = max(1, min(10, int(arguments.get("quantity") or 1)))
        items, _ = await tool_get_menu_and_prefs(guest_id)
        matched = next(
            (m for m in items if item_query in m["name"].lower() or m["name"].lower() in item_query),
            None,
        )
        if not matched:
            return {"error": f"Could not find '{item_query}' on the menu.", "available_items": [m["name"] for m in items]}
        order = await tool_place_order(
            booking_id,
            guest_id,
            room_number,
            [{"menuItemId": matched["id"], "quantity": qty}],
        )
        return {"ordered": matched["name"], "quantity": qty, "total_inr": order["totalCents"] / 100, "room_number": room_number}

    return {"error": f"Unknown tool: {name}"}


_genai_client: genai.Client | None = None
_genai_client_key: str = ""
_catalog_cache: dict[str, tuple[float, Any]] = {}


def _get_genai_client(api_key: str) -> genai.Client:
    global _genai_client, _genai_client_key
    if _genai_client is None or _genai_client_key != api_key:
        _genai_client = genai.Client(api_key=api_key)
        _genai_client_key = api_key
    return _genai_client


async def _cached_fetch(key: str, ttl_sec: float, fn) -> Any:
    now_mono = time.monotonic()
    hit = _catalog_cache.get(key)
    if hit and (now_mono - hit[0]) < ttl_sec:
        return hit[1]
    val = await fn()
    _catalog_cache[key] = (now_mono, val)
    return val


async def _build_live_resort_context(booking_id: str, guest_id: str) -> str:
    """Gather compact live resort snapshot concurrently (<30ms) so Q&A answers in 1 Gemini turn."""
    today_iso = date.today().isoformat()
    rooms_task = _cached_fetch(f"rooms:{today_iso}", 15.0, tool_get_room_inventory_and_rates)
    menu_task = _cached_fetch(f"menu:{guest_id or 'anon'}", 25.0, lambda: tool_get_menu_and_prefs(guest_id or None))
    fac_task = _cached_fetch(f"fac:{today_iso}", 15.0, lambda: tool_check_availability(slot_date=today_iso))
    stay_task = tool_get_guest_stay(booking_id) if booking_id else asyncio.sleep(0, result=None)

    inv, menu_res, facs, stay = await asyncio.gather(
        rooms_task,
        menu_task,
        fac_task,
        stay_task,
        return_exceptions=True,
    )

    tier_lines = []
    for t in RESORT_ABOUT_INFO["room_tiers"]:
        schedule = ", ".join(
            f"{g}g=₹{t['base_inr'] + (g - 1) * t['extra_guest_inr']:,}"
            for g in range(1, t["max_guests"] + 1)
        )
        tier_lines.append(
            f"{t['name']} ({t['tier']} Rooms {t['rooms']}, max {t['max_guests']}): [{schedule}]/night"
        )
    overview_line = (
        f"RESORT OVERVIEW: {RESORT_ABOUT_INFO['resort_name']} | {RESORT_ABOUT_INFO['address']} | "
        f"Front Desk: {RESORT_ABOUT_INFO['front_desk_phone']} | WhatsApp: {RESORT_ABOUT_INFO['reservations_whatsapp']} | "
        f"Email: {RESORT_ABOUT_INFO['email']} | Check-in: {RESORT_ABOUT_INFO['check_in_time']}, "
        f"Check-out: {RESORT_ABOUT_INFO['check_out_time']} | Payments: UPI, Card, Cash | "
        f"Digital Key: {RESORT_ABOUT_INFO['digital_key_flow']} | Wi-Fi: {RESORT_ABOUT_INFO['wifi']}"
    )
    lines = [
        overview_line,
        "ROOM TIERS NIGHTLY RATES BY GUEST COUNT (INR): " + "; ".join(tier_lines),
    ]

    if isinstance(inv, dict) and inv.get("rooms"):
        avail_by_tier: dict[str, list[str]] = {}
        for rm in inv["rooms"]:
            if rm.get("available"):
                avail_by_tier.setdefault(rm["room_type"], []).append(rm["room_number"])
        avail_txt = ", ".join(f"{k}: {'/'.join(v)}" for k, v in avail_by_tier.items()) or "None for default dates"
        lines.append(f"LIVE AVAILABILITY ({inv['check_in']} to {inv['check_out']}): {avail_txt}")

    if isinstance(menu_res, tuple):
        items, prefs = menu_res
        menu_txt = "; ".join(
            f"{m['name']} [{m['category']}, {','.join(m.get('dietaryTags', [])) or 'STD'}, ₹{m['priceCents']/100:,.0f}, {'InStock' if m.get('inStock', True) else 'Out'}]"
            for m in items
        )
        lines.append(f"MENU (15 dishes): {menu_txt}")
        if prefs:
            lines.append(f"GUEST DIETARY PREFS: {json.dumps(prefs)}")

    if isinstance(facs, list):
        fac_parts = []
        for f in facs:
            slots = f.get("slots") or []
            hrs = f"{slots[0]['startTime'][:5]}-{slots[-1]['endTime'][:5]}" if slots else "06:00-22:00"
            fee = "Free" if not f.get("priceCents") else f"₹{f['priceCents']/100:,.0f}"
            open_slots = ", ".join(f"{s['startTime'][:5]}({s['availableSpots']}/{s['capacity']})" for s in slots if s.get("availableSpots", 0) > 0)[:80]
            fac_parts.append(f"{f['name']} ({hrs}, {fee}, max {f.get('capacity')}, open today: {open_slots or 'full'})")
        lines.append("AMENITIES TODAY: " + "; ".join(fac_parts))

    if isinstance(stay, dict):
        folio_txt = ", ".join(f"{it['description']}=₹{it['amount_inr']:,.2f}" for it in stay.get("folio_items", []))
        lines.append(
            f"ACTIVE STAY: Ref {stay['booking_ref']} | Room {stay['room_number']} ({stay['room_type']}, status {stay['room_status']}) | "
            f"Digital Key: {'Issued' if stay['has_digital_key'] else 'Pending Housekeeping Pre-Check'} | "
            f"Total ₹{stay['folio_total_inr']:,.2f} | Paid ₹{stay['paid_inr']:,.2f} | Balance Due ₹{stay['balance_due_inr']:,.2f} | Items: {folio_txt}"
        )

    return "\n".join(lines)


async def _run_gemini_chatbot(
    booking_id: str,
    guest_id: str,
    room_number: str,
    message: str,
    history_rows: list[dict[str, str]],
    tool_calls_log: list[str],
) -> str | None:
    """Call Google Gemini Interactions API (`gemini-3.8-flash`) with low thinking & pre-loaded live context."""
    api_key = settings.resolved_gemini_api_key()
    if not api_key:
        return None

    model = settings.resolved_gemini_model()
    lower = message.lower()
    needs_action_or_custom_dates = any(
        w in lower for w in ("book", "reserve", "order", "tomorrow", "next week", "2026-", "2027-")
    )
    tools = _gemini_tool_declarations() if needs_action_or_custom_dates else None
    live_context = await _build_live_resort_context(booking_id=booking_id, guest_id=guest_id)

    system_instruction = (
        f"You are the friendly AI Resort Concierge for Azure & Oak Home Stays (Kovalam Bay, Kerala, India). "
        f"Today is {date.today().isoformat()}.\n"
        "Answer questions directly from the LIVE RESORT SNAPSHOT below in ONE concise response (do not call tools unless booking an amenity, ordering food, or checking non-default dates). "
        "Format all prices in INR (₹) cleanly. Write in crisp plain text using simple bullets (•) — NO Markdown tables, ### headings, or **bold asterisks**.\n\n"
        f"{live_context}"
    )

    conv_input: list[dict[str, Any]] = []
    for turn in history_rows[-6:]:
        text_val = (turn.get("message") or "").strip()
        if not text_val:
            continue
        if turn.get("sender") == "GUEST":
            conv_input.append({"type": "user_input", "content": [{"type": "text", "text": text_val}]})
        else:
            conv_input.append({"type": "model_output", "content": [{"type": "text", "text": text_val}]})
    conv_input.append({"type": "user_input", "content": [{"type": "text", "text": message}]})

    client = _get_genai_client(api_key)
    thinking_level = "minimal" if "lite" in model.lower() else "low"
    gen_cfg = {"thinking_level": thinking_level, "max_output_tokens": 450}

    try:
        for _ in range(3):
            create_kwargs: dict[str, Any] = {
                "model": model,
                "store": False,
                "system_instruction": system_instruction,
                "input": conv_input,
                "generation_config": gen_cfg,
            }
            if tools:
                create_kwargs["tools"] = tools

            interaction = await asyncio.to_thread(lambda kw=create_kwargs: client.interactions.create(**kw))
            steps = interaction.steps or []
            for step in steps:
                conv_input.append(step.model_dump())

            fn_steps = [s for s in steps if getattr(s, "type", None) == "function_call"]
            if not fn_steps:
                if interaction.output_text:
                    return interaction.output_text.strip()
                break

            for fc in fn_steps:
                args = fc.arguments if isinstance(fc.arguments, dict) else {}
                try:
                    res = await _execute_tool_call(
                        fc.name,
                        args,
                        booking_id=booking_id,
                        guest_id=guest_id,
                        room_number=room_number,
                        tool_calls_log=tool_calls_log,
                    )
                except Exception as exc:
                    res = {"error": str(exc)}
                conv_input.append(
                    {
                        "type": "function_result",
                        "name": fc.name,
                        "call_id": fc.id,
                        "result": [{"type": "text", "text": json.dumps(res, default=str)}],
                    }
                )
    except Exception as exc:
        logger.warning("Gemini interaction failed; falling back to local assistant: %s", exc)
    return None


async def _smart_resort_fallback(
    booking_id: str,
    guest_id: str,
    room_number: str,
    message: str,
    tool_calls: list[str],
) -> str:
    """Comprehensive live-DB resort chatbot fallback when Gemini API key is unconfigured/unreachable."""
    lower = message.lower()

    # 1. Explicit Facility Booking ("book badminton at 6", "reserve spa at 4pm")
    slug = detect_facility_slug(lower)
    if slug and any(w in lower for w in ("book", "reserve", "slot", "available", "play", "swim", "timing", "hour", "price", "fee")):
        target_hour = parse_hour_from_text(lower)
        tool_calls.append(f"check_availability(slug={slug})")
        facs = await tool_check_availability(facility_slug=slug)
        if not facs or not facs[0]["slots"]:
            return f"Sorry, I couldn't find open slots for {slug.replace('_', ' ')} today."
        fac = facs[0]
        slots = fac["slots"]
        fee_label = f"₹{fac['priceCents'] / 100:,.2f}" if fac.get("priceCents", 0) > 0 else "Complimentary"
        hours_label = (
            f"{slots[0]['startTime'][:5]}–{slots[-1]['endTime'][:5]}"
            if slots
            else "06:00–22:00"
        )
        if any(w in lower for w in ("book", "reserve")) and target_hour is not None:
            if not booking_id or not guest_id:
                return (
                    f"{fac['name']} ({hours_label}, {fee_label}) has slots available, "
                    "please reserve your room in Explore first to book amenities onto your stay."
                )
            prefix = f"{target_hour:02d}:"
            chosen = next((s for s in slots if s["startTime"].startswith(prefix)), None)
            if chosen and chosen["availableSpots"] > 0:
                tool_calls.append(f"create_booking(slot_id={chosen['id']})")
                try:
                    booked = await tool_create_booking(chosen["id"], guest_id, booking_id)
                    return (
                        f"Booked {booked['facilityName']} ({fee_label}) for you today at "
                        f"{booked['startTime'][:5]}–{booked['endTime'][:5]}!"
                    )
                except Exception as exc:
                    return f"Could not complete that booking ({exc})."
        open_list = [f"{s['startTime'][:5]} ({s['availableSpots']}/{s['capacity']} spots)" for s in slots if s["availableSpots"] > 0][:5]
        return (
            f"{fac['name']} is open {hours_label} • Fee: {fee_label} • Max {fac.get('capacity')} per slot. "
            + (f"Open slots today: {', '.join(open_list)}." if open_list else "All slots today are currently full.")
        )

    # 2. Explicit Food Ordering ("order masala dosa")
    if lower.startswith("order ") or " order " in f" {lower} ":
        if not booking_id or not guest_id or not room_number:
            return "Please reserve a room in Explore first so we can deliver dining orders to your room."
        menu_items, _ = await tool_get_menu_and_prefs(guest_id)
        matched = next(
            (m for m in menu_items if m["name"].lower() in lower or any(w in m["name"].lower() for w in lower.split() if len(w) > 3)),
            None,
        )
        if matched:
            tool_calls.append(f"place_order(item={matched['name']})")
            order = await tool_place_order(booking_id, guest_id, room_number, [{"menuItemId": matched["id"], "quantity": 1}])
            return (
                f"Placed your order for 1× {matched['name']} (₹{order['totalCents'] / 100:,.2f}) "
                f"to Room {room_number} and sent it to the kitchen!"
            )

    # 3. Guest Stay, Digital Key, Bill / Folio / Payment / Checkout queries
    if any(w in lower for w in ("bill", "folio", "balance", "due", "paid", "upi", "pay", "checkout", "check-out", "digital key", "unlock", "my room", "my stay")):
        if booking_id:
            tool_calls.append("get_my_stay_and_bill")
            stay = await tool_get_guest_stay(booking_id)
            if stay:
                lines_txt = "; ".join(f"{it['description']}: ₹{it['amount_inr']:,.2f}" for it in stay["folio_items"][:6])
                return (
                    f"Stay {stay['booking_ref']} (Room {stay['room_number']} • {stay['room_type']}): "
                    f"Status is {stay['room_status']}, Digital Key is {'Ready/Issued' if stay['has_digital_key'] else 'Pending Housekeeping Pre-Check'}. "
                    f"Folio Total: ₹{stay['folio_total_inr']:,.2f} | Paid: ₹{stay['paid_inr']:,.2f} | Balance Due: ₹{stay['balance_due_inr']:,.2f}. "
                    f"Charges: {lines_txt}. You can pay via UPI, Card, or Cash and check out early anytime in the Checkout tab."
                )
        return (
            "You can pay your itemized folio (room, dining & paid amenities) via UPI, Card, or Cash in the Checkout tab. "
            "Check-out is 11:00 AM, and early checkout is available anytime once your balance reaches ₹0.00."
        )

    # 4. Rooms, Tariffs, Capacity, Availability queries
    if any(w in lower for w in ("room", "villa", "suite", "deluxe", "standard", "rate", "tariff", "price", "cost", "available", "availability", "book room", "guest", "member", "capacity", "stay")):
        tool_calls.append("get_room_tiers_and_availability")
        inv = await tool_get_room_inventory_and_rates()
        tiers_summary = (
            "• Olive Courtyard Studio (STANDARD, Rooms 101–105): ₹4,500/night (+₹800/extra guest, max 2)\n"
            "• Azure Veranda Deluxe (DELUXE, Rooms 201–205): ₹6,800/night (+₹1,100/extra guest, max 3)\n"
            "• Seaside Terrace Suite (SUITE, Rooms 301–305): ₹9,500/night (+₹1,500/extra guest, max 4)\n"
            "• Caldera Ocean Villa (VILLA, Rooms 401–405): ₹14,000/night (+₹2,000/extra guest, max 6)"
        )
        avail_by_tier: dict[str, list[str]] = {}
        for rm in inv.get("rooms", []):
            if rm["available"]:
                avail_by_tier.setdefault(rm["room_type"], []).append(rm["room_number"])
        avail_txt = ", ".join(f"{t}: {', '.join(nums)}" for t, nums in avail_by_tier.items()) or "Check Explore tab for custom dates."
        return (
            f"Azure & Oak Home Stays offers 20 coastal residences across 4 tiers (INR):\n{tiers_summary}\n"
            f"Available for {inv['check_in']} to {inv['check_out']}: {avail_txt}."
        )

    # 5. Dining, Food, Menu, Vegan/Breakfast/Dinner recommendations
    if any(w in lower for w in ("food", "menu", "eat", "dining", "recommend", "breakfast", "lunch", "dinner", "snack", "drink", "beverage", "dessert", "vegan", "vegetarian", "veg", "gluten", "hungry", "kitchen")):
        tool_calls.append("get_dining_menu")
        menu_items, prefs = await tool_get_menu_and_prefs(guest_id or None)
        if "recommend" in lower and any(w in lower for w in ("dinner", "breakfast", "lunch", "vegan", "snack")):
            picks = filter_menu_by_time_and_prefs(menu_items, prefs)
            if picks:
                names = ", ".join(f"{p['name']} (₹{p['priceCents'] / 100:,.2f})" for p in picks)
                return f"Top chef recommendations right now: {names}."
        in_stock = [m for m in menu_items if m.get("inStock", True)]
        if "vegan" in lower:
            in_stock = [m for m in in_stock if "VEGAN" in m.get("dietaryTags", [])]
        elif "veg" in lower and "non" not in lower:
            in_stock = [m for m in in_stock if "VEG" in m.get("dietaryTags", []) or "VEGAN" in m.get("dietaryTags", [])]
        sample = ", ".join(f"{m['name']} (₹{m['priceCents'] / 100:,.2f})" for m in in_stock[:8])
        return (
            f"In-Room Dining features 15 fresh dishes across Breakfast, Snacks, Beverages, Main Course & Desserts. "
            f"Highlights: {sample}. Ask me to order any dish or view the full menu in Dining & Play!"
        )

    # 6. Amenities / Games / Pool / Spa overview
    if any(w in lower for w in ("amenity", "amenities", "facility", "facilities", "game", "games", "sport", "pool", "spa", "gym", "badminton", "snooker", "tennis", "arcade")):
        tool_calls.append("get_facilities_and_slots")
        facs = await tool_check_availability()
        parts = []
        for f in facs:
            fee_val = f.get("priceCents", 0)
            fee_str = "Complimentary" if fee_val == 0 else f"₹{fee_val / 100:,.0f}"
            parts.append(f"{f['name']} ({fee_str}, cap {f.get('capacity')})")
        summary = "; ".join(parts)
        return f"Resort amenities & club access today: {summary}. You can reserve any slot with your group size in Dining & Play or ask me to book an hour!"

    # 7. Resort Overview, About, Location, Phone, Check-In, Wi-Fi, Help
    return (
        f"Welcome to {RESORT_ABOUT_INFO['resort_name']}! Located at {RESORT_ABOUT_INFO['address']}.\n"
        f"• 24/7 Front Desk: {RESORT_ABOUT_INFO['front_desk_phone']} | Reservations & WhatsApp: {RESORT_ABOUT_INFO['reservations_whatsapp']}\n"
        f"• Email: {RESORT_ABOUT_INFO['email']} | Check-in: {RESORT_ABOUT_INFO['check_in_time']}, Check-out: {RESORT_ABOUT_INFO['check_out_time']}\n"
        "Ask me anything about our rooms & INR rates, live availability, food menu, games/pool/spa slots, Wi-Fi, digital keys, or your bill!"
    )


async def handle_concierge_chat(
    booking_id: str,
    guest_id: str,
    room_number: str,
    message: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Process guest natural-language chat using Gemini (`gemini-3.8-flash`) + live tools + fallback."""
    mongo = get_mongo_db()
    now = datetime.now(timezone.utc)

    past_history: list[dict[str, str]] = list(history or [])
    if booking_id:
        try:
            cursor = mongo.chat_messages.find({"booking_id": booking_id}).sort("created_at", -1).limit(8)
            docs = await cursor.to_list(length=8)
            past_history = [
                {"sender": d.get("sender", "GUEST"), "message": d.get("message", "")}
                for d in reversed(docs)
            ]
        except Exception as exc:
            logger.debug("Chat history lookup skipped: %s", exc)
        await mongo.chat_messages.insert_one(
            {
                "booking_id": booking_id,
                "guest_id": guest_id,
                "sender": "GUEST",
                "message": message,
                "tool_calls": [],
                "created_at": now,
            }
        )

    tool_calls: list[str] = []
    final_reply = await _run_gemini_chatbot(
        booking_id=booking_id,
        guest_id=guest_id,
        room_number=room_number,
        message=message,
        history_rows=past_history,
        tool_calls_log=tool_calls,
    )
    engine_used = "gemini"
    if not final_reply:
        engine_used = "resort_assistant_fallback"
        final_reply = await _smart_resort_fallback(
            booking_id=booking_id,
            guest_id=guest_id,
            room_number=room_number,
            message=message,
            tool_calls=tool_calls,
        )

    if booking_id:
        await mongo.chat_messages.insert_one(
            {
                "booking_id": booking_id,
                "guest_id": guest_id,
                "sender": "CONCIERGE_AGENT",
                "message": final_reply,
                "tool_calls": tool_calls,
                "created_at": datetime.now(timezone.utc),
            }
        )

    return {"reply": final_reply, "tool_calls": tool_calls, "engine": engine_used}
