"""WebSocket connection hub broadcasting live updates to guest & staff channels."""

import asyncio
import logging
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from app.logging_config import log_event
from app.services.security import ensure_booking_access, resolve_principal

router = APIRouter(tags=["realtime"])
logger = logging.getLogger("hotel.bff.ws")


class ConnectionManager:
    """Thread/task-safe WebSocket room/channel pub-sub manager."""

    def __init__(self) -> None:
        self._channels: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, channel: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._channels[channel].add(websocket)
        log_event(
            logger,
            logging.INFO,
            "ws_connected",
            f"WebSocket connected to {channel}",
            channel=channel,
            connections=len(self._channels[channel]),
        )

    async def disconnect(self, channel: str, websocket: WebSocket) -> None:
        async with self._lock:
            conns = self._channels.get(channel)
            if conns:
                conns.discard(websocket)
                if not conns:
                    del self._channels[channel]
        log_event(logger, logging.INFO, "ws_disconnected", f"WebSocket disconnected from {channel}", channel=channel)

    async def broadcast(self, channel: str, message: dict[str, Any]) -> int:
        """Send JSON event to all clients subscribed to `channel`."""
        async with self._lock:
            targets = list(self._channels.get(channel, set()))

        if not targets:
            return 0

        sent = 0
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(message)
                sent += 1
            except Exception:
                stale.append(ws)

        if stale:
            async with self._lock:
                for ws in stale:
                    self._channels.get(channel, set()).discard(ws)
        return sent

    async def broadcast_many(self, channels: list[str], message: dict[str, Any]) -> int:
        total = 0
        for ch in dict.fromkeys(channels):
            total += await self.broadcast(ch, message)
        return total

    def stats(self) -> dict[str, int]:
        return {ch: len(conns) for ch, conns in self._channels.items()}


ws_manager = ConnectionManager()


@router.websocket("/ws/{channel}")
async def websocket_endpoint(
    websocket: WebSocket,
    channel: str,
    token: str | None = Query(default=None),
) -> None:
    """
    Live push endpoint (JWT-authenticated) for channels:
      - guest:{booking_id}
      - staff:housekeeping
      - staff:kitchen
      - staff:concierge
      - amenities:live
      - alerts:live
    """
    try:
        principal = resolve_principal(f"Bearer {token}" if token else None)
        if channel.startswith("guest:"):
            ensure_booking_access(principal, channel.split(":", 1)[1])
        elif (
            channel.startswith("staff:") or channel == "alerts:live"
        ) and not principal.is_staff_or_service:
            raise HTTPException(status_code=403, detail="Staff channel forbidden")
    except HTTPException:
        await websocket.close(code=1008)
        return

    await ws_manager.connect(channel, websocket)
    await websocket.send_json({"type": "connected", "channel": channel})
    try:
        while True:
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_json({"type": "pong", "channel": channel})
    except WebSocketDisconnect:
        await ws_manager.disconnect(channel, websocket)
    except Exception:
        await ws_manager.disconnect(channel, websocket)


@router.get("/api/ws/stats", tags=["ops"])
async def websocket_stats() -> dict[str, Any]:
    return {"channels": ws_manager.stats()}
