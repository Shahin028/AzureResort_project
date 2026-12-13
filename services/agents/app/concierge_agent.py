"""
Concierge Agent:
1. Classifies & assigns incoming service requests (`service.requested` -> `service.status`).
2. Recommends dining items by time-of-day + dietary preferences/allergies.
3. Handles natural-language booking/ordering requests via BFF tool calls
   (e.g. "book badminton at 6", "recommend vegan dinner", "order masala dosa").
"""

import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from bson import ObjectId

from app.config import settings
from app.tools import (
    assign_least_loaded_staff,
    get_mongo_db,
    publish_kafka_event,
    tool_check_availability,
    tool_create_booking,
    tool_get_menu_and_prefs,
    tool_place_order,
)

logger = logging.getLogger("hotel.agents.concierge")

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
    "gym": "gym",
    "fitness": "gym",
    "spa": "spa",
    "massage": "spa",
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
        # Resort guests asking "at 6" / "at 7" normally mean evening 18:00 / 19:00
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


async def _optional_llm_summary(user_msg: str, context_note: str) -> str | None:
    """Polish deterministic tool result with Gemini if LLM_API_KEY is configured."""
    if not settings.LLM_API_KEY:
        return None
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{settings.LLM_MODEL}"
        f":generateContent?key={settings.LLM_API_KEY}"
    )
    prompt = (
        "You are a concise luxury resort concierge. Rewrite this factual tool outcome in 1-2 friendly sentences "
        "without inventing any booking times, prices, or dishes.\n"
        f"Guest asked: {user_msg}\nTool result: {context_note}"
    )
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
            )
            if resp.status_code == 200:
                data = resp.json()
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        pass
    return None


async def handle_concierge_chat(
    booking_id: str,
    guest_id: str,
    room_number: str,
    message: str,
) -> dict[str, Any]:
    """Process guest natural-language chat using tools + optional LLM phrasing."""
    mongo = get_mongo_db()
    now = datetime.now(timezone.utc)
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

    lower = message.lower()
    tool_calls: list[str] = []
    reply = ""

    # 1. Amenity Booking Intent ("book badminton at 6", "reserve pool at 16:00")
    slug = detect_facility_slug(lower)
    if slug and any(w in lower for w in ("book", "reserve", "slot", "available", "play", "swim")):
        target_hour = parse_hour_from_text(lower)
        tool_calls.append(f"check_availability(slug={slug})")
        facs = await tool_check_availability(facility_slug=slug)
        if not facs or not facs[0]["slots"]:
            reply = f"Sorry, I couldn't find open slots for {slug.replace('_', ' ')} today."
        else:
            fac = facs[0]
            slots = fac["slots"]
            chosen = None
            if target_hour is not None:
                prefix = f"{target_hour:02d}:"
                chosen = next((s for s in slots if s["startTime"].startswith(prefix)), None)

            if chosen and chosen["availableSpots"] > 0 and "available" not in lower:
                tool_calls.append(f"create_booking(slot_id={chosen['id']})")
                try:
                    booked = await tool_create_booking(chosen["id"], guest_id, booking_id)
                    reply = (
                        f"Booked {booked['facilityName']} for you today at "
                        f"{booked['startTime'][:5]}–{booked['endTime'][:5]}!"
                    )
                except Exception as exc:
                    alt = next((s for s in slots if s["availableSpots"] > 0), None)
                    reply = (
                        f"Couldn't book that slot ({exc}). "
                        + (
                            f"Next open slot is {alt['startTime'][:5]} ({alt['availableSpots']} spots left)."
                            if alt
                            else "All slots today are currently full."
                        )
                    )
            else:
                alt = next((s for s in slots if s["availableSpots"] > 0), None)
                if chosen and chosen["availableSpots"] <= 0:
                    reply = (
                        f"{fac['name']} at {chosen['startTime'][:5]} is full. "
                        + (
                            f"Next available slot is {alt['startTime'][:5]} ({alt['availableSpots']} spots left)."
                            if alt
                            else "No remaining slots today."
                        )
                    )
                elif alt:
                    reply = (
                        f"{fac['name']} is currently '{fac['liveStatus']}'. "
                        f"Next open slot is {alt['startTime'][:5]} ({alt['availableSpots']} spots left)."
                    )
                else:
                    reply = f"{fac['name']} has no remaining slots today."

    # 2. Food Ordering Intent ("order masala dosa", "order fries")
    elif "order" in lower:
        menu_items, _ = await tool_get_menu_and_prefs(guest_id)
        matched = next(
            (m for m in menu_items if m["name"].lower() in lower or any(w in m["name"].lower() for w in lower.split() if len(w) > 3)),
            None,
        )
        if matched:
            tool_calls.append(f"place_order(item={matched['name']})")
            order = await tool_place_order(
                booking_id,
                guest_id,
                room_number,
                [{"menuItemId": matched["id"], "quantity": 1}],
            )
            reply = (
                f"Placed your order for 1× {matched['name']} (₹{order['totalCents'] / 100:,.2f}) "
                f"to Room {room_number} and sent it to the kitchen!"
            )
        else:
            reply = "I didn't catch the exact dish name—open Dining & Play to pick from our 15 menu items."

    # 3. Food Recommendation Intent ("recommend", "dinner", "breakfast", "hungry", "eat", "vegan")
    elif any(w in lower for w in ("recommend", "food", "eat", "dinner", "breakfast", "lunch", "snack", "vegan", "hungry")):
        tool_calls.append("check_menu_and_preferences")
        menu_items, prefs = await tool_get_menu_and_prefs(guest_id)
        picks = filter_menu_by_time_and_prefs(menu_items, prefs)
        if picks:
            names = ", ".join(f"{p['name']} (₹{p['priceCents'] / 100:,.2f})" for p in picks)
            pref_note = ""
            if prefs and (prefs.get("dietaryRestrictions") or prefs.get("allergies")):
                pref_note = f" tailored to your preferences ({', '.join(prefs.get('dietaryRestrictions', []))})"
            reply = f"Based on the time of day{pref_note}, I recommend: {names}."
        else:
            reply = "Our kitchen has fresh dishes ready in the Dining tab—let me know what you'd like to order!"

    # 4. General / Service Help Fallback
    else:
        reply = (
            "I can book resort amenities (e.g. 'book badminton at 6'), recommend meals based on your "
            "dietary preferences, or place dining orders for your room."
        )

    polished = await _optional_llm_summary(message, reply)
    final_reply = polished or reply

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
    return {"reply": final_reply, "tool_calls": tool_calls}
