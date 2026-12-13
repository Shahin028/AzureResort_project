"""Password hashing, JWT creation/verification, and RBAC dependencies."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Header, HTTPException

from app.config import settings

STAFF_ROLES = {
    "HOUSEKEEPING",
    "KITCHEN",
    "CONCIERGE",
    "MAINTENANCE",
    "AMENITIES",
    "MANAGER",
}


@dataclass
class Principal:
    sub: str
    role: str
    booking_id: str | None = None
    booking_ref: str | None = None
    guest_id: str | None = None
    staff_shift_id: str | None = None
    is_service: bool = False

    @property
    def is_staff_or_service(self) -> bool:
        return self.is_service or self.role in STAFF_ROLES


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        scheme, salt, expected = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
        ).hex()
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_access_token(claims: dict[str, Any], hours: int = 24) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        **claims,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALGORITHM],
    )


def generate_verification_code() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def resolve_principal(
    authorization: str | None = None,
    internal_service_key: str | None = None,
) -> Principal:
    """Authenticate either an internal microservice or a Bearer JWT user."""
    if isinstance(internal_service_key, str) and internal_service_key and hmac.compare_digest(
        internal_service_key, settings.INTERNAL_SERVICE_KEY
    ):
        return Principal(sub="internal-service", role="SERVICE", is_service=True)

    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer authentication token")

    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="Session expired, please sign in again") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Invalid authentication token") from exc

    role = str(claims.get("role", "")).upper()
    return Principal(
        sub=str(claims.get("sub", "")),
        role=role,
        booking_id=claims.get("booking_id"),
        booking_ref=claims.get("booking_ref"),
        guest_id=claims.get("sub") if role == "GUEST" else None,
        staff_shift_id=claims.get("staff_shift_id"),
    )


async def require_auth(
    authorization: str | None = Header(default=None),
    x_internal_service_key: str | None = Header(default=None),
) -> Principal:
    return resolve_principal(authorization, x_internal_service_key)


async def require_staff(
    authorization: str | None = Header(default=None),
    x_internal_service_key: str | None = Header(default=None),
) -> Principal:
    principal = resolve_principal(authorization, x_internal_service_key)
    if not principal.is_staff_or_service:
        raise HTTPException(status_code=403, detail="Staff privileges required")
    return principal


def ensure_booking_access(principal: Principal, booking_id: str) -> None:
    """Prevent Guests from accessing or modifying another guest's booking."""
    if principal.is_staff_or_service:
        return
    if principal.role != "GUEST" or str(principal.booking_id) != str(booking_id):
        raise HTTPException(status_code=403, detail="Forbidden for this booking")
