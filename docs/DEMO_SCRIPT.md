# Hackathon Demo Script — Azure & Oak Home Stays (5-Minute Walkthrough)

## Pre-Demo Setup (1 minute before recording)
1. Ensure all 14 Docker containers are healthy and seeded:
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
   - **Tab A (Guest App):** `http://localhost:8081` (**Azure & Oak Home Stays** Welcome splash -> Sign In / Sign Up)
   - **Tab B (Staff Ops App):** `http://localhost:8082` (sign in as **Housekeeping** or **Duty Manager**)
   - **Tab C (Grafana):** `http://localhost:3000/d/hotel-ops-main` (`admin` / `admin_local_dev`)

---

## Scene 1 — Welcome, Room Booking & Encrypted ID (`101–405`) (45s)
- **Show Tab A:** Tap the Welcome splash screen to enter Sign In (`aarav.mehta@example.com` / `Guest@1234`) or register a new guest with email OTP verification.
- In **Explore**, pick check-in/check-out dates, adjust guest party size (note INR `₹` rate adjusts by guest count and room tier max limits across `101–105` Standard, `201–205` Deluxe, `301–305` Suite, `401–405` Villa), select an available room, and verify ID (`ID_VERIFIED`).
- Explain: *"The uploaded ID is encrypted at rest with Fernet (`ID_ENCRYPTION_KEY`) in `bff/encrypted_ids/`, logged in MongoDB `id_verification_logs`, and synced to our legacy SOAP PMS."*

## Scene 2 — ETA Dispatch + Debezium CDC Instant Digital Key (60s)
- **Show Tab B (`Staff Ops` -> Rooms/Housekeeping):** Rooms are ranked by guest ETA priority, showing `DIRTY`, `CLEANING` (pre-arrival light clean/check), `CLEAN`, and occupied guest names.
- Tap **Mark CLEAN** on the arriving guest's room.
- **Switch to Tab A (`Stay & Key`):** Without refreshing, the signed Digital Room Key card appears live!
- Explain: *"Postgres WAL -> Debezium CDC (`db.rooms`) -> Redpanda -> BFF invalidated Redis, ran the Key Guard agent, signed a 24h JWT, and pushed it over WebSocket."*
- Tap **Tap to Unlock Door (Verify JWT)** -> shows unlocked confirmation.

## Scene 3 — In-Room Dining, Games/Pool Slots & Staff Queues (45s)
- **Tab A (`Dining & Play` -> In-Room Dining):** Add items -> tap **Place Order & Charge Folio**.
- **Tab B (`Staff Ops` -> Kitchen):** Order appears live. Tap **Accept & Prepare** -> **Delivered** (completed items archive cleanly out of active staff queues).
- Toggle a dish **Out of Stock** in Staff Ops -> switch to Tab A and verify Redis invalidation removes it live.
- **Tab A (`Dining & Play` -> Games & Pool):** Pick a game slot (e.g., Snooker), adjust **Number of Members** (`-` / `+`), book, and verify the exact party spot count updates live in both Guest and Staff views.

## Scene 4 — Floating AI Concierge Popup & Extend / Late Checkout (60s)
- **Tab A (Bottom-right Floating Chatbot):** Ask `"What villa rooms are free and what's on the vegan menu?"` or `"Book badminton at 6"` -> **Concierge Agent** uses Google Gemini + live PostgreSQL/MongoDB tools to answer INR tariffs, contacts (`+91` Kovalam), or execute bookings/orders.
- **Tab A (`Concierge` tab):** Select **Extend / Late Checkout**, modify check-out date, and submit -> staff sees updated stay extension and INR folio balance automatically.

## Scene 5 — Checkout Payment, Turnover & Legacy PMS Resilience (45s)
- In terminal, toggle PMS outage:
  ```powershell
  Invoke-RestMethod -Method Post -ContentType "application/json" -Body '{"offline":true}' http://localhost:8002/admin/offline
  ```
- **Tab A (`Checkout` tab):** Review itemized INR (`₹`) charges (room + nights/guests + dining + games/spa), select UPI/Card, pay & checkout -> room flips to `DIRTY`, turnover task dispatches to Housekeeping, and XML payload buffers in MongoDB `pms_offline_queue`.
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
- **Show Tab C (Grafana):** Pool gauge climbs to 95%, Redis hit rate & API p95 latency populate, Loki streams JSON logs, and **Firing Alerts (Red Panel)** turns bright red! Reset cleanly afterward with `--mode reset`.
