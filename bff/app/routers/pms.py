"""PMS adapter status & manual reconciliation endpoints (Staff only)."""

from typing import Any

import httpx
from fastapi import APIRouter, Depends

from app.config import settings
from app.db.mongo import get_mongo_db
from app.services.pms_adapter import reconcile_pms_queue
from app.services.security import Principal, require_staff

router = APIRouter(prefix="/api/pms", tags=["pms"])


@router.get("/status")
async def pms_status(
    _principal: Principal = Depends(require_staff),
) -> dict[str, Any]:
    mongo = get_mongo_db()
    pending = await mongo.pms_offline_queue.count_documents({"status": "PENDING"})
    synced = await mongo.pms_offline_queue.count_documents({"status": "SYNCED"})

    pms_online = False
    pms_detail = "unreachable"
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{settings.PMS_MOCK_URL}/health")
            if resp.status_code == 200:
                data = resp.json()
                pms_online = not data.get("offline", False)
                pms_detail = data.get("status", "ok")
    except Exception as exc:
        pms_detail = str(exc)

    return {
        "pms_online": pms_online,
        "pms_detail": pms_detail,
        "offline_queue_pending": pending,
        "offline_queue_synced": synced,
    }


@router.post("/reconcile")
async def trigger_reconcile(
    _principal: Principal = Depends(require_staff),
) -> dict[str, Any]:
    return await reconcile_pms_queue()
