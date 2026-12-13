"""Key Guard validation and signed expiring JWT digital room key issuance."""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Booking
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.key_service")


async def validate_key_guard(booking: Booking) -> tuple[bool, str]:
    """
    Validate ID verification and room cleanliness before issuing any digital key.
    Uses Agents Key Guard endpoint when available, with deterministic local fallback.
    """
    guest = booking.guest
    room = booking.room

    try:
        async with httpx.AsyncClient(timeout=0.35) as client:
            resp = await client.post(
                f"{settings.AGENTS_URL}/agents/key-guard/validate",
                json={
                    "booking_id": str(booking.id),
                    "guest_id": str(guest.id),
                    "id_verification_status": guest.id_verification_status,
                    "room_status": room.status,
                    "checked_out": booking.checked_out,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                return bool(data.get("approved")), str(data.get("reason", "Checked by Key Guard"))
    except Exception as exc:
        # Agents service is optional in Phase P3 and runs standalone in Phase P6
        logger.debug("Key Guard service unreachable; falling back to local check: %s", exc)

    if booking.checked_out or booking.status == "CHECKED_OUT":
        return False, "Booking is already checked out"
    if guest.id_verification_status != "ID_VERIFIED":
        return False, "Guest ID is not verified yet"
    if room.status not in ("CLEAN", "OCCUPIED"):
        return False, f"Room {room.room_number} is {room.status}, waiting for CLEAN"
    return True, f"ID verified and room is {room.status}"


async def issue_digital_key_if_eligible(
    db: AsyncSession,
    booking: Booking,
) -> dict[str, Any]:
    """Issue and persist a signed expiring JWT digital key if Key Guard approves."""
    approved, reason = await validate_key_guard(booking)
    if not approved:
        log_event(
            logger,
            logging.INFO,
            "key_guard_denied",
            reason,
            booking_id=str(booking.id),
            room_number=booking.room.room_number,
        )
        return {"issued": False, "reason": reason, "token": None, "expires_at": None}

    # Reuse valid unexpired key if already issued for this room stay
    now = datetime.now(timezone.utc)
    if (
        booking.digital_key_token
        and booking.digital_key_expires_at
        and booking.digital_key_expires_at > now
    ):
        return {
            "issued": True,
            "reason": "Active digital key already issued",
            "token": booking.digital_key_token,
            "expires_at": booking.digital_key_expires_at,
            "jti": booking.digital_key_jti,
        }

    jti = uuid.uuid4().hex
    expires_at = now + timedelta(hours=settings.DIGITAL_KEY_TTL_HOURS)
    payload = {
        "jti": jti,
        "sub": str(booking.guest_id),
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "room_id": str(booking.room_id),
        "room_number": booking.room.room_number,
        "scope": "room_door_unlock",
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)

    booking.digital_key_jti = jti
    booking.digital_key_token = token
    booking.digital_key_expires_at = expires_at
    if not booking.checked_in:
        booking.checked_in = True
        booking.check_in_at = now
        booking.status = "CHECKED_IN"

    await db.commit()
    await db.refresh(booking)

    log_event(
        logger,
        logging.INFO,
        "key_issued",
        f"Issued digital key for room {booking.room.room_number}",
        booking_id=str(booking.id),
        room_number=booking.room.room_number,
        jti=jti,
    )
    return {
        "issued": True,
        "reason": "Digital room key issued",
        "token": token,
        "expires_at": expires_at,
        "jti": jti,
    }


def verify_digital_key(token: str) -> dict[str, Any]:
    """Verify JWT signature and expiry for door-lock simulation."""
    try:
        claims = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
        )
        return {"valid": True, "claims": claims}
    except jwt.ExpiredSignatureError:
        return {"valid": False, "error": "Digital key expired"}
    except jwt.InvalidTokenError as exc:
        return {"valid": False, "error": f"Invalid digital key: {exc}"}
