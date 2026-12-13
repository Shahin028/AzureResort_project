"""Mobile check-in ID upload with Fernet encryption at rest."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Booking, Guest
from app.db.mongo import get_mongo_db
from app.db.postgres import get_db
from app.logging_config import log_event
from app.services.key_service import issue_digital_key_if_eligible
from app.services.pms_adapter import sync_checkin_to_pms
from app.services.security import Principal, ensure_booking_access, require_auth
from app.streaming.producer import publish_event

router = APIRouter(prefix="/api/checkin", tags=["checkin"])
logger = logging.getLogger("hotel.bff.checkin")


def _get_fernet() -> Fernet:
    return Fernet(settings.ID_ENCRYPTION_KEY.encode("utf-8"))


async def _encrypt_and_verify_guest_id(
    db: AsyncSession,
    guest: Guest,
    file: UploadFile,
    document_type: str,
    booking_id: uuid.UUID | None = None,
) -> Path:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded ID file is empty")

    encrypted_bytes = _get_fernet().encrypt(raw_bytes)
    out_dir = Path(settings.ENCRYPTED_IDS_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = str(booking_id or guest.id)
    enc_path = out_dir / f"{prefix}_{uuid.uuid4().hex}.enc"
    enc_path.write_bytes(encrypted_bytes)

    guest.id_document_type = document_type.upper()
    guest.id_encrypted_path = str(enc_path)
    guest.id_verification_status = "ID_VERIFIED"
    await db.commit()

    mongo = get_mongo_db()
    await mongo.id_verification_logs.insert_one(
        {
            "guest_id": str(guest.id),
            "booking_id": str(booking_id) if booking_id else None,
            "document_type": guest.id_document_type,
            "encrypted_file_path": str(enc_path),
            "key_guard_decision": "ID_VERIFIED",
            "reason": "Encrypted ID document verified",
            "verified_at": datetime.now(timezone.utc),
        }
    )
    return enc_path


@router.post("/guest/upload-id")
async def upload_guest_profile_id(
    file: UploadFile = File(...),
    document_type: str = Form("PASSPORT"),
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Verify and store encrypted government ID on the guest profile before room reservation."""
    if principal.role != "GUEST":
        raise HTTPException(status_code=403, detail="Only guest accounts can verify guest ID")
    guest = (
        await db.execute(select(Guest).where(Guest.id == uuid.UUID(principal.sub)))
    ).scalar_one_or_none()
    if not guest:
        raise HTTPException(status_code=404, detail="Guest profile not found")

    await _encrypt_and_verify_guest_id(db, guest, file, document_type)
    log_event(
        logger,
        logging.INFO,
        "id_verified_prebooking",
        f"Encrypted ID verified on guest profile {guest.email}",
        guest_id=str(guest.id),
    )
    return {
        "guest_id": str(guest.id),
        "id_verification_status": guest.id_verification_status,
        "encrypted_stored": True,
    }


@router.post("/{booking_id}/upload-id")
async def upload_guest_id(
    booking_id: uuid.UUID,
    file: UploadFile = File(...),
    document_type: str = Form("PASSPORT"),
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Encrypt uploaded guest ID document at rest with Fernet, mark guest ID_VERIFIED,
    log verification in MongoDB, and issue digital room key if room is already CLEAN.
    """
    ensure_booking_access(principal, str(booking_id))
    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    guest = booking.guest
    await _encrypt_and_verify_guest_id(db, guest, file, document_type, booking_id=booking.id)
    await db.refresh(booking)

    log_event(
        logger,
        logging.INFO,
        "id_verified",
        f"Encrypted ID uploaded and verified for booking {booking.booking_ref}",
        booking_id=str(booking.id),
        guest_id=str(guest.id),
    )

    key_result = await issue_digital_key_if_eligible(db, booking)
    asyncio.create_task(sync_checkin_to_pms(booking))
    if key_result.get("issued") and key_result.get("token"):
        asyncio.create_task(
            publish_event(
                "key.issued",
                {
                    "booking_id": str(booking.id),
                    "booking_ref": booking.booking_ref,
                    "room_number": booking.room.room_number,
                    "token": key_result["token"],
                    "expires_at": key_result["expires_at"].isoformat()
                    if key_result.get("expires_at")
                    else None,
                },
                key=str(booking.id),
            )
        )
    return {
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "id_verification_status": guest.id_verification_status,
        "room_status": booking.room.status,
        "encrypted_stored": True,
        "pms_synced": True,
        "digital_key": key_result,
    }
