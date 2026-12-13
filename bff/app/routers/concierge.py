"""BFF proxy routes forwarding Concierge AI chat & Dispatch prioritization to Agents (:8001)."""

from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.services.security import (
    Principal,
    ensure_booking_access,
    require_auth,
    require_staff,
)

router = APIRouter(tags=["agents"])


class ConciergeChatBody(BaseModel):
    booking_id: str = ""
    guest_id: str = ""
    room_number: str = ""
    message: str
    history: list[dict[str, str]] = Field(default_factory=list)


@router.post("/api/concierge/chat")
async def proxy_concierge_chat(
    body: ConciergeChatBody,
    principal: Principal = Depends(require_auth),
) -> dict[str, Any]:
    if body.booking_id:
        ensure_booking_access(principal, body.booking_id)
    payload = body.model_dump()
    if not payload.get("guest_id") and principal.guest_id:
        payload["guest_id"] = principal.guest_id
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{settings.AGENTS_URL}/agents/concierge/chat",
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Agents service unavailable: {exc}") from exc


@router.post("/api/dispatch/rebalance")
async def proxy_dispatch_prioritize(
    _principal: Principal = Depends(require_staff),
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{settings.AGENTS_URL}/agents/dispatch/prioritize")
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Agents service unavailable: {exc}") from exc
