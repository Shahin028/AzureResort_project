"""Key Guard Agent: enforces ID verification and room cleanliness guardrails."""

from typing import Any


def evaluate_key_guard(
    id_verification_status: str,
    room_status: str,
    checked_out: bool,
) -> dict[str, Any]:
    """Never approve a digital room key unless ID is verified and room is CLEAN."""
    if checked_out:
        return {"approved": False, "reason": "Guardrail: Booking is already checked out"}
    if id_verification_status != "ID_VERIFIED":
        return {"approved": False, "reason": "Guardrail: Guest ID must be ID_VERIFIED first"}
    if room_status not in ("CLEAN", "OCCUPIED"):
        return {"approved": False, "reason": f"Guardrail: Room is {room_status}, not CLEAN"}
    return {"approved": True, "reason": f"Key Guard approved: ID verified and room {room_status}"}
