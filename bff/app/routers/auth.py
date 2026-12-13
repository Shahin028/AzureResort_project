"""Production Signup, Password Login, and Email OTP Verification endpoints."""

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import (
    AuthAccount,
    BillingFolio,
    Booking,
    Guest,
    Room,
    StaffShift,
    Task,
)
from app.db.postgres import get_db
from app.routers.ws import ws_manager
from app.services.email_service import send_verification_email
from app.services.security import (
    create_access_token,
    generate_verification_code,
    hash_password,
    verify_password,
)
from app.services.staff_assignment import assign_staff_inline

router = APIRouter(prefix="/api/auth", tags=["auth"])


class GuestSignupRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=4, max_length=160)
    phone: str = Field(default="", max_length=32)
    password: str = Field(min_length=6, max_length=128)
    room_type: str = "DELUXE"
    create_booking: bool = False


class StaffSignupRequest(BaseModel):
    staff_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=4, max_length=160)
    password: str = Field(min_length=6, max_length=128)
    role: str = "HOUSEKEEPING"


class LoginPasswordRequest(BaseModel):
    email: str
    password: str


class VerifyEmailRequest(BaseModel):
    email: str
    code: str


class ResendOtpRequest(BaseModel):
    email: str


class LegacyTokenRequest(BaseModel):
    booking_ref: str | None = None
    email: str | None = None
    role: str = "GUEST"


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    display_name: str
    email: str | None = None
    is_email_verified: bool = True
    verification_code: str | None = None
    booking_id: str | None = None
    booking_ref: str | None = None
    guest_id: str | None = None
    id_verification_status: str = "PENDING"
    staff_shift_id: str | None = None


def _exposed_otp(code: str | None, email_sent: bool) -> str | None:
    if not email_sent and settings.EXPOSE_DEV_OTP:
        return code
    return None


@router.post("/register-guest", response_model=AuthResponse)
async def register_guest(
    body: GuestSignupRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Create a Guest account, assign room/booking/folio/housekeeping task, and send OTP."""
    email = body.email.strip().lower()
    existing = (
        await db.execute(select(AuthAccount).where(AuthAccount.email == email))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    now = datetime.now(timezone.utc)
    guest = Guest(
        full_name=body.full_name.strip(),
        email=email,
        phone=body.phone.strip() or None,
        id_verification_status="PENDING",
        loyalty_tier="GOLD",
    )
    db.add(guest)
    await db.flush()

    booking: Booking | None = None
    room: Room | None = None
    assigned_staff = None
    turnover_task = None

    if body.create_booking:
        active_room_ids = (
            await db.execute(select(Booking.room_id).where(Booking.checked_out.is_(False)))
        ).scalars().all()
        room = (
            await db.execute(
                select(Room)
                .where(
                    Room.id.notin_(active_room_ids) if active_room_ids else True,
                    Room.room_type == body.room_type.upper(),
                )
                .order_by(Room.room_number.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not room:
            room = (
                await db.execute(
                    select(Room)
                    .where(Room.id.notin_(active_room_ids) if active_room_ids else True)
                    .order_by(Room.room_number.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if not room:
            room_num = str(500 + secrets.randbelow(400))
            room = Room(
                room_number=room_num,
                floor=5,
                room_type=body.room_type.upper(),
                status="DIRTY",
                updated_at=now,
            )
            db.add(room)
            await db.flush()

        booking_ref = f"RESORT-{secrets.randbelow(900) + 100}-{secrets.token_hex(1).upper()}"
        booking = Booking(
            booking_ref=booking_ref,
            guest_id=guest.id,
            room_id=room.id,
            eta_at=now + timedelta(minutes=30),
            check_out_at=now + timedelta(days=2),
            checked_in=False,
            checked_out=False,
            status="CONFIRMED",
        )
        db.add(booking)
        await db.flush()

        db.add(
            BillingFolio(
                booking_id=booking.id,
                description=f"Resort room reservation ({room.room_type} #{room.room_number})",
                category="ROOM",
                amount_cents=450000,
            )
        )

        if room.status != "CLEAN":
            assigned_staff = await assign_staff_inline(db, ["HOUSEKEEPING"])
            turnover_task = Task(
                room_id=room.id,
                booking_id=booking.id,
                assigned_staff_id=assigned_staff.id if assigned_staff else None,
                task_type="HOUSEKEEPING",
                priority_score=90,
                status="PENDING",
                notes=f"New guest arrival {booking_ref} ({guest.full_name})",
                created_at=now,
                updated_at=now,
            )
            db.add(turnover_task)

    code = generate_verification_code()
    account = AuthAccount(
        email=email,
        password_hash=hash_password(body.password),
        role="GUEST",
        display_name=guest.full_name,
        is_email_verified=False,
        verification_code=code,
        guest_id=guest.id,
    )
    db.add(account)
    await db.commit()

    email_sent = await send_verification_email(email, guest.full_name, code)

    if turnover_task and room:
        await ws_manager.broadcast(
            "staff:housekeeping",
            {
                "type": "housekeeping_priority",
                "task_id": str(turnover_task.id),
                "room_id": str(room.id),
                "room_number": room.room_number,
                "priority_score": turnover_task.priority_score,
                "assigned_staff": assigned_staff.staff_name if assigned_staff else None,
            },
        )

    token = create_access_token(
        {
            "sub": str(guest.id),
            "role": "GUEST",
            "booking_id": str(booking.id) if booking else None,
            "booking_ref": booking.booking_ref if booking else None,
        }
    )
    return AuthResponse(
        access_token=token,
        role="GUEST",
        display_name=guest.full_name,
        email=email,
        is_email_verified=False,
        verification_code=_exposed_otp(code, email_sent),
        booking_id=str(booking.id) if booking else None,
        booking_ref=booking.booking_ref if booking else None,
        guest_id=str(guest.id),
        id_verification_status=guest.id_verification_status,
    )


@router.post("/register-staff", response_model=AuthResponse)
async def register_staff(
    body: StaffSignupRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Create a Staff account, activate shift immediately, and send OTP."""
    email = body.email.strip().lower()
    existing = (
        await db.execute(select(AuthAccount).where(AuthAccount.email == email))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Staff email already registered")

    role = body.role.strip().upper()
    if role not in ("HOUSEKEEPING", "KITCHEN", "CONCIERGE", "AMENITIES", "MAINTENANCE", "MANAGER"):
        raise HTTPException(status_code=400, detail="Unsupported staff role")

    now = datetime.now(timezone.utc)
    shift = StaffShift(
        staff_name=body.staff_name.strip(),
        role=role,
        shift_start=now,
        shift_end=now + timedelta(hours=8),
        is_active=True,
        active_load=0,
    )
    db.add(shift)
    await db.flush()

    code = generate_verification_code()
    account = AuthAccount(
        email=email,
        password_hash=hash_password(body.password),
        role=role,
        display_name=shift.staff_name,
        is_email_verified=False,
        verification_code=code,
        staff_shift_id=shift.id,
    )
    db.add(account)
    await db.commit()

    email_sent = await send_verification_email(email, shift.staff_name, code)

    token = create_access_token(
        {"sub": str(shift.id), "role": role, "staff_shift_id": str(shift.id)}
    )
    return AuthResponse(
        access_token=token,
        role=role,
        display_name=shift.staff_name,
        email=email,
        is_email_verified=False,
        verification_code=_exposed_otp(code, email_sent),
        staff_shift_id=str(shift.id),
    )


@router.post("/resend-code")
async def resend_verification_code(
    body: ResendOtpRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Regenerate and dispatch a fresh 6-digit email verification OTP."""
    email = body.email.strip().lower()
    account = (
        await db.execute(select(AuthAccount).where(AuthAccount.email == email))
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    if account.is_email_verified:
        return {"sent": True, "already_verified": True}

    code = generate_verification_code()
    account.verification_code = code
    await db.commit()
    email_sent = await send_verification_email(email, account.display_name, code)
    return {
        "sent": True,
        "email_sent": email_sent,
        "verification_code": _exposed_otp(code, email_sent),
    }


@router.post("/verify-account")
async def verify_account(
    body: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    email = body.email.strip().lower()
    account = (
        await db.execute(select(AuthAccount).where(AuthAccount.email == email))
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    if account.is_email_verified:
        return {"verified": True, "email": email}
    if account.verification_code != body.code.strip():
        raise HTTPException(status_code=400, detail="Invalid verification code")

    account.is_email_verified = True
    account.verification_code = None
    await db.commit()
    return {"verified": True, "email": email}


@router.post("/login", response_model=AuthResponse)
async def login_with_password(
    body: LoginPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Authenticate Guest or Staff using email + PBKDF2-SHA256 hashed password."""
    email = body.email.strip().lower()
    row = (
        await db.execute(
            select(AuthAccount, Guest)
            .outerjoin(Guest, AuthAccount.guest_id == Guest.id)
            .where(AuthAccount.email == email)
        )
    ).first()
    account = row[0] if row else None
    guest_row = row[1] if row else None
    if not account or not verify_password(body.password, account.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    booking_id: str | None = None
    booking_ref: str | None = None
    id_verification_status: str = guest_row.id_verification_status if guest_row else "PENDING"
    if account.role == "GUEST" and account.guest_id:
        booking = (
            await db.execute(
                select(Booking)
                .where(Booking.guest_id == account.guest_id)
                .order_by(Booking.checked_out.asc(), Booking.eta_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if booking:
            booking_id = str(booking.id)
            booking_ref = booking.booking_ref

    token = create_access_token(
        {
            "sub": str(account.guest_id or account.staff_shift_id or account.id),
            "role": account.role,
            "booking_id": booking_id,
            "booking_ref": booking_ref,
            "staff_shift_id": str(account.staff_shift_id) if account.staff_shift_id else None,
        }
    )
    return AuthResponse(
        access_token=token,
        role=account.role,
        display_name=account.display_name,
        email=account.email,
        is_email_verified=account.is_email_verified,
        verification_code=(
            account.verification_code
            if (not account.is_email_verified and settings.EXPOSE_DEV_OTP and not settings.SMTP_HOST)
            else None
        ),
        booking_id=booking_id,
        booking_ref=booking_ref,
        guest_id=str(account.guest_id) if account.guest_id else None,
        id_verification_status=id_verification_status,
        staff_shift_id=str(account.staff_shift_id) if account.staff_shift_id else None,
    )


@router.post("/token", response_model=AuthResponse)
async def login_dev_only(
    body: LegacyTokenRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Disabled in production (`ENABLE_DEV_TOKEN_ENDPOINT=false`). Use `/api/auth/login`."""
    if not settings.ENABLE_DEV_TOKEN_ENDPOINT:
        raise HTTPException(
            status_code=403,
            detail="Passwordless token endpoint is disabled; use POST /api/auth/login",
        )

    role = body.role.upper()
    if role == "GUEST":
        stmt = select(Booking)
        if body.booking_ref:
            stmt = stmt.where(Booking.booking_ref == body.booking_ref.strip().upper())
        elif body.email:
            stmt = stmt.join(Guest).where(Guest.email == body.email.strip().lower())
        else:
            raise HTTPException(status_code=400, detail="Provide booking_ref or email for GUEST login")

        booking = (await db.execute(stmt)).scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found")

        token = create_access_token(
            {
                "sub": str(booking.guest_id),
                "role": "GUEST",
                "booking_id": str(booking.id),
                "booking_ref": booking.booking_ref,
            }
        )
        return AuthResponse(
            access_token=token,
            role="GUEST",
            display_name=booking.guest.full_name,
            email=booking.guest.email,
            booking_id=str(booking.id),
            booking_ref=booking.booking_ref,
            guest_id=str(booking.guest_id),
        )

    staff_sub = f"staff-{role.lower()}-{uuid.uuid4().hex[:6]}"
    token = create_access_token({"sub": staff_sub, "role": role})
    return AuthResponse(
        access_token=token,
        role=role,
        display_name=f"{role.title()} Staff",
    )
