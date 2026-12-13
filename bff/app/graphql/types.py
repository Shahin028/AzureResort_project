"""Strawberry GraphQL object and input types for all hotel domains."""

import uuid
from datetime import date, datetime, time

import strawberry


@strawberry.type
class RoomType:
    id: uuid.UUID
    room_number: str
    floor: int
    room_type: str
    status: str
    updated_at: datetime
    is_booked: bool = False
    booking_id: uuid.UUID | None = None
    booking_ref: str | None = None
    guest_name: str | None = None
    guest_email: str | None = None
    guest_phone: str | None = None
    booking_dates: str | None = None
    future_booking_dates: str | None = None


@strawberry.type
class GuestType:
    id: uuid.UUID
    full_name: str
    email: str
    phone: str | None
    id_verification_status: str
    loyalty_tier: str


@strawberry.type
class FolioLineType:
    id: uuid.UUID
    description: str
    category: str
    amount_cents: int
    pms_synced: bool
    created_at: datetime


@strawberry.type
class PaymentLineType:
    id: uuid.UUID
    amount_cents: int
    method: str
    status: str
    receipt_ref: str
    created_at: datetime


@strawberry.type
class BookingStayType:
    booking_id: uuid.UUID
    booking_ref: str
    status: str
    checked_in: bool
    checked_out: bool
    eta_at: datetime
    check_out_at: datetime
    guest: GuestType
    room: RoomType
    digital_key_token: str | None
    digital_key_expires_at: datetime | None
    folio_total_cents: int
    paid_cents: int
    balance_due_cents: int
    folio_items: list[FolioLineType]
    payments: list[PaymentLineType]


@strawberry.type
class StaffShiftType:
    id: uuid.UUID
    staff_name: str
    role: str
    is_active: bool
    active_load: int


@strawberry.type
class HousekeepingTaskType:
    id: uuid.UUID
    task_type: str
    priority_score: int
    status: str
    notes: str | None
    room_id: uuid.UUID | None
    room_number: str | None
    room_status: str | None
    booking_ref: str | None
    guest_eta: datetime | None
    assigned_staff_name: str | None


@strawberry.type
class MenuItemType:
    id: uuid.UUID
    name: str
    category: str
    description: str
    price_cents: int
    dietary_tags: list[str]
    in_stock: bool


@strawberry.type
class OrderItemType:
    id: uuid.UUID
    menu_item_id: uuid.UUID
    menu_item_name: str
    quantity: int
    unit_price_cents: int


@strawberry.type
class DiningOrderType:
    id: uuid.UUID
    booking_id: uuid.UUID
    room_number: str
    status: str
    total_cents: int
    assigned_staff_name: str | None
    created_at: datetime
    items: list[OrderItemType]


@strawberry.type
class SlotReservationType:
    id: uuid.UUID
    guest_name: str
    room_number: str | None
    booking_ref: str | None
    guests_count: int


@strawberry.type
class FacilitySlotType:
    id: uuid.UUID
    slot_date: date
    start_time: time
    end_time: time
    booked_count: int
    capacity: int
    available_spots: int
    reservations: list[SlotReservationType] = strawberry.field(default_factory=list)


@strawberry.type
class FacilityType:
    id: uuid.UUID
    slug: str
    name: str
    category: str
    slot_minutes: int
    capacity: int
    price_cents: int
    live_status: str
    occupancy_pct: int
    slots: list[FacilitySlotType]


@strawberry.type
class FacilityBookingType:
    id: uuid.UUID
    slot_id: uuid.UUID
    facility_slug: str
    facility_name: str
    slot_date: date
    start_time: time
    end_time: time
    guests_count: int
    status: str


@strawberry.type
class ServiceRequestType:
    id: str
    booking_id: str
    room_number: str
    category: str
    description: str
    status: str
    assigned_staff_name: str | None
    created_at: datetime


@strawberry.type
class GuestPreferencesType:
    guest_id: str
    dietary_restrictions: list[str]
    allergies: list[str]
    room_temp_c: int | None
    pillow_type: str | None
    notes: str | None


@strawberry.type
class ChatMessageType:
    id: str
    booking_id: str
    sender: str
    message: str
    created_at: datetime


@strawberry.type
class CheckoutResultType:
    booking_id: uuid.UUID
    booking_ref: str
    room_number: str
    room_status: str
    folio_total_cents: int
    turnover_task_id: uuid.UUID
    pms_synced: bool


@strawberry.input
class ServiceRequestInput:
    booking_id: uuid.UUID
    guest_id: uuid.UUID
    room_number: str
    category: str
    description: str


@strawberry.input
class OrderItemInput:
    menu_item_id: uuid.UUID
    quantity: int


@strawberry.input
class PlaceOrderInput:
    booking_id: uuid.UUID
    guest_id: uuid.UUID
    room_number: str
    items: list[OrderItemInput]
