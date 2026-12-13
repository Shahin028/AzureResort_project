# Azure & Oak Home Stays (`AzureResort_project`)

Full-stack coastal luxury resort platform featuring **separate Guest and Staff Operations apps** (Expo / React Native Web), a **FastAPI + Strawberry GraphQL BFF**, **LangGraph multi-agent orchestration**, **real-time WebSocket + Debezium/Redpanda CDC streaming**, **PostgreSQL (or Supabase) + MongoDB + Redis**, **legacy SOAP PMS integration**, and full **Prometheus / Grafana / Loki / Alertmanager observability**.

---

## Key Features

### Guest Experience App (`apps/shell` — Port `8081`)
- **Account Signup, Login & Email OTP Verification:** Role-based JWT authentication with email OTP verification and Fernet-encrypted guest ID document verification (`PASSPORT`, `DRIVERS_LICENSE`, `NATIONAL_ID`).
- **Curated Room Selection & Date Availability (`Explore`):** Live room inventory across 20 rooms (`101`–`405`) filtered by check-in/check-out dates and member count, hiding dirty/housekeeping internals while locking unavailable rooms.
- **Member-Adjusted Dynamic Room Pricing:** Nightly rates automatically scale with party size (base rate + extra guest nightly rate) within tier guest limits.
- **5-Stage Stay & Digital Key Lifecycle (`Stay & Key`):** Rooms move through `DIRTY` -> `CLEANING` -> `CLEAN` -> `PRE_CHECK` -> `OCCUPIED`. Once housekeeping finishes pre-arrival inspection and pushes the key, the guest unlocks their room via a signed JWT digital key.
- **AI Concierge & Service Requests (`Concierge`):** Real-time guest chat, FAQ/escalation, and service requests (towels, pillows, AC repair, late checkout) routed instantly to on-shift staff.
- **In-Room Dining & Facility Slot Reservations (`Dining & Play`):** 15-item menu across 5 categories (`BREAKFAST`, `SNACKS`, `BEVERAGES`, `MAIN_COURSE`, `DESSERTS`) and 7 resort amenities/games with live slot availability, `+`/`-` typed party size controls per slot, rescheduling, and cancellation refunds.
- **Itemized Billing Folio & Early Checkout (`Checkout`):** Real-time itemized bill combining room charges, dining orders, facility bookings, and cancellations/refunds; guests can pay and check out early at any time, immediately releasing the room for future bookings and triggering housekeeping turnover.
- **About & Contact (`About`):** Resort overview, tiers, check-in guidelines, and concierge contact details.

### Staff Operations Portal (`apps/staff-app` — Port `8082`)
- **Role-Aware Staff Workspace:** Supports `MANAGER`, `HOUSEKEEPING`, `KITCHEN`, `CONCIERGE`, `AMENITIES`, and `MAINTENANCE`.
- **Live Operations Boards (`mfe-housekeeping`):**
  - **Rooms & Front Desk:** Color-coded 20-room live snapshot (`DIRTY`, `CLEANING`, `CLEAN`, `PRE_CHECK`, `RESERVED`, `OCCUPIED`), occupied guest roster details, one-tap turnover completion (`Start Cleaning`, `Mark CLEANED`, `Push Key`), and manual checkout/release.
  - **Kitchen & Bar:** Incoming dining orders queue (`PLACED` -> `PREPARING` -> `READY` -> `DELIVERED`), removing completed items automatically.
  - **Towels & Fix:** Inline load-balanced concierge/housekeeping/maintenance task queue.
  - **Games & Pool:** Live facility occupancy and reservation roster showing booking guest name, party size (`N members / M spots`), and time slots.
- **Zero-Latency Dispatch & ETA Ranking:** Inline shift load balancing (`assign_staff_inline`) pairs requests with active staff immediately, backed by LangGraph ETA dispatch rebalancing.

---

## Room Tiers, Capacity & Pricing (INR)

| Tier | Rooms | Floor | Base Nightly Rate | Extra Guest / Night | Max Guests |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **STANDARD** (`STA`) | `101`–`105` | 1 | ₹4,500.00 | +₹800.00 | 2 |
| **DELUXE** (`DEL`) | `201`–`205` | 2 | ₹6,800.00 | +₹1,100.00 | 3 |
| **SUITE** (`SUI`) | `301`–`305` | 3 | ₹9,500.00 | +₹1,500.00 | 4 |
| **VILLA** (`VIL`) | `401`–`405` | 4 | ₹14,000.00 | +₹2,000.00 | 6 |

---

## Architecture & Tech Stack

- **Frontends (Micro-Frontend Architecture):** Expo (`~58`), React 19, React Native (`0.88`), React Native Web (`0.21`), TypeScript (`~6.0`)
  - `apps/shell` (Guest Portal) -> `apps/mfe-guest`, `apps/mfe-service`, `apps/mfe-amenities`, `apps/shared`
  - `apps/staff-app` (Staff Portal) -> `apps/mfe-housekeeping`, `apps/shared`
- **Backend-for-Frontend (`bff/`):** Python 3.11, FastAPI, Strawberry GraphQL, SQLAlchemy Async (`asyncpg`), PyJWT, Cryptography (`Fernet`), `aiokafka`, `prometheus-client`
- **Multi-Agent Service (`services/agents/`):** FastAPI + LangGraph (`Concierge`, `Housekeeping Dispatch`, optional Gemini `LLM_API_KEY` with deterministic fallback)
- **Legacy PMS Integration (`services/pms-mock/`):** FastAPI SOAP XML endpoint with automatic offline outbox queueing and reconciliation (`/api/pms/reconcile`)
- **Databases & Streaming:** PostgreSQL 16 (compatible with local Docker Postgres or hosted Supabase Postgres via `DATABASE_URL`), MongoDB 7 (service requests, chat logs, alerts), Redis 7 (room readiness & menu cache), Redpanda (Kafka-compatible broker) + Debezium Connect CDC
- **Observability & CI/Security:** Prometheus, Alertmanager, Loki + Promtail, Grafana (`infra/`), GitHub Actions CI running `pytest`, TypeScript `tsc`, `ruff`, `bandit`, and `semgrep` (`.github/workflows/ci-security.yml`)

---

## Quick Start

### 1. Configure Environment
```bash
cp .env.example .env
```
Update secrets (`JWT_SECRET`, `ID_ENCRYPTION_KEY`, `INTERNAL_SERVICE_KEY`) and optionally point `DATABASE_URL` / `MONGO_URI` to Supabase or MongoDB Atlas, or keep the default Docker Compose services.

### 2. Start Backend, Databases & Observability Stack
```bash
docker compose up -d --build
```

### 3. Seed Demo Data (20 Rooms, Menu, 7 Facilities, Staff & Guest Accounts)
```bash
docker compose exec bff python /app/scripts/seed_data.py
```

### 4. Launch Guest & Staff Portals
```bash
# Terminal 1 — Guest App (http://localhost:8081)
cd apps/shell
npm install
npm run web

# Terminal 2 — Staff Ops App (http://localhost:8082)
cd apps/staff-app
npm install
npm run web
```

---

## Service Endpoints & Ports

| Service | Port / URL | Description |
| :--- | :--- | :--- |
| **Guest App (Expo Web)** | `http://localhost:8081` | Guest explore, booking, digital key, dining, billing & checkout |
| **Staff Ops App (Expo Web)** | `http://localhost:8082` | Front desk, housekeeping, kitchen, concierge & amenities boards |
| **BFF API & GraphQL** | `http://localhost:8000` (`/graphql`, `/ws/updates`, `/health`, `/metrics`) | Core API Gateway, Auth, Billing, Bookings & WebSocket hub |
| **LangGraph Agents** | `http://localhost:8001/health` | Concierge AI & Housekeeping ETA dispatch agent |
| **Legacy SOAP PMS Mock** | `http://localhost:8002/health` | SOAP XML check-in/check-out simulator & offline toggle (`/admin/offline`) |
| **Grafana** | `http://localhost:3000` | Pre-provisioned dashboards (default login in `.env.example`) |
| **Prometheus / Alertmanager / Loki** | `9090` / `9093` / `3100` | Metrics, SLA webhook alerting & structured JSON log aggregation |
| **Debezium Connect / Redpanda** | `8083` / `19092` | Postgres WAL CDC connector & Kafka event broker |
| **Postgres / MongoDB / Redis** | `5432` / `27017` / `6379` | Primary relational state, document logs & cache |

---

## Verification, Tests & Load Simulation

```bash
# Run Python unit tests across all backend services
docker compose exec bff pytest -v
docker compose exec agents pytest -v
docker compose exec pms-mock pytest -v

# Run frontend TypeScript typechecks
cd apps/shell && npm run typecheck
cd ../staff-app && npm run typecheck

# Trigger dispatch rebalancing & inspect PMS status
curl -X POST http://localhost:8000/api/dispatch/rebalance
curl http://localhost:8000/api/pms/status

# Simulate GraphQL load & SLA alerts, then reset
docker compose exec bff python /app/scripts/simulate_load.py --mode all
docker compose exec bff python /app/scripts/simulate_load.py --mode reset
```

---

## Project Structure

```text
hotel-resort-app/
├── apps/
│   ├── shell/              # Guest Expo app (port 8081)
│   ├── staff-app/          # Staff Operations Expo app (port 8082)
│   ├── mfe-guest/          # Digital Key, Stay Status & Checkout MFE
│   ├── mfe-service/        # AI Concierge & Service Request MFE
│   ├── mfe-amenities/      # In-Room Dining & Facility Slot MFE
│   ├── mfe-housekeeping/   # Staff Rooms, Kitchen, Towels & Games Boards MFE
│   └── shared/             # Shared theme tokens, images catalog & types
├── bff/                    # FastAPI + Strawberry GraphQL BFF & pytest suite
├── services/
│   ├── agents/             # LangGraph multi-agent orchestration service
│   └── pms-mock/           # Legacy SOAP XML PMS simulator
├── infra/                  # Docker Compose, Postgres init, Prometheus, Alertmanager, Loki, Grafana
├── scripts/                # Seed script & load/alert simulator
├── docs/                   # Architecture, Plan, Requirements Map & Demo Script
└── .github/workflows/      # CI tests, TypeScript check, Ruff, Bandit & Semgrep
```

## Documentation
- [Architecture Overview](docs/ARCHITECTURE.md)
- [Implementation Plan](docs/PLAN.md)
- [Requirements Traceability Map](docs/REQUIREMENTS_MAP.md)
- [End-to-End Demo Script](docs/DEMO_SCRIPT.md)
