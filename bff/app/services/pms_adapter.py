"""
Anti-Corruption Layer (ACL) for the legacy on-prem SOAP/XML PMS.
Translates BFF domain entities into legacy XML envelopes, buffers in MongoDB
when the legacy PMS is offline, and replays during reconciliation.
"""

import asyncio
import html
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import BillingFolio, Booking
from app.db.mongo import get_mongo_db
from app.db.postgres import AsyncSessionLocal
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.pms_adapter")


def build_checkin_soap(booking: Booking) -> str:
    """Translate domain Booking/Guest/Room into legacy SOAP CheckInSyncRequest XML."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:pms="http://resort.legacy.local/pms">
  <soapenv:Body>
    <pms:CheckInSyncRequest>
      <pms:BookingRef>{html.escape(booking.booking_ref)}</pms:BookingRef>
      <pms:GuestName>{html.escape(booking.guest.full_name)}</pms:GuestName>
      <pms:RoomNumber>{html.escape(booking.room.room_number)}</pms:RoomNumber>
      <pms:IdStatus>{html.escape(booking.guest.id_verification_status)}</pms:IdStatus>
    </pms:CheckInSyncRequest>
  </soapenv:Body>
</soapenv:Envelope>"""


def build_checkout_soap(booking: Booking, folio_rows: list[BillingFolio]) -> str:
    """Translate domain Checkout + Folio items into legacy SOAP CheckoutSyncRequest XML."""
    total_cents = sum(r.amount_cents for r in folio_rows)
    lines_xml = "\n".join(
        f"        <pms:Line category=\"{html.escape(r.category)}\" amountCents=\"{r.amount_cents}\">{html.escape(r.description)}</pms:Line>"
        for r in folio_rows
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:pms="http://resort.legacy.local/pms">
  <soapenv:Body>
    <pms:CheckoutSyncRequest>
      <pms:BookingRef>{html.escape(booking.booking_ref)}</pms:BookingRef>
      <pms:RoomNumber>{html.escape(booking.room.room_number)}</pms:RoomNumber>
      <pms:TotalCents>{total_cents}</pms:TotalCents>
      <pms:FolioLines>
{lines_xml}
      </pms:FolioLines>
    </pms:CheckoutSyncRequest>
  </soapenv:Body>
</soapenv:Envelope>"""


async def _send_soap_to_pms(xml_payload: str) -> tuple[bool, str]:
    if settings.PMS_OFFLINE_SIMULATE:
        return False, "PMS_OFFLINE_SIMULATE is enabled"

    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.post(
                f"{settings.PMS_MOCK_URL}/soap/pms",
                content=xml_payload.encode("utf-8"),
                headers={"Content-Type": "application/xml"},
            )
            if resp.status_code == 200 and "<pms:Status>ACK</pms:Status>" in resp.text:
                return True, "ACK"
            return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, str(exc)


async def _enqueue_offline(
    operation: str,
    booking_id: str,
    folio_ids: list[str],
    xml_payload: str,
    error: str,
) -> None:
    mongo = get_mongo_db()
    now = datetime.now(timezone.utc)
    await mongo.pms_offline_queue.insert_one(
        {
            "operation": operation,
            "booking_id": booking_id,
            "folio_ids": folio_ids,
            "xml_payload": xml_payload,
            "status": "PENDING",
            "attempts": 1,
            "last_error": error,
            "created_at": now,
            "updated_at": now,
        }
    )
    log_event(
        logger,
        logging.WARNING,
        "pms_buffered_offline",
        f"Buffered {operation} for {booking_id} in offline queue ({error})",
        operation=operation,
        booking_id=booking_id,
    )


async def sync_checkin_to_pms(booking: Booking) -> bool:
    xml_payload = build_checkin_soap(booking)
    ok, detail = await _send_soap_to_pms(xml_payload)
    if ok:
        log_event(
            logger,
            logging.INFO,
            "pms_checkin_synced",
            f"Synced check-in {booking.booking_ref} to legacy PMS",
            booking_ref=booking.booking_ref,
        )
        return True

    await _enqueue_offline("CHECKIN", str(booking.id), [], xml_payload, detail)
    return False


async def sync_checkout_to_pms(
    db: AsyncSession,
    booking: Booking,
    folio_rows: list[BillingFolio],
) -> bool:
    xml_payload = build_checkout_soap(booking, folio_rows)
    folio_ids = [str(r.id) for r in folio_rows]
    ok, detail = await _send_soap_to_pms(xml_payload)
    if ok:
        for row in folio_rows:
            row.pms_synced = True
        await db.commit()
        log_event(
            logger,
            logging.INFO,
            "pms_checkout_synced",
            f"Synced checkout & folio {booking.booking_ref} to legacy PMS",
            booking_ref=booking.booking_ref,
        )
        return True

    await _enqueue_offline("CHECKOUT", str(booking.id), folio_ids, xml_payload, detail)
    return False


async def reconcile_pms_queue() -> dict[str, Any]:
    """Replay buffered offline PMS payloads and mark Postgres folio lines synced."""
    mongo = get_mongo_db()
    pending = await mongo.pms_offline_queue.find({"status": "PENDING"}).sort("created_at", 1).to_list(100)

    synced_count = 0
    failed_count = 0
    now = datetime.now(timezone.utc)

    for doc in pending:
        ok, detail = await _send_soap_to_pms(doc["xml_payload"])
        if ok:
            await mongo.pms_offline_queue.update_one(
                {"_id": doc["_id"]},
                {"$set": {"status": "SYNCED", "synced_at": now, "updated_at": now, "last_error": None}},
            )
            folio_ids = [uuid.UUID(fid) for fid in doc.get("folio_ids", []) if fid]
            if folio_ids:
                async with AsyncSessionLocal() as db:
                    await db.execute(
                        update(BillingFolio)
                        .where(BillingFolio.id.in_(folio_ids))
                        .values(pms_synced=True)
                    )
                    await db.commit()
            synced_count += 1
        else:
            await mongo.pms_offline_queue.update_one(
                {"_id": doc["_id"]},
                {"$inc": {"attempts": 1}, "$set": {"last_error": detail, "updated_at": now}},
            )
            failed_count += 1

    if synced_count:
        log_event(
            logger,
            logging.INFO,
            "pms_reconciled",
            f"Reconciled {synced_count} buffered PMS items",
            synced=synced_count,
            remaining_failed=failed_count,
        )
    return {"checked": len(pending), "synced": synced_count, "failed": failed_count}


async def pms_reconciliation_loop(stop_event: asyncio.Event) -> None:
    """Periodic reconciliation job (acts as nightly batch + live recovery in demo)."""
    while not stop_event.is_set():
        try:
            await reconcile_pms_queue()
        except Exception as exc:
            log_event(logger, logging.WARNING, "pms_reconcile_error", f"Reconcile error: {exc}")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            continue
