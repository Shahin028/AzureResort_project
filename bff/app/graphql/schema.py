"""Strawberry GraphQL root Query and Mutation definitions with JWT + RBAC enforcement."""

import uuid
from datetime import date

import strawberry
from fastapi import HTTPException, Request
from strawberry.types import Info

from app.db.postgres import AsyncSessionLocal
from app.graphql.resolvers import (
    mutate_book_facility_slot,
    mutate_cancel_or_reschedule_facility,
    mutate_checkout_guest,
    mutate_create_service_request,
    mutate_place_dining_order,
    mutate_room_status,
    mutate_toggle_menu_stock,
    mutate_update_order_status,
    mutate_update_service_request_status,
    resolve_chat_history,
    resolve_facilities,
    resolve_guest_preferences,
    resolve_housekeeping_board,
    resolve_kitchen_queue,
    resolve_menu_items,
    resolve_my_stay,
    resolve_rooms,
    resolve_service_requests,
    resolve_staff_shifts,
)
from app.graphql.types import (
    BookingStayType,
    ChatMessageType,
    CheckoutResultType,
    DiningOrderType,
    FacilityBookingType,
    FacilityType,
    GuestPreferencesType,
    HousekeepingTaskType,
    MenuItemType,
    PlaceOrderInput,
    RoomType,
    ServiceRequestInput,
    ServiceRequestType,
    StaffShiftType,
)
from app.services.security import Principal, ensure_booking_access, resolve_principal


async def get_graphql_context(request: Request) -> dict:
    principal: Principal | None = None
    auth_error: str | None = None
    try:
        principal = resolve_principal(
            request.headers.get("authorization"),
            request.headers.get("x-internal-service-key"),
        )
    except HTTPException as exc:
        auth_error = str(exc.detail)
    return {"request": request, "principal": principal, "auth_error": auth_error}


def _require_principal(info: Info) -> Principal:
    principal = info.context.get("principal")
    if principal is None:
        raise PermissionError(info.context.get("auth_error") or "Authentication required")
    return principal


def _require_staff(info: Info) -> Principal:
    principal = _require_principal(info)
    if not principal.is_staff_or_service:
        raise PermissionError("Staff privileges required")
    return principal


def _ensure_booking(info: Info, booking_id: uuid.UUID) -> Principal:
    principal = _require_principal(info)
    try:
        ensure_booking_access(principal, str(booking_id))
    except HTTPException as exc:
        raise PermissionError(exc.detail) from exc
    return principal


@strawberry.type
class Query:
    @strawberry.field
    async def my_stay(self, info: Info, booking_ref: str) -> BookingStayType | None:
        principal = _require_principal(info)
        if not principal.is_staff_or_service and principal.booking_ref != booking_ref.strip().upper():
            raise PermissionError("Forbidden for this booking")
        async with AsyncSessionLocal() as db:
            return await resolve_my_stay(db, booking_ref)

    @strawberry.field
    async def rooms(self, info: Info) -> list[RoomType]:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await resolve_rooms(db)

    @strawberry.field
    async def housekeeping_board(self, info: Info) -> list[HousekeepingTaskType]:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await resolve_housekeeping_board(db)

    @strawberry.field
    async def kitchen_queue(self, info: Info) -> list[DiningOrderType]:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await resolve_kitchen_queue(db)

    @strawberry.field
    async def menu_items(
        self,
        info: Info,
        category: str | None = None,
        include_out_of_stock: bool = False,
    ) -> list[MenuItemType]:
        _require_principal(info)
        async with AsyncSessionLocal() as db:
            return await resolve_menu_items(db, category, include_out_of_stock)

    @strawberry.field
    async def facilities(self, info: Info, slot_date: date) -> list[FacilityType]:
        _require_principal(info)
        async with AsyncSessionLocal() as db:
            return await resolve_facilities(db, slot_date)

    @strawberry.field
    async def service_requests(
        self,
        info: Info,
        status: str | None = None,
        booking_id: uuid.UUID | None = None,
    ) -> list[ServiceRequestType]:
        principal = _require_principal(info)
        if not principal.is_staff_or_service:
            if not principal.booking_id:
                raise PermissionError("Forbidden")
            booking_id = uuid.UUID(principal.booking_id)
        return await resolve_service_requests(status, booking_id)

    @strawberry.field
    async def guest_preferences(self, info: Info, guest_id: uuid.UUID) -> GuestPreferencesType | None:
        principal = _require_principal(info)
        if not principal.is_staff_or_service and str(principal.guest_id) != str(guest_id):
            raise PermissionError("Forbidden for another guest's preferences")
        return await resolve_guest_preferences(guest_id)

    @strawberry.field
    async def chat_history(self, info: Info, booking_id: uuid.UUID) -> list[ChatMessageType]:
        _ensure_booking(info, booking_id)
        return await resolve_chat_history(booking_id)

    @strawberry.field
    async def staff_shifts(self, info: Info) -> list[StaffShiftType]:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await resolve_staff_shifts(db)


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def update_room_status(self, info: Info, room_id: uuid.UUID, status: str) -> RoomType:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await mutate_room_status(db, room_id, status)

    @strawberry.mutation
    async def create_service_request(
        self,
        info: Info,
        input: ServiceRequestInput,
    ) -> ServiceRequestType:
        _ensure_booking(info, input.booking_id)
        async with AsyncSessionLocal() as db:
            return await mutate_create_service_request(db, input)

    @strawberry.mutation
    async def update_service_request_status(
        self,
        info: Info,
        request_id: str,
        status: str,
        staff_id: uuid.UUID | None = None,
    ) -> ServiceRequestType:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await mutate_update_service_request_status(db, request_id, status, staff_id)

    @strawberry.mutation
    async def place_dining_order(self, info: Info, input: PlaceOrderInput) -> DiningOrderType:
        _ensure_booking(info, input.booking_id)
        async with AsyncSessionLocal() as db:
            return await mutate_place_dining_order(db, input)

    @strawberry.mutation
    async def update_order_status(
        self,
        info: Info,
        order_id: uuid.UUID,
        status: str,
    ) -> DiningOrderType:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await mutate_update_order_status(db, order_id, status)

    @strawberry.mutation
    async def toggle_menu_item_stock(
        self,
        info: Info,
        menu_item_id: uuid.UUID,
        in_stock: bool,
    ) -> MenuItemType:
        _require_staff(info)
        async with AsyncSessionLocal() as db:
            return await mutate_toggle_menu_stock(db, menu_item_id, in_stock)

    @strawberry.mutation
    async def book_facility_slot(
        self,
        info: Info,
        slot_id: uuid.UUID,
        guest_id: uuid.UUID,
        booking_id: uuid.UUID | None = None,
        guests_count: int = 1,
    ) -> FacilityBookingType:
        principal = _require_principal(info)
        if not principal.is_staff_or_service:
            if str(principal.guest_id) != str(guest_id):
                raise PermissionError("Forbidden for another guest")
            if booking_id and str(principal.booking_id) != str(booking_id):
                raise PermissionError("Forbidden for another booking")
        async with AsyncSessionLocal() as db:
            return await mutate_book_facility_slot(
                db, slot_id, guest_id, booking_id, guests_count
            )

    @strawberry.mutation
    async def cancel_or_reschedule_facility_booking(
        self,
        info: Info,
        facility_booking_id: uuid.UUID,
        new_slot_id: uuid.UUID | None = None,
        guests_count: int | None = None,
    ) -> FacilityBookingType:
        _require_principal(info)
        async with AsyncSessionLocal() as db:
            return await mutate_cancel_or_reschedule_facility(
                db, facility_booking_id, new_slot_id, guests_count
            )

    @strawberry.mutation
    async def checkout_guest(
        self,
        info: Info,
        booking_id: uuid.UUID,
        payment_method: str | None = None,
    ) -> CheckoutResultType:
        _ensure_booking(info, booking_id)
        async with AsyncSessionLocal() as db:
            return await mutate_checkout_guest(db, booking_id, payment_method)


schema = strawberry.Schema(query=Query, mutation=Mutation)
