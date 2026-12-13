"""Unit tests for BFF security, digital room key JWTs, and GraphQL schema."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet

from app.config import settings
from app.graphql.schema import schema
from app.services.key_service import verify_digital_key


def test_fernet_id_encryption_roundtrip():
    """Verify ID_ENCRYPTION_KEY encrypts guest ID bytes so plaintext is never stored."""
    fernet = Fernet(settings.ID_ENCRYPTION_KEY.encode("utf-8"))
    sample_id_bytes = b"PASSPORT-IMAGE-BYTES-12345"
    encrypted = fernet.encrypt(sample_id_bytes)
    assert encrypted != sample_id_bytes
    assert b"PASSPORT" not in encrypted
    assert fernet.decrypt(encrypted) == sample_id_bytes


def test_digital_key_jwt_valid_and_expired():
    """Verify digital room key JWT validation passes valid keys and rejects expired/bad ones."""
    now = datetime.now(timezone.utc)
    valid_token = jwt.encode(
        {
            "jti": uuid.uuid4().hex,
            "sub": str(uuid.uuid4()),
            "room_number": "101",
            "exp": int((now + timedelta(hours=1)).timestamp()),
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    res_ok = verify_digital_key(valid_token)
    assert res_ok["valid"] is True
    assert res_ok["claims"]["room_number"] == "101"

    expired_token = jwt.encode(
        {
            "jti": uuid.uuid4().hex,
            "sub": str(uuid.uuid4()),
            "room_number": "101",
            "exp": int((now - timedelta(minutes=5)).timestamp()),
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    res_exp = verify_digital_key(expired_token)
    assert res_exp["valid"] is False
    assert "expired" in res_exp["error"].lower()


def test_graphql_schema_has_core_operations():
    """Ensure Strawberry GraphQL schema compiles and exposes expected fields."""
    sdl = str(schema)
    for query_field in ("myStay", "housekeepingBoard", "kitchenQueue", "menuItems", "facilities"):
        assert query_field in sdl
    for mutation_field in (
        "updateRoomStatus",
        "placeDiningOrder",
        "bookFacilitySlot",
        "cancelOrRescheduleFacilityBooking",
        "toggleMenuItemStock",
        "checkoutGuest",
    ):
        assert mutation_field in sdl
    assert "guestsCount" in sdl
    assert "SlotReservationType" in sdl
