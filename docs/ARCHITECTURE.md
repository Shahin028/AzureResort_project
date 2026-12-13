# Architecture & Production Scaling Theory

This document covers the production deployment topology, peak check-in autoscaling (3–6 PM), multi-region high availability, legacy on-premises PMS integration, and real-time CDC event flow.

---

## 1. Deployment, Kubernetes + HPA & Multi-Region High Availability

```mermaid
flowchart TD
    Clients["Guest & Staff Apps (Expo Web / iOS / Android)"] --> GeoDNS["Global GeoDNS / Anycast Edge"]

    subgraph RegionPrimary["Primary Cloud Region (Active)"]
        LB["Cloud Load Balancer & TLS Termination"]
        GeoDNS --> LB

        subgraph K8s["Kubernetes Cluster (EKS / GKE)"]
            Ingress["Ingress Controller (REST / GraphQL / WS)"]
            HPA["HPA: 3-6 PM Peak Check-In (2 to 12 Pods at 65% CPU)"]
            BFF["BFF Pods (FastAPI + Strawberry + WS Hub)"]
            Agents["AI Agents Pods (Dispatch / Concierge / Key Guard)"]
            Debezium["Debezium CDC Connect Workers"]

            LB --> Ingress --> BFF
            HPA -. "Scales Replicas" .-> BFF
            BFF --> Agents
        end

        subgraph DataTier["High-Availability Data & Streaming Tier"]
            PGPrimary["PostgreSQL Primary (WAL Logical + Transactions)"]
            PGReplica["PostgreSQL Read Replicas (Menu / Folio / Boards)"]
            RedisCluster["Redis Cluster (30s TTL Cache + WS Pub/Sub)"]
            Kafka["Redpanda / Kafka Cluster (Partitioned Topics)"]
            MongoRS["MongoDB Replica Set (Requests / Chat / Audit)"]

            BFF --> PGPrimary
            BFF --> PGReplica
            BFF --> RedisCluster
            BFF --> MongoRS
            PGPrimary --> Debezium --> Kafka --> BFF
            Kafka --> Agents
        end
    end

    subgraph RegionDR["Secondary Region (Warm Standby / Multi-Region HA)"]
        DR_LB["Standby Load Balancer"]
        DR_PG["Cross-Region Read Replica (Async WAL Stream)"]
        DR_Kafka["MirrorMaker / Replicated Topics"]
        GeoDNS -. "Health-Check Failover" .-> DR_LB
        PGPrimary -. "Cross-Region Replication" .-> DR_PG
        Kafka -. "Async Mirror" .-> DR_Kafka
    end
```

### Peak Check-In & Max-Load Handling Strategy (3–6 PM)
- **Horizontal Pod Autoscaler (HPA):** Defined in [infra/k8s/bff-deployment-hpa.yaml](../infra/k8s/bff-deployment-hpa.yaml) (`minReplicas: 2`, `maxReplicas: 12`, scaling up rapidly in 30s windows at 65% CPU and cooling down over 300s to prevent flapping).
- **Read/Write Split & Atomic Writes:** Heavy read queries (`myStay`, `facilities`, `menuItems`) hit **Redis Cluster** first (30s TTL) and fall back to **PostgreSQL Read Replicas**, keeping the Primary free for transactional writes (`SELECT ... FOR UPDATE` on `facility_slots`).
- **Kafka Partitioning:** Topics like `db.rooms`, `dining.order.placed`, and `service.requested` are partitioned by `room_id` / `booking_id`, guaranteeing per-room ordering while letting multiple BFF and Agent consumer pods process events in parallel.

---

## 2. Legacy On-Premises PMS Integration (Anti-Corruption Layer)

```mermaid
flowchart LR
    subgraph Cloud["Cloud Resort Platform"]
        BFF["BFF Domain Logic (Check-In / Checkout / Folio)"]
        ACL["Anti-Corruption Adapter (pms_adapter.py)"]
        OfflineQ["MongoDB Offline Queue (pms_offline_queue)"]
        Reconciler["Nightly & Periodic Reconciliation Job"]
        BFF --> ACL
        ACL -- "Translate JSON to SOAP/XML" --> Gateway
        ACL -- "If 503 or Network Down" --> OfflineQ
        Reconciler -- "Replay PENDING Items" --> ACL
        OfflineQ --> Reconciler
    end

    subgraph Tunnel["Secure Connectivity"]
        Gateway["Site-to-Site IPSec VPN / Mutual-TLS API Gateway"]
    end

    subgraph OnPrem["Resort On-Premises Data Center"]
        JavaPMS["Legacy Java SOAP/XML PMS (:8002 pms-mock)"]
        LocalDB["Legacy On-Premises Local DB & XML Outbox"]
        Gateway --> JavaPMS --> LocalDB
    end
```

### Resilience Guarantees
- **Domain Isolation:** Cloud services never depend on legacy SOAP/XML tags (`<pms:CheckInSyncRequest>`, `<pms:CheckoutSyncRequest>`). All translation happens inside [pms_adapter.py](file:///c:/Users/shibi/project_%20ict/hotel-resort-app/bff/app/services/pms_adapter.py).
- **Zero Lost Folios on Outage:** When the on-prem PMS or VPN drops (`503`), the adapter buffers the exact XML envelope in MongoDB (`pms_offline_queue`), while `pms_reconciliation_loop` and `POST /api/pms/reconcile` drain pending items and mark `billing_folios.pms_synced = true` once restored.

---

## 3. Live Debezium CDC -> Instant Digital Key Sequence

```mermaid
sequenceDiagram
    actor Guest as Guest Phone (mfe-guest)
    actor HK as Housekeeper (mfe-housekeeping)
    participant BFF as FastAPI BFF & WS Hub
    participant PG as PostgreSQL (public.rooms)
    participant Deb as Debezium CDC
    participant Kafka as Redpanda (db.rooms & key.issued)
    participant Guard as Key Guard Agent
    participant Redis as Redis Cache

    Guest->>BFF: POST /api/checkin/{id}/upload-id (Passport)
    BFF-->>Guest: Fernet encrypted at rest -> ID_VERIFIED (Waiting for CLEAN)
    HK->>BFF: Mutation updateRoomStatus(roomId, "CLEAN")
    BFF->>PG: UPDATE rooms SET status = 'CLEAN'
    PG->>Deb: Logical WAL Change (op: "u", status: "CLEAN")
    Deb->>Kafka: Publish to topic db.rooms
    Kafka->>BFF: Consume db.rooms event
    BFF->>Redis: DEL room:readiness:{room_id}
    BFF->>Guard: Validate ID_VERIFIED + CLEAN + Active Stay
    Guard-->>BFF: Approved
    BFF->>Kafka: Publish signed JWT key to key.issued
    Kafka->>BFF: Consume key.issued
    BFF-->>Guest: WebSocket Push (key_issued + JWT)
    Guest->>BFF: POST /api/keys/verify (Tap to Unlock Door)
    BFF-->>Guest: Door Unlocked
```
