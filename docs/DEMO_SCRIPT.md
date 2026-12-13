# Hackathon Demo Script (5-Minute Live Walkthrough)

## Pre-Demo Setup (1 minute before recording)
1. Ensure the full Docker stack is running and seeded:
   ```powershell
   docker compose up -d
   docker compose exec bff python /app/scripts/seed_data.py
   docker compose exec bff python /app/scripts/simulate_load.py --mode reset
   ```
2. Start the **Guest App** (`:8081`) and **Staff Operations App** (`:8082`) in two terminals:
   ```powershell
   # Terminal 1 (Guest App)
   cd apps/shell
   npm run web

   # Terminal 2 (Staff App)
   cd apps/staff-app
   npm run web
   ```
3. Open 3 browser tabs side-by-side:
   - **Tab A (Guest App):** `http://localhost:8081` (`RESORT-101`, **Stay & Key**)
   - **Tab B (Staff Ops App):** `http://localhost:8082` (sign in as **Housekeeping** or **Duty Manager**)
   - **Tab C (Grafana):** `http://localhost:3000/d/hotel-ops-main` (`admin` / `admin_local_dev`)

---

## Scene 1 — Mobile Check-In & Encrypted ID (45s)
- **Show Tab A (`RESORT-101`):** Point out Room `101` is `DIRTY` and Digital Key says *"Room not ready — subscribed live"*.
- Tap **Quick Demo ID** (or upload an image).
- Explain: *"The ID bytes are encrypted at rest with Fernet (`ID_ENCRYPTION_KEY`), verified in MongoDB `id_verification_logs`, and synced to our legacy SOAP PMS."*

## Scene 2 — ETA Dispatch + Debezium CDC Instant Digital Key (60s)
- **Show Tab B (`Staff Ops` -> Housekeeping):** Note Room `101` is ranked #1 (Priority `95`) because guest Aarav arrives earliest.
- Tap **Mark CLEAN ✓ (Push Key)** on Room `101`.
- **Switch to Tab A (`Stay & Key`):** Without refreshing, the Digital Room Key card appears live!
- Explain: *"Postgres WAL -> Debezium CDC (`db.rooms`) -> Redpanda -> BFF invalidated Redis, ran the Key Guard agent, signed a 24h JWT, and pushed it over WebSocket."*
- Tap **Tap to Unlock Door (Verify JWT)** -> shows `Unlocked Room 101 ✓`.

## Scene 3 — In-Room Dining, Out-of-Stock Cache & Kitchen Queue (45s)
- **Tab A (`Dining & Play` -> In-Room Dining):** Add *Masala Dosa & Sambar* and *Fresh Tender Coconut* -> tap **Place Order & Charge Folio**.
- **Tab B (`Staff Ops` -> Kitchen Queue):** Order appears live. Tap **Accept & Prepare** -> **Delivered ✓**.
- Toggle one menu item **Out of Stock** in Staff Ops -> switch to Tab A and show it disappears immediately (Redis cache invalidation).

## Scene 4 — Amenities, Pool Occupancy & AI Concierge Chat (60s)
- **Tab A (`Service` tab):** Type `"book badminton at 6"` in **Concierge AI Assistant** -> Concierge Agent calls `check_availability` + `create_booking` tools and confirms the slot!
- Type `"recommend vegan dinner"` -> Agent filters by time of day and `guest_preferences` (allergy-safe).
- **Tab A (`Dining & Play` -> Resort Amenities & Pool):** Show `"Available now"` / `"Busy"` badges, Today/Tomorrow slots, and reschedule/cancel.

## Scene 5 — Legacy PMS Offline Resilience & Checkout (45s)
- In terminal, toggle PMS outage:
  ```powershell
  Invoke-RestMethod -Method Post -ContentType "application/json" -Body '{"offline":true}' http://localhost:8002/admin/offline
  ```
- **Tab A (`Stay & Key`):** Tap **Checkout & Finalize Folio** -> Room `101` becomes `DIRTY`, turnover task created, and XML payload buffers in MongoDB `pms_offline_queue`.
- Bring PMS back online and reconcile:
  ```powershell
  Invoke-RestMethod -Method Post -ContentType "application/json" -Body '{"offline":false}' http://localhost:8002/admin/offline
  Invoke-RestMethod -Method Post http://localhost:8000/api/pms/reconcile
  ```

## Scene 6 — Live Prometheus Alerts & Grafana Red Panel (45s)
- Run load & alert simulation:
  ```powershell
  docker compose exec bff python /app/scripts/simulate_load.py --mode all
  ```
- **Show Tab C (Grafana):** Pool gauge climbs to 95%, Redis hit rate & API p95 latency populate, Loki streams JSON logs, and **Firing Alerts (Red Panel)** turns bright red!
