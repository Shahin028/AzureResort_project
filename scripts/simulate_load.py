"""
Load & Alert Simulation Script for Hotel & Resort App.

Examples (run inside the BFF container):
  docker compose exec bff python /app/scripts/simulate_load.py --mode all
  docker compose exec bff python /app/scripts/simulate_load.py --mode reset
"""

import argparse
import asyncio
import logging
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import httpx

logger = logging.getLogger("hotel.simulate_load")

ROOT_DIR = Path(__file__).resolve().parent.parent
BFF_DIR = ROOT_DIR / "bff"
if BFF_DIR.exists() and str(BFF_DIR) not in sys.path:
    sys.path.insert(0, str(BFF_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.models import Facility, FacilitySlot
from app.db.mongo import close_mongo_client, get_mongo_db
from app.db.postgres import AsyncSessionLocal
from app.services.sla_monitor import refresh_sla_metrics_once
from sqlalchemy import select


async def wait_for_bff(bff_url: str, retries: int = 10) -> None:
    async with httpx.AsyncClient(timeout=2.0) as client:
        for _ in range(retries):
            try:
                resp = await client.get(f"{bff_url}/health")
                if resp.status_code == 200:
                    return
            except Exception as exc:
                logger.debug("Waiting for BFF health endpoint: %s", exc)
            await asyncio.sleep(1.0)


async def _login_guest_token(client: httpx.AsyncClient, bff_url: str) -> str:
    resp = await client.post(
        f"{bff_url}/api/auth/login",
        json={"email": "aarav.mehta@example.com", "password": "Guest@1234"},
    )
    resp.raise_for_status()
    return str(resp.json()["access_token"])


async def run_graphql_load(bff_url: str, total_requests: int) -> None:
    """Send concurrent GraphQL reads to generate Redis cache hits and latency metrics."""
    await wait_for_bff(bff_url)
    today = date.today().isoformat()
    queries = [
        {"query": 'query { myStay(bookingRef: "RESORT-101") { bookingRef folioTotalCents room { status } } }'},
        {"query": "query { menuItems { id name priceCents inStock } }"},
        {"query": f'query {{ facilities(slotDate: "{today}") {{ slug liveStatus occupancyPct }} }}'},
    ]

    sem = asyncio.Semaphore(12)
    ok_count = 0

    async with httpx.AsyncClient(timeout=10.0) as client:
        token = await _login_guest_token(client, bff_url)
        headers = {"Authorization": f"Bearer {token}"}

        async def one_call(idx: int) -> bool:
            async with sem:
                resp = await client.post(
                    f"{bff_url}/graphql",
                    headers=headers,
                    json=queries[idx % len(queries)],
                )
                return resp.status_code == 200

        results = await asyncio.gather(*(one_call(i) for i in range(total_requests)))
        ok_count = sum(1 for r in results if r)

    print(f"[load] Completed {ok_count}/{total_requests} GraphQL requests against {bff_url}")


async def trigger_pool_alert() -> None:
    """Push swimming pool occupancy to 95% (> 90% threshold) to fire PoolOccupancyHigh."""
    today = date.today()
    async with AsyncSessionLocal() as db:
        pool = (await db.execute(select(Facility).where(Facility.slug == "pool"))).scalar_one_or_none()
        if not pool:
            print("[pool-alert] Pool facility not found; run seed_data.py first.")
            return

        slot = (
            await db.execute(
                select(FacilitySlot).where(
                    FacilitySlot.facility_id == pool.id,
                    FacilitySlot.slot_date == today,
                    FacilitySlot.start_time == time(16, 0),
                )
            )
        ).scalar_one_or_none()
        if not slot:
            slot = (
                await db.execute(
                    select(FacilitySlot)
                    .where(FacilitySlot.facility_id == pool.id, FacilitySlot.slot_date == today)
                    .limit(1)
                )
            ).scalar_one_or_none()

        if slot:
            slot.booked_count = max(slot.booked_count, int(slot.capacity * 0.95))
            await db.commit()
            print(
                f"[pool-alert] Set pool slot {slot.start_time} to {slot.booked_count}/{slot.capacity} "
                f"({int((slot.booked_count / slot.capacity) * 100)}%)"
            )

    await refresh_sla_metrics_once()


async def trigger_sla_alert() -> None:
    """Insert a 2-minute-old unassigned OPEN service request to fire ServiceRequestUnassignedTooLong."""
    mongo = get_mongo_db()
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=2)
    await mongo.service_requests.insert_one(
        {
            "booking_id": "sim-sla-alert",
            "guest_id": "sim-guest",
            "room_number": "301",
            "category": "AC_REPAIR",
            "description": "[SIMULATED] Unassigned AC repair exceeding 1m demo SLA",
            "status": "OPEN",
            "assigned_staff_id": None,
            "assigned_staff_name": None,
            "simulated": True,
            "created_at": old_ts,
            "updated_at": old_ts,
        }
    )
    await refresh_sla_metrics_once()
    print("[sla-alert] Inserted backdated OPEN service request (2m old > 1m demo threshold).")


async def reset_simulations() -> None:
    """Restore pool slot baseline and clear simulated SLA requests."""
    today = date.today()
    async with AsyncSessionLocal() as db:
        pool = (await db.execute(select(Facility).where(Facility.slug == "pool"))).scalar_one_or_none()
        if pool:
            slots = (
                await db.execute(
                    select(FacilitySlot).where(
                        FacilitySlot.facility_id == pool.id,
                        FacilitySlot.slot_date == today,
                    )
                )
            ).scalars().all()
            for s in slots:
                if s.start_time == time(16, 0):
                    s.booked_count = 14
                elif s.booked_count >= int(s.capacity * 0.9):
                    s.booked_count = 0
            await db.commit()

    mongo = get_mongo_db()
    res = await mongo.service_requests.delete_many({"simulated": True})
    await refresh_sla_metrics_once()
    print(f"[reset] Restored pool baseline and deleted {res.deleted_count} simulated SLA alert docs.")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Hotel & Resort load and alert simulator")
    parser.add_argument(
        "--bff-url",
        default="http://localhost:8000",
        help="BFF base URL (default: http://localhost:8000)",
    )
    parser.add_argument(
        "--mode",
        choices=["load", "pool-alert", "sla-alert", "all", "reset"],
        default="all",
    )
    parser.add_argument("--requests", type=int, default=60, help="Number of GraphQL requests for load mode")
    args = parser.parse_args()

    try:
        if args.mode in ("load", "all"):
            await run_graphql_load(args.bff_url, args.requests)
        if args.mode in ("pool-alert", "all"):
            await trigger_pool_alert()
        if args.mode in ("sla-alert", "all"):
            await trigger_sla_alert()
        if args.mode == "reset":
            await reset_simulations()
    finally:
        await close_mongo_client()


if __name__ == "__main__":
    asyncio.run(main())
