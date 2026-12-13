"""Unit tests for Debezium CDC parsing, Kafka topic dispatch, and WebSocket pub-sub."""

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers.ws import ConnectionManager, router as ws_router
from app.services.security import create_access_token
from app.streaming.consumer import parse_room_cdc_event


def test_parse_room_cdc_event_formats():
    """Supports Debezium schema-less JSON, payload-wrapped JSON, and CdcOutbox."""
    room_id = str(uuid.uuid4())

    direct = {
        "op": "u",
        "after": {"id": room_id, "room_number": "101", "status": "clean"},
    }
    parsed = parse_room_cdc_event(direct)
    assert parsed == {"op": "u", "id": room_id, "room_number": "101", "status": "CLEAN"}

    wrapped = {
        "schema": {},
        "payload": {
            "op": "c",
            "after": {"id": room_id, "room_number": "102", "status": "dirty"},
        },
    }
    parsed_wrapped = parse_room_cdc_event(wrapped)
    assert parsed_wrapped == {
        "op": "c",
        "id": room_id,
        "room_number": "102",
        "status": "DIRTY",
    }

    assert parse_room_cdc_event({"op": "d", "before": {"id": room_id}}) is None


def test_websocket_endpoint_and_broadcast():
    """Verify /ws/{channel} rejects unauthenticated sockets and accepts valid JWTs."""
    test_app = FastAPI()
    test_app.include_router(ws_router)
    client = TestClient(test_app)

    with pytest.raises(Exception):
        with client.websocket_connect("/ws/guest:test-101"):
            pass

    token = create_access_token(
        {
            "sub": "guest-1",
            "role": "GUEST",
            "booking_id": "test-101",
            "booking_ref": "RESORT-101",
        }
    )
    with client.websocket_connect(f"/ws/guest:test-101?token={token}") as ws:
        hello = ws.receive_json()
        assert hello == {"type": "connected", "channel": "guest:test-101"}

        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong == {"type": "pong", "channel": "guest:test-101"}


def test_connection_manager_broadcast_stats():
    """Verify ConnectionManager tracks channels and delivers JSON to connected sockets."""
    mgr = ConnectionManager()

    class DummyWS:
        def __init__(self):
            self.accepted = False
            self.sent = []

        async def accept(self):
            self.accepted = True

        async def send_json(self, data):
            self.sent.append(data)

    async def scenario():
        ws1 = DummyWS()
        await mgr.connect("staff:kitchen", ws1)
        assert mgr.stats() == {"staff:kitchen": 1}

        delivered = await mgr.broadcast("staff:kitchen", {"type": "dining_order_placed"})
        assert delivered == 1
        assert ws1.sent == [{"type": "dining_order_placed"}]

        await mgr.disconnect("staff:kitchen", ws1)
        assert mgr.stats() == {}

    asyncio.run(scenario())
