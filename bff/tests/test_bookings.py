"""Unit tests for date-range room availability and occupied/booked room exclusion."""

import uuid
from datetime import date, datetime, time, timezone
from types import SimpleNamespace

from app.routers.bookings import (
    calculate_stay_pricing,
    check_room_availability,
    compute_stay_modification,
)


def _dt(d: date, hour: int = 12) -> datetime:
    return datetime.combine(d, time(hour, 0), tzinfo=timezone.utc)


def test_room_available_when_no_overlap_and_not_occupied():
    room = SimpleNamespace(id=uuid.uuid4(), room_number="202", status="CLEAN")
    other_room_id = uuid.uuid4()
    bookings = [
        SimpleNamespace(
            room_id=other_room_id,
            checked_out=False,
            status="CONFIRMED",
            eta_at=_dt(date(2026, 12, 13)),
            check_out_at=_dt(date(2026, 12, 15)),
        ),
        SimpleNamespace(
            room_id=room.id,
            checked_out=True,
            status="CHECKED_OUT",
            eta_at=_dt(date(2026, 12, 13)),
            check_out_at=_dt(date(2026, 12, 15)),
        ),
    ]
    ok, reason = check_room_availability(
        room,
        bookings,
        date(2026, 12, 13),
        date(2026, 12, 15),
        today_utc=date(2026, 12, 13),
    )
    assert ok is True
    assert reason is None


def test_booked_room_blocked_for_overlapping_dates_only():
    room = SimpleNamespace(id=uuid.uuid4(), room_number="203", status="CLEAN")
    bookings = [
        SimpleNamespace(
            room_id=room.id,
            checked_out=False,
            status="CONFIRMED",
            eta_at=_dt(date(2026, 12, 14)),
            check_out_at=_dt(date(2026, 12, 16)),
        )
    ]
    # Overlapping window must be rejected
    ok_overlap, reason = check_room_availability(
        room,
        bookings,
        date(2026, 12, 15),
        date(2026, 12, 17),
        today_utc=date(2026, 12, 13),
    )
    assert ok_overlap is False
    assert reason is not None and "Booked" in reason

    # Non-overlapping later dates should remain bookable
    ok_future, _ = check_room_availability(
        room,
        bookings,
        date(2026, 12, 16),
        date(2026, 12, 18),
        today_utc=date(2026, 12, 13),
    )
    assert ok_future is True


def test_occupied_room_blocked_for_current_dates():
    room = SimpleNamespace(id=uuid.uuid4(), room_number="201", room_type="DELUXE", status="OCCUPIED")
    ok, reason = check_room_availability(
        room,
        [],
        date(2026, 12, 13),
        date(2026, 12, 15),
        today_utc=date(2026, 12, 13),
    )
    assert ok is False
    assert reason == "Currently occupied"


def test_early_checkout_frees_future_dates_immediately():
    room = SimpleNamespace(id=uuid.uuid4(), room_number="104", room_type="STANDARD", status="DIRTY")
    early_checked_out_booking = SimpleNamespace(
        room_id=room.id,
        checked_out=True,
        status="CHECKED_OUT",
        eta_at=_dt(date(2026, 12, 12)),
        check_out_at=_dt(date(2026, 12, 16)),
    )
    ok, reason = check_room_availability(
        room,
        [early_checked_out_booking],
        date(2026, 12, 13),
        date(2026, 12, 15),
        today_utc=date(2026, 12, 13),
    )
    assert ok is True
    assert reason is None


def test_guest_capacity_limits_by_room_type():
    standard = SimpleNamespace(id=uuid.uuid4(), room_number="105", room_type="STANDARD", status="CLEAN")
    suite = SimpleNamespace(id=uuid.uuid4(), room_number="302", room_type="SUITE", status="CLEAN")
    villa = SimpleNamespace(id=uuid.uuid4(), room_number="404", room_type="VILLA", status="CLEAN")

    ok_std, reason_std = check_room_availability(
        standard, [], date(2026, 12, 13), date(2026, 12, 15), today_utc=date(2026, 12, 13), guests_count=3
    )
    assert ok_std is False
    assert "Max 2" in (reason_std or "")

    assert check_room_availability(
        suite, [], date(2026, 12, 13), date(2026, 12, 15), today_utc=date(2026, 12, 13), guests_count=4
    )[0] is True
    assert check_room_availability(
        suite, [], date(2026, 12, 13), date(2026, 12, 15), today_utc=date(2026, 12, 13), guests_count=5
    )[0] is False
    assert check_room_availability(
        villa, [], date(2026, 12, 13), date(2026, 12, 15), today_utc=date(2026, 12, 13), guests_count=6
    )[0] is True


def test_room_rate_varies_by_member_count():
    # 1 guest pays base rate; each additional guest adds the tier supplement per night (INR paise)
    _, _, eff_std_1, tot_std_1 = calculate_stay_pricing("STANDARD", 2, 1)
    _, _, eff_std_2, tot_std_2 = calculate_stay_pricing("STANDARD", 2, 2)
    assert eff_std_1 == 450000 and tot_std_1 == 900000
    assert eff_std_2 == 530000 and tot_std_2 == 1060000

    _, _, eff_villa_1, _ = calculate_stay_pricing("VILLA", 1, 1)
    _, _, eff_villa_4, tot_villa_4 = calculate_stay_pricing("VILLA", 2, 4)
    assert eff_villa_1 == 1400000
    assert eff_villa_4 == 1400000 + 3 * 200000
    assert tot_villa_4 == eff_villa_4 * 2


def test_compute_stay_modification_add_day_change_date_and_late_checkout():
    # +1 next day at ₹14,000/night
    target, dn, room_delta, fee, hr = compute_stay_modification(
        date(2026, 12, 13), date(2026, 12, 15), 1400000, add_days=1
    )
    assert target == date(2026, 12, 16)
    assert dn == 1 and room_delta == 1400000 and fee == 0 and hr == 11

    # Change check-out to earlier date -> negative credit adjustment
    target2, dn2, room_delta2, fee2, _ = compute_stay_modification(
        date(2026, 12, 13), date(2026, 12, 16), 450000, new_check_out_date=date(2026, 12, 14)
    )
    assert target2 == date(2026, 12, 14)
    assert dn2 == -2 and room_delta2 == -900000 and fee2 == 0

    # Same-day late checkout until 5:00 PM (+₹2,000)
    target3, dn3, room_delta3, fee3, hr3 = compute_stay_modification(
        date(2026, 12, 13), date(2026, 12, 15), 450000, late_checkout_until="17:00"
    )
    assert target3 == date(2026, 12, 15)
    assert dn3 == 0 and room_delta3 == 0 and fee3 == 200000 and hr3 == 17
