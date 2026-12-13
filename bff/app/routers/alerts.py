"""Alertmanager webhook receiver and recent alert inspection endpoint."""

import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request

from app.logging_config import log_event
from app.routers.ws import ws_manager

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
logger = logging.getLogger("hotel.bff.alerts")

_recent_alerts: deque[dict[str, Any]] = deque(maxlen=50)


@router.post("/webhook")
async def alertmanager_webhook(request: Request) -> dict[str, Any]:
    """Receive Alertmanager firing/resolved payloads and push live over WebSockets."""
    payload = await request.json()
    entry = {
        "received_at": datetime.now(timezone.utc).isoformat(),
        "status": payload.get("status", "unknown"),
        "alerts": payload.get("alerts", []),
    }
    _recent_alerts.appendleft(entry)
    staff_alerts = [
        a for a in entry["alerts"] if (a.get("labels") or {}).get("team") != "platform"
    ]
    if staff_alerts:
        await ws_manager.broadcast(
            "alerts:live",
            {"type": "alert_firing", **entry, "alerts": staff_alerts},
        )
    log_event(
        logger,
        logging.WARNING,
        "alertmanager_webhook",
        f"Received Alertmanager webhook ({entry['status']})",
        alert_count=len(entry["alerts"]),
    )
    return {"accepted": True, "alert_count": len(entry["alerts"])}


@router.get("/recent")
async def get_recent_alerts() -> dict[str, Any]:
    return {"items": list(_recent_alerts)}
