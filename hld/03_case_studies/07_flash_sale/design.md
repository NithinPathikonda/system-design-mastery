# System Design: Flash Sale (limited stock, huge demand)

## The idea
- **Hard part**: refusing 99% of a huge crowd cheaply, and never selling more than the stock.
- **Picture it**: a shop with 100 cheap televisions. Staff walk along the queue outside and hand out 100 vouchers. Everybody after that is sent home from the street and never reaches the till. The till still checks the stock list before it reserves a television.
- **Key idea**: drop traffic in layers (*CDN, rate limit, waiting room*), claim a unit with one *atomic* step in Redis, and let a *conditional update* in the database have the last word.
- **Why the simple way fails**: sending everybody to the database. If one stock row can take *1,000 updates per second*, answering all 1M requests takes 1,000 seconds, about 17 minutes, although only 10,000 of them can win. Reading the stock first and lowering it in a second step is worse: two buyers can both see "1 left".
- **Remember**: "Say no early and cheaply, claim atomically in Redis, and let the database make overselling impossible."

---

## 1. Requirements & Scope
- **Functional**: sell a limited quantity from a fixed start time; one unit per user; hold the item while the user pays; release it if payment fails.
- **Non-functional**: **never oversell**; the rest of the shop keeps working; fair enough admission; a clear answer within a few seconds.
- **Out of scope**: the payment system itself, recommendations.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Stock | *given* | 10,000 units |
| Demand | *1M users* in *3 s* | ~330,000 requests/s; plan for *500,000* |
| Winners | 10,000 of 1M | 1% succeed, 99% must be refused cheaply |
| Orders to process | 10,000 over *1 minute* | ~170/s |

**Reading the numbers**: almost all traffic is "sold out". Reject it as early and cheaply as possible, so only about the number of real buyers reaches the database.

---

## 3. API Contracts & Data Schema
- `GET /v1/sales/{id}` (cached at the edge)
- `POST /v1/sales/{id}/claim` + admission token → `202 {reservation_id}` (being confirmed) or `409 sold_out`
- `GET /v1/reservations/{id}` → `pending`, `held` with `expires_at`, or `sold_out`
- `POST /v1/reservations/{id}/pay`

```sql
sale_stock(sale_id PK, remaining INT CHECK (remaining >= 0))
reservations(reservation_id PK, sale_id, user_id, status, expires_at)
CREATE UNIQUE INDEX one_live_reservation ON reservations (sale_id, user_id)
    WHERE status IN ('HELD', 'PAID');   -- an expired hold does not block a new try
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[Users] --> CDN[CDN: static page and countdown]
    U --> WR[Waiting room: issues tokens]
    WR --> API[Claim service]
    API --> R[(Redis: stock and buyers)]
    API --> Q[Reservation events] --> W[Order workers] --> DB[(Orders and stock)]
    W --> Pay[Payment]
    Sweep[Expiry job] --> DB
    Sweep --> R
```

### Key flow
```mermaid
sequenceDiagram
    actor U as User
    participant WR as Waiting room
    participant API as Claim service
    participant R as Redis (stock + buyers)
    participant W as Queue + order workers
    participant DB as Orders and stock DB
    U->>WR: wait for a turn
    WR-->>U: signed, short-lived admission token
    U->>API: POST /v1/sales/{id}/claim + token
    API->>R: one Lua script: check buyer, check stock, decrement, add buyer
    alt sold out or already claimed
        R-->>API: 0 or -1
        API-->>U: 409
    else unit claimed
        R-->>API: 1
        API->>W: publish reservation event
        break publish still fails after retries
            API->>R: undo: return the unit, remove the buyer
            API-->>U: error, try again
        end
        API-->>U: 202 reservation_id (being confirmed, not promised)
        W->>DB: one transaction: take 1 from remaining if above 0 + insert HELD
        U->>API: GET /v1/reservations/{id}
        API-->>U: held with expires_at, or sold_out
        Note over U,DB: pay only after held. Expiry job: HELD to EXPIRED, unit back to the DB, then Redis
    end
```

**Say while drawing:** The waiting room absorbs the spike and one Lua script makes the claim atomic. Redis is only the gate: the database decides who holds a unit, so the claim returns `202`, not a promise.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Shed load in layers
1. Static page and countdown from the CDN.
2. Bot checks and per-user rate limits.
3. A waiting room admits users in batches with a signed, short-lived token.
4. Once stock is gone, the edge answers "sold out".

### Atomic claim
```lua
-- KEYS[1]=sale:{42}:stock  KEYS[2]=sale:{42}:buyers  ARGV[1]=user_id
if redis.call('SISMEMBER', KEYS[2], ARGV[1]) == 1 then return -1 end   -- already has one
if tonumber(redis.call('GET', KEYS[1]) or '0') <= 0 then return 0 end  -- sold out
redis.call('DECR', KEYS[1])
redis.call('SADD', KEYS[2], ARGV[1])
return 1
```
Checking and decrementing in two separate calls would let two users take the last unit.

In Redis Cluster a script's keys must be in the same hash slot, or it fails with `CROSSSLOT`. The shared **hash tag** `{42}` guarantees that.

### Redis is the gate, the database is the truth
Redis copies to replicas asynchronously, so a failover can forget recent claims and admit extra users. The database prevents overselling:
```sql
UPDATE sale_stock SET remaining = remaining - 1 WHERE sale_id = :s AND remaining > 0;
```
Run it in the same transaction that inserts the reservation. Zero rows changed means sold out.

Because a worker does this later, the claim call must not promise a hold. It returns `202`, and the client can pay only after the status is `held`. Otherwise a user could try to pay before the row exists, or be told "yes" and then "no" after a failover.

If even the admitted rate is too high for one row, split stock into several rows (for example 10 buckets of 1,000) and check the others when one is empty. In Redis Cluster, give each bucket its own hash tag so buckets spread across shards.

### Reservations and payment
A claim holds the unit for *10 minutes*. Move from `HELD` to `PAID` or `EXPIRED` with a conditional update, so only one wins. An expired hold returns the unit in the database first, then in Redis, and removes the user from the buyer set. A payment that arrives after expiry is refunded.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Publish to the queue fails after the claim | Retry; if it still fails, undo the claim. A reconciliation job compares Redis, reservations and stock |
| Redis down | Stop admitting. Do not send 500,000/s to the database |
| Workers slow | Queue grows; show "processing" and poll |
| Payment provider down | Extend holds or end them clearly |
| User clicks many times | Unique `(sale_id, user_id)` and the buyer set |

---

## 6. Interview Checklist
- [ ] Most traffic rejected before the database
- [ ] Claim is atomic
- [ ] Database constraint stops overselling even if Redis is wrong
- [ ] Expiry and late payment handled
- [ ] Sale traffic isolated from the rest of the shop
