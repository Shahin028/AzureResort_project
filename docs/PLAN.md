# Hotel & Resort App — Phase 1 Architecture & Implementation Plan

> **Scope:** Mobile Check-In, Digital Room Key (CDC-triggered), Housekeeping Dispatch, Dining, Amenities Booking, AI Agents, Mock Legacy PMS, Real-time WebSockets, and Full Observability.

---

## 1. Repository Folder Tree

```text
hotel-resort-app/
├── .env                          # Local dev env vars (gitignored)
├── .env.example                  # Committed env template (no real secrets)
├── .gitignore
├── docker-compose.yml            # Root compose including infra/docker-compose.yml
├── .github/
│   ├── dependabot.yml            # Automated dependency updates
│   └── workflows/
│       ├── ci-security.yml       # CodeQL, Semgrep, Bandit, Trivy, pytest/tsc
│       └── test.yml              # Unit & integration tests
├── apps/
│   ├── shell/                    # Expo Router shell app (Web/iOS/Android) + bottom tabs + WS client
│   ├── mfe-guest/                # MFE 1: Stay, ID Upload (encrypted), Digital Key, Checkout
│   ├── mfe-housekeeping/         # MFE 2: Staff Housekeeping Priority Board + Kitchen Order Queue
│   ├── mfe-service/              # MFE 3: Towels/AC/Maintenance Requests + Concierge AI Chat
│   └── mfe-amenities/            # MFE 4: Dining Menu/Cart/Orders + Facilities & Pool Booking
├── bff/                          # Python FastAPI + Strawberry GraphQL + REST + WS + Kafka consumer
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py               # FastAPI entrypoint, CORS, /metrics, /ws, routers
│       ├── config.py             # Settings loaded from env
│       ├── db/
│       │   ├── postgres.py       # SQLAlchemy async engine & session
│       │   ├── models.py         # ORM models (12 core tables + outbox fallback)
│       │   ├── mongo.py          # Motor async client + 5 collections
│       │   └── redis_cache.py    # Cache helpers (30s TTL, invalidation, hit/miss logging)
│       ├── graphql/
│       │   ├── schema.py         # Strawberry Query & Mutation root
│       │   ├── types.py          # GraphQL types & inputs
│       │   └── resolvers.py      # Domain resolvers
│       ├── routers/
│       │   ├── auth.py           # Guest/staff JWT login & token helpers
│       │   ├── checkin.py        # Multipart ID upload (Fernet encrypted at rest) + verification
│       │   ├── ws.py             # WebSocket/SSE hub for live push to rooms/staff/kitchen
│       │   └── alerts.py         # Alertmanager webhook receiver + Prometheus custom metrics
│       ├── streaming/
│       │   ├── producer.py       # Redpanda/Kafka async producer
│       │   ├── consumer.py       # Debezium CDC (`db.rooms`) + domain topic consumers
│       │   └── outbox_poller.py  # Fallback poller if CDC_MODE=outbox
│       ├── services/
│       │   ├── key_service.py    # Key Guard check + signed expiring JWT room key
│       │   ├── pms_adapter.py    # Anti-corruption layer to pms-mock + offline queue + nightly job
│       │   └── sla_monitor.py    # Background loop updating Prometheus SLA/pool gauges
│       └── tests/
├── services/
│   ├── agents/                   # Dispatch, Concierge, and Key Guard AI Agents (FastAPI :8001)
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   └── app/
│   │       ├── main.py           # Agent endpoints + /metrics + Kafka listeners
│   │       ├── tools.py          # check_availability, create_booking, place_order, assign_staff
│   │       ├── dispatch_agent.py # Ranks dirty rooms by ETA; assigns HK/kitchen/pool staff
│   │       ├── concierge_agent.py# Classifies requests, diet-aware dining, NLP slot booking
│   │       └── key_guard_agent.py# Validates ID_VERIFIED before key issuance
│   └── pms-mock/                 # Mock on-prem legacy Java-style SOAP/XML + file queue (:8002)
│       ├── Dockerfile
│       ├── requirements.txt
│       └── app/
│           ├── main.py           # SOAP/XML endpoints, offline toggle, /metrics
│           └── outbox_queue/     # Persisted XML payloads & reconciliation logs
├── infra/                        # (Already scaffolded in workspace)
│   ├── docker-compose.yml
│   ├── postgres/init.sql
│   ├── debezium/register-postgres.json
│   ├── prometheus/prometheus.yml
│   ├── alerts/hotel_alerts.yml
│   ├── alertmanager/alertmanager.yml
│   ├── loki/{loki-config.yml, promtail-config.yml}
│   ├── grafana/
│   │   ├── provisioning/{datasources,dashboards}
│   │   └── dashboards/hotel-ops.json
│   └── k8s/                      # Kubernetes Deployment, Service, HPA manifests (Phase 7/8)
├── scripts/
│   ├── seed_data.py              # Demo rooms, guests, staff, 15 menu items, 6+ facilities, slots, orders
│   └── simulate_load.py          # Load & alert-triggering simulator
└── docs/
    ├── PLAN.md                   # This P1 architecture plan
    ├── REQUIREMENTS_MAP.md       # Requirement -> file/folder -> how to demo
    ├── ARCHITECTURE.md           # Mermaid diagrams (Deployment, K8s HPA, Legacy VPN/PMS)
    └── DEMO_SCRIPT.md            # Hackathon walkthrough script
```

---

## 2. Database & Cache Schemas

### 2.1 PostgreSQL (`hotel_db`) — 12 Core Tables (+ Outbox Fallback)

1. **`rooms`** *(Debezium CDC tracked: `public.rooms` -> `db.rooms`)*
   - `id` `UUID PK`, `room_number` `VARCHAR(16) UNIQUE NOT NULL`, `floor` `INT`, `room_type` `VARCHAR(32)` (`STANDARD`, `DELUXE`, `SUITE`, `VILLA`), `status` `VARCHAR(24)` (`DIRTY`, `CLEANING`, `INSPECTED`, `CLEAN`, `OCCUPIED`, `MAINTENANCE`), `updated_at` `TIMESTAMPTZ`
2. **`guests`**
   - `id` `UUID PK`, `full_name` `VARCHAR(120) NOT NULL`, `email` `VARCHAR(160) UNIQUE NOT NULL`, `phone` `VARCHAR(32)`, `id_document_type` `VARCHAR(32)`, `id_encrypted_path` `TEXT`, `id_verification_status` `VARCHAR(24)` (`PENDING`, `ID_VERIFIED`, `REJECTED`), `loyalty_tier` `VARCHAR(24)`, `created_at` `TIMESTAMPTZ`
3. **`bookings`**
   - `id` `UUID PK`, `booking_ref` `VARCHAR(32) UNIQUE NOT NULL`, `guest_id` `UUID FK -> guests(id)`, `room_id` `UUID FK -> rooms(id)`, `eta_at` `TIMESTAMPTZ NOT NULL`, `check_in_at` `TIMESTAMPTZ`, `check_out_at` `TIMESTAMPTZ NOT NULL`, `checked_in` `BOOLEAN DEFAULT FALSE`, `checked_out` `BOOLEAN DEFAULT FALSE`, `status` `VARCHAR(24)` (`CONFIRMED`, `CHECKED_IN`, `CHECKED_OUT`, `CANCELLED`), `digital_key_jti` `VARCHAR(64)`
4. **`billing_folios`**
   - `id` `UUID PK`, `booking_id` `UUID FK -> bookings(id)`, `description` `TEXT NOT NULL`, `category` `VARCHAR(32)` (`ROOM`, `DINING`, `AMENITY`, `SERVICE`), `amount_cents` `INT NOT NULL`, `pms_synced` `BOOLEAN DEFAULT FALSE`, `created_at` `TIMESTAMPTZ`
5. **`staff_shifts`**
   - `id` `UUID PK`, `staff_name` `VARCHAR(120) NOT NULL`, `role` `VARCHAR(32)` (`HOUSEKEEPING`, `KITCHEN`, `CONCIERGE`, `AMENITIES`, `MAINTENANCE`), `shift_start` `TIMESTAMPTZ`, `shift_end` `TIMESTAMPTZ`, `is_active` `BOOLEAN DEFAULT TRUE`, `active_load` `INT DEFAULT 0`
6. **`tasks`**
   - `id` `UUID PK`, `room_id` `UUID FK -> rooms(id) NULL`, `booking_id` `UUID FK -> bookings(id) NULL`, `assigned_staff_id` `UUID FK -> staff_shifts(id) NULL`, `task_type` `VARCHAR(32)` (`HOUSEKEEPING`, `MAINTENANCE`, `TURNOVER`), `priority_score` `INT NOT NULL DEFAULT 50`, `status` `VARCHAR(24)` (`PENDING`, `IN_PROGRESS`, `DONE`), `notes` `TEXT`, `created_at` `TIMESTAMPTZ`, `updated_at` `TIMESTAMPTZ`
7. **`facilities`**
   - `id` `UUID PK`, `slug` `VARCHAR(48) UNIQUE NOT NULL` (`pool`, `badminton`, `snooker`, `table_tennis`, `game_room`, `gym`, `spa`), `name` `VARCHAR(100) NOT NULL`, `category` `VARCHAR(32)`, `open_hour` `TIME NOT NULL`, `close_hour` `TIME NOT NULL`, `slot_minutes` `INT NOT NULL`, `capacity` `INT NOT NULL`, `price_cents` `INT NOT NULL DEFAULT 0`, `is_active` `BOOLEAN DEFAULT TRUE`
8. **`facility_slots`**
   - `id` `UUID PK`, `facility_id` `UUID FK -> facilities(id)`, `slot_date` `DATE NOT NULL`, `start_time` `TIME NOT NULL`, `end_time` `TIME NOT NULL`, `booked_count` `INT NOT NULL DEFAULT 0`, `capacity` `INT NOT NULL`
   - Constraint: `UNIQUE (facility_id, slot_date, start_time)` and `CHECK (booked_count <= capacity)`
9. **`facility_bookings`**
   - `id` `UUID PK`, `slot_id` `UUID FK -> facility_slots(id)`, `guest_id` `UUID FK -> guests(id)`, `booking_id` `UUID FK -> bookings(id) NULL`, `guests_count` `INT NOT NULL DEFAULT 1`, `status` `VARCHAR(24)` (`BOOKED`, `CANCELLED`, `COMPLETED`), `reminder_sent` `BOOLEAN DEFAULT FALSE`, `created_at` `TIMESTAMPTZ`
   - Constraint: `UNIQUE (slot_id, guest_id)` (prevents duplicate guest booking on same slot; transaction + `SELECT ... FOR UPDATE` on `facility_slots` prevents overbooking)
10. **`menu_items`**
    - `id` `UUID PK`, `name` `VARCHAR(120) NOT NULL`, `category` `VARCHAR(32)` (`BREAKFAST`, `SNACKS`, `BEVERAGES`, `MAIN_COURSE`, `DESSERTS`), `description` `TEXT`, `price_cents` `INT NOT NULL`, `dietary_tags` `TEXT[]` (`VEG`, `VEGAN`, `GLUTEN_FREE`, `NUT_FREE`), `in_stock` `BOOLEAN NOT NULL DEFAULT TRUE`
11. **`orders`**
    - `id` `UUID PK`, `booking_id` `UUID FK -> bookings(id)`, `guest_id` `UUID FK -> guests(id)`, `room_number` `VARCHAR(16) NOT NULL`, `status` `VARCHAR(24)` (`PLACED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`), `total_cents` `INT NOT NULL`, `assigned_staff_id` `UUID FK -> staff_shifts(id) NULL`, `created_at` `TIMESTAMPTZ`, `updated_at` `TIMESTAMPTZ`
12. **`order_items`**
    - `id` `UUID PK`, `order_id` `UUID FK -> orders(id) ON DELETE CASCADE`, `menu_item_id` `UUID FK -> menu_items(id)`, `quantity` `INT NOT NULL`, `unit_price_cents` `INT NOT NULL`
13. **`cdc_outbox`** *(Fallback when `CDC_MODE=outbox`)*
    - `id` `UUID PK`, `aggregate_type` `VARCHAR(64)`, `aggregate_id` `UUID`, `topic` `VARCHAR(128)`, `payload` `JSONB`, `published` `BOOLEAN DEFAULT FALSE`, `created_at` `TIMESTAMPTZ`

### 2.2 MongoDB (`hotel_logs`) — 5 Collections

1. **`service_requests`**: `{ _id, booking_id, guest_id, room_number, category (TOWELS|PILLOWS|AC_REPAIR|LATE_CHECKOUT|MAINTENANCE|OTHER), description, status (OPEN|ASSIGNED|IN_PROGRESS|DONE), assigned_staff_id, assigned_staff_name, priority, created_at, updated_at }`
2. **`chat_messages`**: `{ _id, booking_id, guest_id, sender (GUEST|CONCIERGE_AGENT|STAFF), message, tool_calls[], created_at }`
3. **`id_verification_logs`**: `{ _id, guest_id, booking_id, document_type, encrypted_file_path, key_guard_decision (APPROVED|DENIED), reason, verified_at }`
4. **`order_status_log`**: `{ _id, order_id, previous_status, new_status, actor, timestamp }`
5. **`guest_preferences`**: `{ _id, guest_id (unique), dietary_restrictions[], allergies[], room_temp_c, pillow_type, notes, updated_at }`

### 2.3 Redis (`redis://redis:6379/0`) — Keys & Invalidation (TTL = 30s)

- `room:readiness:{room_id}` -> JSON `{ status, updated_at }` (invalidated on `db.rooms` CDC event)
- `facility:availability:{facility_slug}:{date}` -> JSON slots + live occupancy (invalidated on `amenity.booked` / `amenity.capacity.changed`)
- `menu:out_of_stock` -> JSON set of unavailable `menu_item_id`s (invalidated immediately when kitchen toggles stock)
- Every `get` logs structured JSON: `{ event: "cache_hit" | "cache_miss", key, service: "bff" }`.

---

## 3. API & GraphQL Schema

### 3.1 GraphQL (`POST /graphql` via Strawberry)

- **Queries**
  - `myStay(bookingRef: String!): BookingStayView` (booking, room status, ID status, active digital key, folio summary)
  - `housekeepingBoard: [HousekeepingTaskView!]!` (sorted by Dispatch Agent ETA priority)
  - `kitchenQueue: [DiningOrderView!]!` (active orders `PLACED`, `PREPARING`, `OUT_FOR_DELIVERY`)
  - `serviceRequests(status: String, bookingId: UUID): [ServiceRequestView!]!`
  - `menuItems(category: String, includeOutOfStock: Boolean = false): [MenuItemView!]!`
  - `facilities(date: Date!): [FacilityAvailabilityView!]!` (includes live `"Available now"` / `"Busy"` & pool occupancy %)
  - `guestPreferences(guestId: UUID!): GuestPreferencesView`
  - `chatHistory(bookingId: UUID!): [ChatMessageView!]!`
- **Mutations**
  - `updateRoomStatus(roomId: UUID!, status: RoomStatus!): RoomView!` *(updates Postgres -> triggers Debezium CDC -> key issuance)*
  - `createServiceRequest(input: ServiceRequestInput!): ServiceRequestView!`
  - `updateServiceRequestStatus(requestId: String!, status: ServiceStatus!, staffId: UUID): ServiceRequestView!`
  - `placeDiningOrder(input: PlaceOrderInput!): DiningOrderView!`
  - `updateOrderStatus(orderId: UUID!, status: OrderStatus!): DiningOrderView!`
  - `toggleMenuItemStock(menuItemId: UUID!, inStock: Boolean!): MenuItemView!`
  - `bookFacilitySlot(slotId: UUID!, guestId: UUID!, bookingId: UUID, guestsCount: Int = 1): FacilityBookingView!`
  - `cancelOrRescheduleFacilityBooking(facilityBookingId: UUID!, newSlotId: UUID): FacilityBookingView!`
  - `sendConciergeMessage(bookingId: UUID!, guestId: UUID!, message: String!): ConciergeReplyView!`
  - `checkoutGuest(bookingId: UUID!): CheckoutResultView!` *(finalizes folio, syncs PMS, sets room `DIRTY`, creates turnover task)*

### 3.2 REST Endpoints (FastAPI BFF `:8000`)

- `GET /health` — Postgres, Mongo, Redis, Kafka health check
- `GET /metrics` — Prometheus metrics endpoint (latency histograms + SLA/pool gauges)
- `POST /api/auth/token` — Demo guest/staff login returning JWT
- `POST /api/checkin/{booking_id}/upload-id` — Multipart ID upload -> Fernet encryption at rest -> sets `ID_VERIFIED` -> logs to `id_verification_logs` -> if room already `CLEAN`, triggers Key Guard + key issuance
- `GET /api/keys/{booking_id}` — Fetch/verify current digital room key JWT
- `POST /api/alerts/webhook` — Receives Alertmanager webhooks and broadcasts to staff WebSocket
- `GET /api/pms/reconcile` — Triggers/inspects PMS sync & offline queue status
- `WS /ws/{channel}` — Channels: `guest:{booking_id}`, `staff:housekeeping`, `staff:kitchen`, `staff:concierge`, `amenities:live`

---

## 4. Event List (Redpanda/Kafka + WebSocket Push)

### 4.1 Redpanda Topics (matching `infra/docker-compose.yml`)

| Topic | Producer | Consumer(s) | Key Payload Fields |
| :--- | :--- | :--- | :--- |
| `db.rooms` | Debezium CDC (`public.rooms`) / Outbox fallback | BFF CDC Consumer | `after.id`, `after.room_number`, `after.status`, `op` |
| `housekeeping.priority` | Agents (`Dispatch`) / BFF | BFF WS (`staff:housekeeping`) | `task_id`, `room_id`, `room_number`, `priority_score`, `guest_eta`, `assigned_staff` |
| `key.issued` | BFF (`key_service` after `Key Guard`) | BFF WS (`guest:{booking_id}`) | `booking_id`, `room_number`, `token`, `expires_at` |
| `service.requested` | BFF (`createServiceRequest`) | Agents (`Concierge`) | `request_id`, `booking_id`, `room_number`, `category`, `description` |
| `service.status` | Agents (`Concierge`) / BFF | BFF WS (`guest:{booking_id}`, `staff:concierge`) | `request_id`, `status`, `assigned_staff_name`, `updated_at` |
| `dining.order.placed` | BFF (`placeDiningOrder`) | Agents (`Dispatch`), BFF WS (`staff:kitchen`) | `order_id`, `room_number`, `items[]`, `total_cents` |
| `dining.order.status` | BFF (`updateOrderStatus`) | BFF WS (`guest:{booking_id}`, `staff:kitchen`) | `order_id`, `status`, `updated_at` |
| `amenity.booked` | BFF (`bookFacilitySlot`) | BFF WS (`amenities:live`), Agents | `facility_booking_id`, `facility_slug`, `slot_id`, `booked_count`, `capacity` |
| `amenity.reminder` | BFF / Scheduler (15 min before slot) | BFF WS (`guest:{booking_id}`) | `facility_booking_id`, `guest_id`, `facility_name`, `start_time` |
| `amenity.capacity.changed` | BFF (`book`/`cancel`) | BFF WS (`amenities:live`) | `facility_slug`, `date`, `occupancy_pct`, `live_status` (`Available now`/`Busy`) |

---

## 5. Ports & Network Map

| Service | Container Name | Internal Port | Host Port | Purpose |
| :--- | :--- | :---: | :---: | :--- |
| **PostgreSQL 16** | `hotel-postgres` | `5432` | `5432` | Primary relational DB (`wal_level=logical`) |
| **MongoDB 7** | `hotel-mongodb` | `27017` | `27017` | Service requests, chat, ID logs, preferences |
| **Redis 7** | `hotel-redis` | `6379` | `6379` | 30s TTL cache + out-of-stock flags |
| **Redpanda (Kafka)** | `hotel-redpanda` | `9092` | `19092` | Event streaming (`9092` internal, `19092` host) |
| **Debezium Connect** | `hotel-debezium` | `8083` | `8083` | PostgreSQL CDC -> `db.rooms` |
| **BFF (FastAPI + GQL)** | `hotel-bff` | `8000` | `8000` | GraphQL, REST, WebSockets, CDC consumer |
| **Agents Service** | `hotel-agents` | `8001` | `8001` | Dispatch, Concierge, Key Guard agents |
| **PMS Mock Service** | `hotel-pms-mock` | `8002` | `8002` | Legacy SOAP/XML mock + offline queue |
| **Prometheus** | `hotel-prometheus` | `9090` | `9090` | Metrics scraping & alert rule evaluation |
| **Alertmanager** | `hotel-alertmanager` | `9093` | `9093` | Alert routing -> BFF webhook |
| **Loki** | `hotel-loki` | `3100` | `3100` | Centralized structured JSON logs |
| **Grafana** | `hotel-grafana` | `3000` | `3000` | Dashboards (`hotel-ops.json`) + red alert panels |
| **Expo Web / Metro** | *(host dev server)* | `8081` | `8081` | Shell + 4 MFEs (Web, iOS, Android) |
