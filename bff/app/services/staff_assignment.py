"""Zero-latency inline staff assignment helper using active shift load balancing."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StaffShift


def roles_for_service_category(category: str, description: str = "") -> list[str]:
    text = f"{category} {description}".upper()
    if "AC" in text or "MAINTENANCE" in text or "LEAK" in text or "LIGHT" in text:
        return ["MAINTENANCE", "CONCIERGE", "HOUSEKEEPING"]
    if "TOWEL" in text or "PILLOW" in text or "CLEAN" in text or "HOUSEKEEPING" in text:
        return ["HOUSEKEEPING", "CONCIERGE"]
    if "LATE_CHECKOUT" in text or "CHECKOUT" in text:
        return ["CONCIERGE"]
    if "KITCHEN" in text or "DINING" in text or "FOOD" in text or "BEVERAGE" in text:
        return ["KITCHEN"]
    if "AMENIT" in text or "POOL" in text or "GAME" in text:
        return ["AMENITIES"]
    return ["CONCIERGE", "HOUSEKEEPING"]


async def assign_staff_inline(
    db: AsyncSession,
    roles: list[str],
) -> StaffShift | None:
    """
    Synchronously pick the active staff member with lowest `active_load` across
    `roles` (in priority order) and increment their load inside the caller's DB session.
    """
    for role in roles:
        staff = (
            await db.execute(
                select(StaffShift)
                .where(StaffShift.is_active.is_(True), StaffShift.role == role)
                .order_by(StaffShift.active_load.asc(), StaffShift.staff_name.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if staff:
            staff.active_load += 1
            return staff

    # Fallback without skip_locked if all matching rows were briefly contended
    staff = (
        await db.execute(
            select(StaffShift)
            .where(StaffShift.is_active.is_(True), StaffShift.role.in_(roles))
            .order_by(StaffShift.active_load.asc(), StaffShift.staff_name.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if staff:
        staff.active_load += 1
    return staff
