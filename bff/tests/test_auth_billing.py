"""Unit tests for password hashing, JWT/RBAC, inline staff routing, and billing schema."""

import asyncio

import pytest
from fastapi import HTTPException

from app.config import settings
from app.graphql.schema import schema
from app.services.security import (
    create_access_token,
    ensure_booking_access,
    generate_verification_code,
    hash_password,
    require_staff,
    resolve_principal,
    verify_password,
)
from app.services.staff_assignment import roles_for_service_category


def test_password_hash_and_verify():
    hashed = hash_password("ResortSecret!99")
    assert hashed.startswith("pbkdf2_sha256$")
    assert "ResortSecret" not in hashed
    assert verify_password("ResortSecret!99", hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_otp_code_format():
    code = generate_verification_code()
    assert len(code) == 6 and code.isdigit()


def test_inline_staff_role_routing():
    assert roles_for_service_category("TOWELS", "Need bath towels")[0] == "HOUSEKEEPING"
    assert roles_for_service_category("AC_REPAIR", "Thermostat broken")[0] == "MAINTENANCE"
    assert roles_for_service_category("LATE_CHECKOUT", "")[0] == "CONCIERGE"
    assert roles_for_service_category("DINING", "Coffee")[0] == "KITCHEN"


def test_graphql_schema_has_billing_and_assignment_fields():
    sdl = str(schema)
    assert "paidCents" in sdl
    assert "balanceDueCents" in sdl
    assert "assignedStaffName" in sdl
    assert "paymentMethod" in sdl


def test_rbac_and_booking_isolation():
    with pytest.raises(HTTPException) as missing:
        resolve_principal(authorization=None, internal_service_key=None)
    assert missing.value.status_code == 401

    service_principal = resolve_principal(
        authorization=None, internal_service_key=settings.INTERNAL_SERVICE_KEY
    )
    assert service_principal.is_staff_or_service is True

    guest_token = create_access_token(
        {
            "sub": "guest-uuid",
            "role": "GUEST",
            "booking_id": "booking-A",
            "booking_ref": "RESORT-101",
        }
    )
    guest = resolve_principal(authorization=f"Bearer {guest_token}")
    ensure_booking_access(guest, "booking-A")
    with pytest.raises(HTTPException) as cross_booking:
        ensure_booking_access(guest, "booking-B")
    assert cross_booking.value.status_code == 403

    with pytest.raises(HTTPException) as guest_as_staff:
        asyncio.run(require_staff(authorization=f"Bearer {guest_token}"))
    assert guest_as_staff.value.status_code == 403

    staff_token = create_access_token({"sub": "staff-uuid", "role": "HOUSEKEEPING"})
    staff = asyncio.run(require_staff(authorization=f"Bearer {staff_token}"))
    assert staff.role == "HOUSEKEEPING"
    ensure_booking_access(staff, "booking-B")


def test_cors_origin_list_parsing():
    origins = settings.cors_origin_list()
    assert isinstance(origins, list)
    assert "http://localhost:8081" in origins
    assert "http://localhost:8082" in origins
