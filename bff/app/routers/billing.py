"""Billing summary, payment settlement, and itemized invoice endpoints (RBAC protected)."""

import asyncio
import secrets
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BillingFolio, Booking, Payment
from app.db.postgres import AsyncSessionLocal, get_db
from app.routers.ws import ws_manager
from app.services.security import Principal, ensure_booking_access, require_auth

router = APIRouter(prefix="/api/billing", tags=["billing"])


class PayFolioRequest(BaseModel):
    amount_cents: int = Field(gt=0)
    method: str = "CARD"  # CARD | UPI | APPLE_PAY | CASH


@router.get("/{booking_id}/summary")
async def get_billing_summary(
    booking_id: uuid.UUID,
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ensure_booking_access(principal, str(booking_id))
    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    async def _fetch_folios():
        async with AsyncSessionLocal() as s1:
            return (
                await s1.execute(
                    select(BillingFolio)
                    .where(BillingFolio.booking_id == booking_id)
                    .order_by(BillingFolio.created_at.asc())
                )
            ).scalars().all()

    async def _fetch_payments():
        async with AsyncSessionLocal() as s2:
            return (
                await s2.execute(
                    select(Payment)
                    .where(Payment.booking_id == booking_id, Payment.status == "PAID")
                    .order_by(Payment.created_at.asc())
                )
            ).scalars().all()

    folio_rows, payments = await asyncio.gather(_fetch_folios(), _fetch_payments())

    total_cents = sum(r.amount_cents for r in folio_rows)
    paid_cents = sum(p.amount_cents for p in payments)
    return {
        "booking_id": str(booking.id),
        "booking_ref": booking.booking_ref,
        "total_cents": total_cents,
        "paid_cents": paid_cents,
        "balance_due_cents": max(0, total_cents - paid_cents),
        "payments": [
            {
                "id": str(p.id),
                "amount_cents": p.amount_cents,
                "method": p.method,
                "status": p.status,
                "receipt_ref": p.receipt_ref,
                "created_at": p.created_at.isoformat(),
            }
            for p in payments
        ],
    }


@router.post("/{booking_id}/pay")
async def pay_folio(
    booking_id: uuid.UUID,
    body: PayFolioRequest,
    principal: Principal = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ensure_booking_access(principal, str(booking_id))
    booking = (
        await db.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    receipt_ref = f"PAY-{secrets.token_hex(4).upper()}"
    payment = Payment(
        booking_id=booking.id,
        amount_cents=body.amount_cents,
        method=body.method.strip().upper(),
        status="PAID",
        receipt_ref=receipt_ref,
    )
    db.add(payment)
    await db.commit()

    summary = await get_billing_summary(booking_id, principal, db)
    await ws_manager.broadcast(
        f"guest:{booking.id}",
        {
            "type": "billing_paid",
            "receipt_ref": receipt_ref,
            "amount_cents": body.amount_cents,
            "balance_due_cents": summary["balance_due_cents"],
        },
    )
    return {"receipt_ref": receipt_ref, **summary}
