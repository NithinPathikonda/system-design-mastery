# System Design: Event Ticket Booking (Ticketmaster)

## The idea
- **Hard part**: selling 50,000 seats to 500,000 fans arriving at the same second without crashing the database or double-selling a seat.
- **Picture it**: a museum with timed entry and a floor map outside the lobby. The gate admits a small batch each minute with stamped passes; inside, the clerk marks your seats "paying" so no cleaner releases them while your card runs.
- **Key idea**: *edge virtual waiting room* plus *ordered row-locked holds*. Signed `admission_token`s pace *2,000 buyers/s* to PostgreSQL, `ORDER BY seat_id FOR UPDATE` prevents deadlocks, `PAYMENT_PENDING` freezes hold expiry before calling the PSP, and a cached bitset serves seat maps.
- **Why the simple way fails**: letting 500,000 users fetch a *100 KB* seat map directly from the DB dumps 50 GB in seconds and crashes checkout. Without `PAYMENT_PENDING`, an *8-minute* hold expires mid-payment and double-sells the seats.
- **Remember**: "Pace the T=0 burst at the edge, lock seats in `seat_id` order, and freeze expiry in `PAYMENT_PENDING` before calling the PSP."

---

## 1. Requirements & Scope
- **Functional**: browse events and live interactive seat maps; enter a virtual waiting room for high-demand on-sales; select specific seats (up to *6* per order) or request "best available" seats; hold selected seats for a fixed window (*8 minutes*) while paying; confirm booking and issue QR tickets; cancel or refund per event policy.
- **Non-functional**: strong consistency on seat allocation (**zero double-bookings**); eventual consistency (*1–2 s* lag acceptable) on seat-map display; survive *500,000* concurrent waiting-room users for a single stadium on-sale without degrading other events; hold API P99 < 300 ms for admitted buyers; 99.95% checkout availability.
- **Out of scope**: secondary resale marketplace, dynamic pricing ML models, venue physical turnstile hardware.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Hot-event burst | *500,000 concurrent users* for *50,000 seats* | 10:1 demand-to-supply ratio at T=0 |
| Controlled admission rate | *2,000 buyers/s* admitted from waiting room | 50,000 buyers admitted in 25 s |
| Seat-map read traffic | *10,000 active buyers* refreshing every *5 s* | 2,000 req/s per hot event |
| Seat-map egress bandwidth | 2,000 req/s × *100 KB* (*50,000 seats × 2 B state*) | 200 MB/s (~1.6 Gbps, served from edge/cache) |
| Hold write throughput | *20,000 active buyers* clicking hold over *10 s* | 2,000 hold tx/s avg (*10,000/s* initial spike) |
| Annual seat inventory storage | *100,000 events/yr* × *5,000 avg seats* × *150 B* | 75 GB/year |
| Annual order storage | *100M orders/yr* × *500 B/order* | 50 GB/year |

**Reading the numbers**: Total storage (125 GB/year) is modest and fits easily on sharded relational databases. The real challenge is extreme **temporal and key skew**: almost all traffic hits one `event_id` in the first minutes. Decoupling the waiting room (edge), read-heavy seat maps (cache/CDN), and write-critical seat holds (sharded ACID database) keeps each tier within predictable limits.

---

## 3. API Contracts & Data Schema
- `POST /v1/events/{event_id}/queue/join` → `200 {queue_id, position_estimate, poll_after_ms}`
- `GET /v1/events/{event_id}/queue/{queue_id}` → `200 {status: WAITING|ADMITTED, admission_token?}`
- `GET /v1/events/{event_id}/seatmap?version={v}` → `200 {version, seat_states_bitset}` (cacheable at CDN/edge for 1–2 s)
- `POST /v1/events/{event_id}/holds` (requires `X-Admission-Token` and `Idempotency-Key`) `{seat_ids: [101, 102]}` → `201 {hold_id, expires_at, total_cents}` or `409 {unavailable_seat_ids}`
- `POST /v1/orders` (`Idempotency-Key`) `{event_id, hold_id, payment_method_token}` → `200 {order_id, status: CONFIRMED}`, `402` declined, or `202 {order_id, status: PAYMENT_UNKNOWN}` (`event_id` finds the shard)

```sql
-- Sharded by event_id; mega-events can be placed on a dedicated shard/primary
event_seats (
    event_id        BIGINT NOT NULL,
    seat_id         INT NOT NULL,
    section_id      INT NOT NULL,
    price_cents     INT NOT NULL,
    status          TEXT NOT NULL,          -- AVAILABLE | HELD | PAYMENT_PENDING | BOOKED
    hold_id         UUID,
    hold_expires_at TIMESTAMPTZ,
    version         INT NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, seat_id)
);
CREATE INDEX idx_event_seats_expiry
    ON event_seats (event_id, hold_expires_at)
    WHERE status = 'HELD';

holds (
    hold_id         UUID PRIMARY KEY,
    event_id        BIGINT NOT NULL,
    user_id         BIGINT NOT NULL,
    idem_key        TEXT NOT NULL,
    status          TEXT NOT NULL,          -- ACTIVE | PAYMENT_PENDING | CONFIRMED | EXPIRED | RELEASED
    expires_at      TIMESTAMPTZ NOT NULL,
    total_cents     BIGINT NOT NULL,
    UNIQUE (event_id, user_id, idem_key)
);

-- One row per buyer and event. Locking it makes the 6-seat limit hold for parallel requests.
buyer_limits (
    event_id        BIGINT NOT NULL,
    user_id         BIGINT NOT NULL,
    seats_taken     INT NOT NULL DEFAULT 0 CHECK (seats_taken BETWEEN 0 AND 6),
    PRIMARY KEY (event_id, user_id)
);

orders (
    order_id         UUID PRIMARY KEY,
    hold_id          UUID NOT NULL UNIQUE,
    event_id         BIGINT NOT NULL,
    user_id          BIGINT NOT NULL,
    psp_idem_key     TEXT NOT NULL UNIQUE,
    payment_status   TEXT NOT NULL,         -- PENDING | PAID | PAYMENT_UNKNOWN | FAILED | REFUNDED
    total_cents      BIGINT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL
);

outbox_events (
    seq_id           BIGSERIAL PRIMARY KEY,
    event_id         BIGINT NOT NULL,
    payload          JSONB NOT NULL,
    published_at     TIMESTAMPTZ
);
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    User[Fans / Web & Mobile] --> CDN[CDN & Edge Waiting Room]
    CDN -->|waiting room queue| WR[Waiting Room Service + Redis]
    CDN -->|seatmap GET cached 1-2s| MapCache[Seatmap Cache / Projector]
    CDN -->|with signed admission_token| GW[API Gateway & Bot Defense]
    GW --> Book[Booking & Hold Service]
    Book -->|ACID seat hold & order tx| DB[(Sharded Event DB: PostgreSQL)]
    Book -->|charge with psp_idem_key| PSP[Payment Gateway]
    DB -->|CDC / Outbox Relay| Bus[Kafka: seat-state-events]
    Bus --> MapCache
    Bus --> Ticket[Ticket Issuance & Email]
    Reaper[Hold Reaper & Payment Reconciler] -->|release expired holds / poll PSP| DB
    Reaper -->|query unknown tx| PSP
```

### Key flow
```mermaid
sequenceDiagram
    participant U as Buyer
    participant GW as API Gateway
    participant B as Booking Service
    participant DB as Event DB
    participant PSP as Payment Gateway
    participant R as Reconciler
    U->>GW: POST /holds (admission_token, seat_ids, idem_key)
    GW->>GW: verify HMAC signature & expiry
    GW->>B: forward hold request
    B->>DB: BEGIN, lock seats in seat_id order, UPDATE to HELD (8 min TTL)
    DB-->>B: all requested seats updated + outbox row written, COMMIT
    B-->>U: 201 hold_id, expires_at
    U->>B: POST /orders (hold_id, payment_token, idem_key)
    B->>DB: UPDATE hold & seats to PAYMENT_PENDING (freeze expiry)
    B->>PSP: charge(amount, psp_idem_key)
    alt PSP approves
        PSP-->>B: 200 PAID
        B->>DB: UPDATE seats to BOOKED, order to PAID, emit outbox
        B-->>U: 200 CONFIRMED
    else PSP declines
        PSP-->>B: 402 DECLINED
        B->>DB: UPDATE order FAILED, release seats to AVAILABLE
        B-->>U: 402 Payment declined
    else PSP times out
        PSP--xB: timeout, outcome unknown
        B->>DB: UPDATE order PAYMENT_UNKNOWN (keep seats locked)
        B-->>U: 202 Payment pending verification
        R->>PSP: GET /charges?idempotency_key=psp_idem_key
        alt found, paid
            PSP-->>R: PAID
            R->>DB: seats BOOKED, order PAID
        else found, declined
            PSP-->>R: DECLINED
            R->>DB: seats AVAILABLE, order FAILED
        else NOT_FOUND
            PSP-->>R: no such charge yet
            Note over PSP,R: may still arrive, keep seats, ask again
        end
    end
```

**Say while drawing:** The waiting room absorbs the 500k burst at the edge so only paced buyers with a signed `admission_token` reach PostgreSQL. Seat holds lock rows in sorted `seat_id` order to prevent deadlocks, and moving seats to `PAYMENT_PENDING` before calling the PSP stops the hold reaper from releasing seats mid-payment.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Virtual waiting room & cryptographic admission tokens
Letting *500,000* users hit the seat-map and booking database simultaneously causes connection pool exhaustion and lock thrashing before a single ticket is sold.
- **Pre-queue lottery at T=0**: Fans arriving in the *15 minutes* before on-sale join an edge-served waiting room backed by Redis sorted sets. At T=0, pre-queue users receive a randomized sequence number (discouraging bots from refreshing hours early), while latecomers append in FIFO order.
- **Paced admission**: An admission controller advances a `max_admitted_seq` cursor based on active checkout concurrency and DB latency (e.g., *2,000 users/s*, pausing automatically if DB P99 > 200 ms).
- **Stateless verification**: When a user's sequence `<= max_admitted_seq`, the waiting room mints a short-lived HMAC-SHA256 (or Ed25519) signed `admission_token` containing `(event_id, user_id, issued_at, expires_at)`. The API gateway verifies the token signature in memory with zero DB calls; requests without a valid token are rejected with `403` before touching booking instances.

### Atomic multi-seat holds without deadlocks or overselling
A buyer selecting 4 seats together must get all 4 or none, and two buyers clicking overlapping seats (`[101, 102]` and `[102, 101]`) must never deadlock or split ownership.
- **Lock in one fixed order**: Sorting the list in the application is not enough, because an `UPDATE ... WHERE seat_id = ANY(...)` does not promise to lock rows in list order. Lock them first with `ORDER BY ... FOR UPDATE`.
- **Conditional update inside the same transaction**:
  ```sql
  WITH locked AS (
      SELECT seat_id
      FROM event_seats
      WHERE event_id = :event_id AND seat_id = ANY(:seat_ids)
      ORDER BY seat_id
      FOR UPDATE
  )
  UPDATE event_seats s
  SET status = 'HELD', hold_id = :hold_id, hold_expires_at = NOW() + INTERVAL '8 minutes', version = version + 1
  FROM locked l
  WHERE s.event_id = :event_id AND s.seat_id = l.seat_id
    AND (s.status = 'AVAILABLE' OR (s.status = 'HELD' AND s.hold_expires_at < NOW()))
  RETURNING s.seat_id;
  ```
- **All-or-nothing check**: If the returned row count is less than the number of requested seats, immediately `ROLLBACK` and return `409 Conflict` listing the seats already taken. Because `WHERE ... OR (status = 'HELD' AND hold_expires_at < NOW())` reclaims expired holds lazily on read/write, seat availability never depends solely on a background sweeper running on time.
- **Best-available mode**: For general-admission or auto-assigned seats, use `SELECT seat_id FROM event_seats WHERE event_id = :e AND section_id = :sec AND (status = 'AVAILABLE' OR (status = 'HELD' AND hold_expires_at < NOW())) ORDER BY seat_id LIMIT :qty FOR UPDATE SKIP LOCKED` so concurrent buyers skip contended rows instead of blocking behind each other. This does **not** promise seats next to each other. For that, pick a free block from the seat map (same row, neighbouring positions), then hold exactly those seats with the query above and try the next block on a conflict.

### Payment timeout, `PAYMENT_UNKNOWN`, and hold-expiry race
Two classic production bugs happen during checkout: (1) a user clicks Pay at 7:59, the hold expires at 8:00 while the PSP is processing, another user buys the same seats, and the first user gets charged with no tickets; (2) the PSP call times out and the server assumes failure and releases the seats even though the PSP actually captured the card.
- **Freeze expiry before external I/O**: Inside a short DB transaction *before* calling the PSP, verify `hold.status = 'ACTIVE' AND hold.expires_at > NOW()`, transition both `holds` and `event_seats` (`WHERE hold_id = :hold_id`, and every seat must still match) to `PAYMENT_PENDING`, and persist `orders` with a deterministic `psp_idem_key`. Never hold the DB transaction open during the network call to the PSP.
- **Reconcile timeouts instead of guessing**: Because the seats are in `PAYMENT_PENDING`, neither the lazy expiry predicate nor the background reaper can reclaim them. If the PSP returns a network timeout or `5xx`, mark the order `PAYMENT_UNKNOWN` and return `202 Accepted`. A background reconciler polls the PSP's idempotency lookup endpoint (with exponential backoff up to *5 minutes*) and also listens for PSP webhooks to converge the order to `PAID` (`BOOKED`) or `FAILED` (`AVAILABLE`). If there is still no answer, alert a person and keep the seats.
- **"Not found" is not "not paid"**: the first request may still be on its way. Release the seats only after the PSP confirms a decline, or confirms that the charge was cancelled and can no longer succeed.
- **A crash between the two steps**: if the server dies after writing `PAYMENT_PENDING` and before the PSP answers, no timeout is ever recorded. So the reconciler also picks up orders that stay `PENDING` for more than *1 minute*.

### Read-heavy seat-map freshness & hot-event isolation
Querying `event_seats` directly for every map render would drown the transactional primary under *2,000+ req/s* of full-venue scans.
- **CQRS seat-map projector**: Every hold, confirmation, release, or expiry writes a compact row to `outbox_events` in the same DB transaction. An outbox relay publishes changes to Kafka, and a Seatmap Projector updates a pre-serialized compact bitset/byte-array (*50,000 seats × 2 B = 100 KB*) in Redis and invalidates/refreshes CDN edge snapshots every *1–2 seconds*.
- **Accept bounded read staleness**: Showing a seat as green for 1 second after someone else grabbed it is harmless—the buyer gets a clean `409 Conflict` on hold and picks another seat. Strong consistency is enforced only on the write path (`event_seats` primary).
- **Hot-event sharding (noisy-neighbor isolation)**: Standard events hash-shard across shared PostgreSQL clusters by `event_id`. Known high-demand events (stadium tours) are pre-provisioned onto dedicated database shards (routing table `event_id -> shard_dsn`) so a 500k-user flash sale cannot add tail latency to unrelated local theater bookings.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Waiting room Redis node fails | Replicate waiting-room queue across availability zones with Redis Sentinel/Cluster; if queue state is lost, fall back to edge token-bucket rate limiting so the booking DB stays protected |
| Hold reaper stops running | Booking path stays correct because the conditional `UPDATE` checks `status = 'HELD' AND hold_expires_at < NOW()` lazily; only the cached seat map appears fuller until the reaper restarts and emits release events |
| Payment gateway times out after charging card | Seats remain protected in `PAYMENT_PENDING` and order enters `PAYMENT_UNKNOWN`; reconciler queries PSP by `psp_idem_key` and finalizes `BOOKED` without double-selling |
| Duplicate `POST /holds` or `POST /orders` retry | `UNIQUE (event_id, user_id, idem_key)` and `UNIQUE (hold_id)` return the existing hold/order instead of locking double seats or double-charging |
| Seatmap projector lags behind primary DB | Buyers see slightly stale green seats and receive `409 Conflict` when attempting to hold; primary DB still enforces zero double-bookings |
| Bot farm floods waiting room and holds | Edge WAF + device/account rate limits + per-user ticket cap (*max 6 seats per `event_id, user_id`*) enforced by locking the `buyer_limits` row in the hold transaction, and given back on release |
| Booking server crashes during payment | Order stays `PENDING` with seats protected; the reconciler finds it by age and asks the PSP |

---

## 6. Interview Checklist
- [ ] Waiting-room demand ratio, admission rate, seat-map egress bandwidth, and annual storage arithmetic shown
- [ ] Virtual waiting room with signed `admission_token` protects the booking DB from the T=0 thundering herd
- [ ] Row locks in `seat_id` order + atomic conditional `UPDATE` + rollback on partial match prevent deadlocks and double-bookings
- [ ] `PAYMENT_PENDING` state freezes hold expiry before calling the PSP; `PAYMENT_UNKNOWN` reconciles timeouts safely
- [ ] Transactional outbox feeds cached seat-map snapshots (*1–2 s* stale OK) to keep read traffic off the primary DB
- [ ] Dedicated shard routing isolates mega-events from ordinary events
