"""Digital room key retrieval and door-lock JWT verification endpoints."""

import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Booking, CdcOutbox
from app.db.postgres import get_db
from app.db.redis_cache import cache_invalidate, cache_invalidate_prefix, room_readiness_key
from app.routers.ws import ws_manager
from app.services.key_service import issue_digital_key_if_eligible, verify_digital_key
from app.services.security import Principal, ensure_booking_access, require_auth

router = APIRouter(prefix="/api/keys", tags=["keys"])


class VerifyKeyRequest(BaseModel):
    token: str


@router.get("/{booking_id}")
async def get_booking_digital_key(
    booking_id: uuid.UUID,
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return active digital room key or explain why Key Guard withheld it."""
    ensure_booking_access(principal, str(booking_id))
    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    result = await issue_digital_key_if_eligible(db, booking)
    return {
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "room_number": booking.room.room_number,
        "room_status": booking.room.status,
        "id_verification_status": booking.guest.id_verification_status,
        **result,
    }


@router.post("/verify")
async def verify_door_unlock(
    body: VerifyKeyRequest,
    _principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Verify a signed JWT room key AND confirm housekeeping has marked the room CLEAN."""
    result = verify_digital_key(body.token)
    if not result.get("valid"):
        return result

    claims = result.get("claims") or {}
    booking_id_str = claims.get("booking_id")
    if booking_id_str:
        booking = (
            await db.execute(select(Booking).where(Booking.id == uuid.UUID(str(booking_id_str))))
        ).scalar_one_or_none()
        if not booking or booking.checked_out:
            return {"valid": False, "error": "Booking is inactive or checked out"}
        if booking.guest.id_verification_status != "ID_VERIFIED":
            return {"valid": False, "error": "Guest ID verification incomplete"}
        if booking.room.status not in ("CLEAN", "OCCUPIED"):
            return {
                "valid": False,
                "error": f"Room {booking.room.room_number} is {booking.room.status} — awaiting housekeeping CLEAN",
            }
        if booking.room.status == "CLEAN" or not booking.checked_in:
            now = datetime.now(timezone.utc)
            booking.room.status = "OCCUPIED"
            booking.room.updated_at = now
            booking.checked_in = True
            booking.status = "CHECKED_IN"
            if settings.CDC_MODE == "outbox":
                db.add(
                    CdcOutbox(
                        aggregate_type="room",
                        aggregate_id=booking.room.id,
                        topic="db.rooms",
                        payload={
                            "op": "u",
                            "after": {
                                "id": str(booking.room.id),
                                "room_number": booking.room.room_number,
                                "status": "OCCUPIED",
                            },
                        },
                    )
                )
            await db.commit()
            await asyncio.gather(
                cache_invalidate(room_readiness_key(str(booking.room.id))),
                cache_invalidate_prefix("room:availability:"),
            )
            await ws_manager.broadcast_many(
                ["staff:housekeeping", f"guest:{booking.id}"],
                {
                    "type": "room_status_changed",
                    "room_id": str(booking.room.id),
                    "room_number": booking.room.room_number,
                    "status": "OCCUPIED",
                    "updated_at": now.isoformat(),
                },
            )
    return result
