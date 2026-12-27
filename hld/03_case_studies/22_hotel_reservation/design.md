# System Design: Hotel Reservation System (Booking.com)

## The idea
- **Hard part**: handling 200 searches for every booking across 912.5M room-night rows while guaranteeing multi-night stays never exceed a hotel's room limit.
- **Picture it**: a bike-rental shop that books by bike size (small, medium, large) instead of reserving bike #7. For a 3-day trip, the clerk checks medium bikes across Monday, Tuesday, and Wednesday in date order, and assigns a real bike at pickup.
- **Key idea**: *fungible room-type counts* per `(hotel_id, room_type_id, stay_date)` sharded by `hotel_id` so multi-night holds and edits lock in `stay_date ASC` order inside one SQL transaction, while OpenSearch + Redis serve 200:1 search via outbox updates.
- **Why the simple way fails**: running 5,800 peak searches/s directly on 912.5M SQL rows swamps a booking DB sized for 60 peak bookings/s. Assigning physical room numbers early rejects a Mon–Fri stay even when Room 201 is free Mon–Wed and Room 202 Wed–Fri.
- **Remember**: "Count fungible room types per night, shard by `hotel_id` for single-shard ACID stays, and split search into OpenSearch plus Redis."

---

## 1. Requirements & Scope
- **Functional**: search hotels by city/geo-bounding box, `[check_in, check_out)` dates, guest count, and filters (price, rating, amenities); view room types and nightly rates; lock a price quote and create/modify/cancel a multi-night reservation; support hotel-configured overbooking limits (e.g., *10%* above physical room count) and partner/hotelier inventory updates.
- **Non-functional**: strong consistency on room-type inventory (**never exceed `effective_cap` on any night of a stay**); eventual consistency (*a few seconds* lag acceptable) for search results and calendar pricing; search P99 < 250 ms; booking P99 < 500 ms; 99.95% booking availability.
- **Out of scope**: physical room assignment at front desk (PMS check-in workflow), flight/car bundles, review moderation ML.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Active room types | *500,000 hotels* × *5 room types avg* | 2.5M room types |
| Rolling 365-day inventory rows | 2.5M room types × *365 days ahead* | 912.5M inventory rows |
| Inventory table raw size | 912.5M rows × *100 B/row* | 91.25 GB (~250 GB with indexes) |
| Daily bookings | *500,000 reservations/day* (*3 nights avg*) | ~5.8 bookings/s avg, ~60/s peak (*10× spike*) |
| Inventory row updates at peak | 60 bookings/s × *3 nights* × *2 (mods/cancels)* | ~360 row updates/s peak |
| Search read traffic | 500,000 bookings/day × *200:1 search-to-book ratio* | 100M searches/day (~1,160/s avg, ~5,800/s peak at *5×*) |
| Annual reservation storage | 500,000/day × 365 × *1 KB/reservation* | 182.5 GB/year |

**Reading the numbers**: Write throughput is low (~60 bookings/s peak), while search reads are two orders of magnitude higher (~5,800 req/s peak) and require multi-attribute geo/price filtering. Meanwhile, the entire 365-day inventory table is ~250 GB with indexes, which fits comfortably in RAM/SSD across *16* PostgreSQL shards partitioned by `hotel_id` (~16 GB/shard). This cleanly separates a sharded ACID booking store from a read-optimized search index.

---

## 3. API Contracts & Data Schema
- `GET /v1/search?city=tokyo&check_in=2026-10-10&check_out=2026-10-13&guests=2&max_price_cents=30000` → `200 {hotels: [{hotel_id, min_total_cents, currency, available_room_types}]}`
- `POST /v1/quotes` `{hotel_id, room_type_id, check_in, check_out, rooms, guest_currency}` → `201 {quote_id, nightly_cents: [...], total_cents, currency, guest_total, guest_currency, expires_at}`
- `POST /v1/reservations` (`Idempotency-Key`) `{quote_id, guest_info, payment_token}` → `201 {reservation_id, status: CONFIRMED}`, `402` declined, or `202 {reservation_id, status: PAYMENT_UNKNOWN}`
- `PATCH /v1/reservations/{id}` (`Idempotency-Key`) `{new_check_in, new_check_out, new_rooms}` → `200 {reservation_id, price_delta_cents}`
- `DELETE /v1/reservations/{id}` → `200 {reservation_id, status: CANCELLED, refund_cents}`
- `quote_id` and `reservation_id` carry the `hotel_id`, so a request goes straight to the right shard. (UUID version 8 leaves most bits free for your own data.)

```sql
-- Sharded by hotel_id so all room types, dates, and reservations for one hotel
-- live on the same PostgreSQL shard (single-shard ACID transactions, no 2PC).
room_type_inventory (
    hotel_id        BIGINT NOT NULL,
    room_type_id    INT NOT NULL,
    stay_date       DATE NOT NULL,          -- half-open stay [check_in, check_out)
    total_inventory INT NOT NULL,           -- physical rooms of this type
    overbook_limit  INT NOT NULL DEFAULT 0, -- intentional extra rooms allowed (e.g. floor(0.10 * total))
    out_of_order    INT NOT NULL DEFAULT 0, -- rooms closed for repairs, blocks new bookings only
    total_reserved  INT NOT NULL DEFAULT 0,
    rate_cents      INT NOT NULL,           -- integer minor units, never float
    currency        CHAR(3) NOT NULL,
    version         INT NOT NULL DEFAULT 0,
    PRIMARY KEY (hotel_id, room_type_id, stay_date),
    CHECK (total_reserved >= 0 AND total_reserved <= total_inventory + overbook_limit)
);

reservations (
    reservation_id  UUID PRIMARY KEY,
    hotel_id        BIGINT NOT NULL,
    room_type_id    INT NOT NULL,
    guest_id        BIGINT NOT NULL,
    idem_key        TEXT NOT NULL,          -- from the guest's request
    psp_idem_key    TEXT NOT NULL UNIQUE,   -- sent to the payment gateway, saved before the call
    check_in        DATE NOT NULL,
    check_out       DATE NOT NULL,
    rooms           INT NOT NULL,
    total_cents     BIGINT NOT NULL,        -- what the hotel is paid, in `currency`
    currency        CHAR(3) NOT NULL,
    guest_total     BIGINT NOT NULL,        -- what the guest saw and paid, in smallest units
    guest_currency  CHAR(3) NOT NULL,
    fx_rate_id      BIGINT,                 -- the exchange rate used, NULL if same currency
    status          TEXT NOT NULL,          -- PENDING_PAYMENT | CONFIRMED | PAYMENT_UNKNOWN | CANCELLED
    created_at      TIMESTAMPTZ NOT NULL,
    UNIQUE (hotel_id, guest_id, idem_key),
    CHECK (check_out > check_in AND rooms > 0)
);

outbox_events (
    seq_id          BIGSERIAL PRIMARY KEY,
    hotel_id        BIGINT NOT NULL,
    event_type      TEXT NOT NULL,          -- INVENTORY_CHANGED | RESERVATION_CONFIRMED | RESERVATION_CANCELLED
    payload         JSONB NOT NULL,
    published_at    TIMESTAMPTZ
);
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Guest[Guests / Web & Mobile] --> GW[API Gateway]
    Hotelier[Hoteliers / Channel Managers] --> GW
    GW -->|search queries| SearchSvc[Search & Availability Service]
    SearchSvc --> ES[(Search Index: OpenSearch)]
    SearchSvc --> Cache[(Redis: Hotel Rates & Availability Cache)]
    GW -->|quotes & bookings| ResSvc[Reservation Service]
    ResSvc -->|single-shard ACID tx by hotel_id| DB[(Sharded Booking DB: PostgreSQL)]
    ResSvc -->|authorize / capture| PSP[Payment Gateway]
    DB -->|Transactional Outbox / CDC| Bus[Kafka: inventory-events]
    Bus --> Indexer[Search & Cache Projector]
    Indexer --> ES
    Indexer --> Cache
    Bus --> Notif[Confirmation & PMS Sync Workers]
    Reconciler[Payment Reconciler] -->|resolve PAYMENT_UNKNOWN| DB
    Reconciler --> PSP
```

### Key flow
```mermaid
sequenceDiagram
    participant G as Guest
    participant R as Reservation Service
    participant DB as Booking DB (hotel shard)
    participant PSP as Payment Gateway
    participant K as Kafka Outbox
    G->>R: POST /reservations (quote_id, idem_key, payment_token)
    R->>R: verify quote signature, expiry, and date range
    R->>DB: BEGIN, lock nights [check_in, check_out) ORDER BY stay_date, add to total_reserved
    alt every night has capacity
        DB-->>R: returned_nights == requested_nights, insert PENDING_PAYMENT + outbox, COMMIT
        R->>PSP: authorize_and_capture(guest_total, guest_currency, psp_idem_key)
        alt payment succeeds
            PSP-->>R: 200 PAID
            R->>DB: UPDATE reservation to CONFIRMED + outbox, COMMIT
            DB-->>K: publish INVENTORY_CHANGED & RESERVATION_CONFIRMED
            R-->>G: 201 CONFIRMED
        else payment declines
            PSP-->>R: 402 DECLINED
            R->>DB: BEGIN, mark CANCELLED only if still PENDING_PAYMENT, then decrement total_reserved, COMMIT
            R-->>G: 402 Payment declined
        else payment times out
            PSP--xR: timeout, outcome unknown
            R->>DB: UPDATE reservation to PAYMENT_UNKNOWN (keep rooms reserved)
            R-->>G: 202 Payment pending verification
        end
    else any night sold out
        DB-->>R: returned_nights < requested_nights, ROLLBACK
        R-->>G: 409 Rooms no longer available for selected dates
    end
```

**Say while drawing:** Tracking fungible counts per `(hotel_id, room_type_id, stay_date)` avoids room-fragmentation problems, and sharding by `hotel_id` keeps every night of a multi-night booking inside one PostgreSQL transaction. Rooms are reserved before calling the PSP so concurrent guests cannot oversell while payment is in flight, and timeouts go to `PAYMENT_UNKNOWN` for reconciliation.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Room-type counts vs. physical room assignment (preventing fragmentation)
Assigning a specific physical room (e.g., `Room 201`) at booking time creates a bin-packing fragmentation bug: if Room 201 is free Mon–Wed and Room 202 is free Wed–Fri, a guest requesting Mon–Fri gets rejected even though the hotel has a vacant King room every single night.
- **Fungible inventory per `(hotel_id, room_type_id, stay_date)`**: Reservations only reserve *capacity* in a room type for each occupied night in `[check_in, check_out)` (checkout day is excluded because the room turns over before the next guest checks in).
- **Controlled overbooking**: Hotels set `overbook_limit` per room type/date (e.g., *10%* of `total_inventory`) based on historical cancellation rates. The database `CHECK (total_reserved <= total_inventory + overbook_limit)` enforces the hotel's chosen ceiling as a hard invariant. If more guests arrive than there are rooms, the hotel must "walk" someone: pay for a room elsewhere. That cost, set against empty rooms, decides the limit. Physical room numbers are assigned by the property's front desk at check-in.

### Atomic multi-night reservations & deadlock-free date modifications
A 5-night booking must reserve all 5 nights or none. Worse, a guest modifying `[Jun 10, Jun 14)` to `[Jun 12, Jun 16)` must release Jun 10–11 and acquire Jun 14–15 atomically without deadlocking against another guest moving in the opposite direction.
- **New booking conditional update**:
  ```sql
  WITH locked AS (
      SELECT stay_date
      FROM room_type_inventory
      WHERE hotel_id = :hid AND room_type_id = :rtid
        AND stay_date >= :check_in AND stay_date < :check_out
      ORDER BY stay_date ASC
      FOR UPDATE
  )
  UPDATE room_type_inventory i
  SET total_reserved = total_reserved + :rooms, version = version + 1
  FROM locked l
  WHERE i.hotel_id = :hid AND i.room_type_id = :rtid AND i.stay_date = l.stay_date
    AND i.total_reserved + :rooms <= i.total_inventory - i.out_of_order + i.overbook_limit
  RETURNING i.stay_date;
  ```
  If the number of returned rows `< (check_out - check_in)` days, `ROLLBACK` and return `409 Conflict`. Locking via `ORDER BY stay_date ASC` guarantees every transaction acquires row locks in the same canonical chronological order, eliminating circular deadlocks.
- **Modification diff in one sorted lock order**: Compute the union of old and new stay dates, lock all affected rows in `stay_date ASC` order inside one transaction, decrement removed nights (`old \ new`), increment added nights (`new \ old`) checking capacity, and update the `reservations` row. If any added night lacks capacity, `ROLLBACK` so the guest never loses their original booking.

### Search scalability & handling stale availability in a 200:1 read system
Searching "all hotels in Tokyo with a 2-guest room available Oct 10–13 under \$200/night" cannot join 912.5M relational rows on every request.
- **Two-stage search**:
  1. **Candidate filtering (OpenSearch / Elasticsearch)**: Indexes static and semi-static hotel attributes (geo-coordinates, star rating, amenities, cancellation policy) plus a compact rolling availability summary (e.g., bitsets of sold-out dates per room type for the next *90–180 days* and min nightly rate buckets). Returns the top *200* matching `hotel_id`s in < 50 ms.
  2. **Date-range rate & availability assembly (Redis)**: Fetches per-hotel rate & availability hashes (`HGETALL avail:{hotel_id}:{YYYY-MM}`) to compute exact multi-night sums and filter out any night where `total_reserved >= cap`.
- **Eventual consistency by design**: Every DB commit writes an `INVENTORY_CHANGED` row to `outbox_events` → Kafka → Search & Cache Projector, updating Redis in *< 1 s* and OpenSearch in *a few seconds*. If a hotel's last room sells out during that 1-second window, the guest sees it in search but receives a clean `409` on booking—never an unintended double-booking.

### Dynamic pricing, rate quotes, and multi-currency integrity
Hotel prices shift with occupancy, seasonality, and corporate/channel agreements, and guests may browse in USD while the hotel settles in JPY.
- **Immutable signed rate quotes**: When a guest selects a room, `POST /v1/quotes` reads the nightly `rate_cents` and `currency` from the booking DB, calculates taxes/fees using integer minor units (`cents` / `yen`, never binary floats), and returns a `quote_id` valid for *15 minutes* (persisted or HMAC-signed with the hotel's rate version).
- **No silent price changes at checkout**: `POST /v1/reservations` verifies the quote has not expired and matches the requested stay; if the hotel changed its price *after* the quote expired, the API returns `409 PRICE_CHANGED` with the fresh quote so the guest explicitly approves the new total before charging.
- **FX lock**: Store both amounts and the rate used (`total_cents`, `guest_total`, `fx_rate_id`) on the reservation so refunds and accounting ledgers reconcile without floating-point drift.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Guest double-clicks "Book Now" or mobile retries on flaky Wi-Fi | `UNIQUE (hotel_id, guest_id, idem_key)` returns the original reservation and avoids reserving twice or charging twice |
| Payment gateway times out after rooms are reserved | Reservation enters `PAYMENT_UNKNOWN` with rooms still held; reconciler polls PSP by `psp_idem_key` and confirms, or releases rooms on a confirmed decline. "Not found" may mean the charge is still on its way, so it keeps the rooms and asks again |
| Reservation server crashes after reserving rooms, before the payment result is saved | The row stays `PENDING_PAYMENT`; the reconciler also checks rows older than *1 minute*, so rooms are never stuck and never freed by a guess |
| Hotelier reduces `total_inventory` below existing `total_reserved` (e.g., water leak closes 5 rooms) | Record the closed rooms in `out_of_order` (the `CHECK` would reject lowering `total_inventory` below `total_reserved`), which blocks new bookings for those nights, and emit an alert to hotel operations to relocate affected guests |
| OpenSearch or Redis cache falls behind Kafka outbox | Search may show a just-sold-out hotel for a few seconds; authoritative PostgreSQL `CHECK` constraint still rejects overselling with `409` |
| External channel manager (OTA sync) sends duplicate or out-of-order updates | Include monotonic `channel_seq` / `updated_at` per `(hotel_id, room_type_id, stay_date)` and ignore stale updates |
| Booking DB shard primary fails | Synchronous/semi-synchronous standby in another AZ promotes (*< 30 s* failover); other `hotel_id` shards remain unaffected |

---

## 6. Interview Checklist
- [ ] Room-type inventory rows (912.5M), storage (~250 GB with indexes), booking write QPS (~60/s peak), and 200:1 search QPS (~5,800/s peak) arithmetic shown
- [ ] Fungible `(hotel_id, room_type_id, stay_date)` counts avoid room-number fragmentation and support `overbook_limit`
- [ ] Sharding by `hotel_id` keeps multi-night bookings and modifications inside single-shard ACID transactions with `ORDER BY stay_date ASC` lock ordering
- [ ] Two-stage search (OpenSearch + Redis availability cache updated via outbox/Kafka) absorbs 200:1 read traffic while PostgreSQL enforces strict write invariants
- [ ] Idempotent checkout, `PAYMENT_UNKNOWN` reconciliation, and integer minor-unit signed quotes protect money and inventory
