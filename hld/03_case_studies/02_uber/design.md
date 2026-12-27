# System Design: Ride Sharing (Uber / Lyft)

## The idea
- **Hard part**: taking 250,000 location updates per second, and still never giving one driver to two riders.
- **Picture it**: a city map cut into small areas, with a pin for every driver. To find a car, you look only at your own area and the ones around it. A lost pin hardly matters, because the driver reports again in four seconds. A trip is written in ink in a book.
- **Key idea**: keep current locations in memory in a *geo index* of cells. Keep trips in a database, and claim a driver with a *conditional update* that works only while the driver is still available.
- **Why the simple way fails**: writing every location to the trip database means 250,000 writes per second, about 1,000 times more than the 230 trips per second it is really there for. And if two requests both read "available" before either one writes, one driver gets two trips.
- **Remember**: "Locations live in memory because they may be lost, trips live in a database because they may not, and one atomic update claims the driver."

---

## 1. Requirements & Scope
- **Functional**: drivers share their location; riders see nearby cars, request a ride and get matched; trip status updates live; fare at the end.
- **Non-functional**: match offered within a few seconds; a driver is never assigned to two trips; location data may be a few seconds old; 99.99% for matching.
- **Out of scope**: maps and routing engine (treat ETA as a service), payments ([see the payment design](../06_payment_gateway/design.md)).

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Location updates | *1M active drivers* ÷ *4 s* | 250,000 writes/s |
| Live location memory | 1M × *100 B* | ~100 MB (a few times more with index overhead) |
| Trips | *20M/day* ÷ 86,400, peak ×5 | ~230/s avg, ~1,200/s peak |
| Trip records | 20M × *1 KB* | ~20 GB/day, ~7 TB/year |

**Reading the numbers**: the hard part is the **write rate of locations**, not their size. Current location belongs in memory and can be lost, because the next update arrives in seconds. Trips are modest in volume but must never be lost.

---

## 3. API Contracts & Data Schema
- Driver app → WebSocket: `{lat, lon, heading, status, sent_at}`
- `POST /v1/rides` `{pickup, dropoff}` + `Idempotency-Key` → `202 {ride_id}`
- Server → rider and driver: `ride.offered`, `ride.accepted`, `ride.status_changed`
- `POST /v1/rides/{id}/accept` (driver)

```sql
trips(trip_id PK, rider_id, driver_id, status, version, pickup, dropoff, fare_minor, currency, created_at)
driver_state(driver_id PK, status, current_trip_id, offer_expires_at)   -- guard against double booking
-- in memory: cell_id -> set of driver_ids;  driver_id -> (lat, lon, updated_at)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    D[Driver app] -->|WebSocket| GW[Connection gateway]
    GW --> Loc[Location service]
    Loc --> Geo[(In-memory geo index, per city)]
    Loc --> Log[Event log] --> Hist[(Location history)]
    R[Rider app] --> API[Ride API]
    API --> Trips[(Trip database)]
    API --> M[Matching service]
    M --> Geo
    M --> ETA[ETA service]
    M --> State[(Driver state)]
    M -->|offer| GW
```

### Key flow
```mermaid
sequenceDiagram
    actor R as Rider app
    participant API as Ride API + Trips DB
    participant M as Matching service
    participant Geo as Geo index + ETA service
    participant S as Driver state
    actor D as Driver app (via gateway)
    R->>API: POST /v1/rides (Idempotency-Key)
    API-->>R: 202 ride_id
    API->>M: find a driver
    M->>Geo: nearby drivers, ranked by ETA
    alt ETA service slow
        Geo--xM: timeout, rank by straight-line distance
    else ETA ready
        Geo-->>M: ranked candidates
    end
    M->>S: claim: AVAILABLE to OFFERED (0 rows = try next driver)
    M->>D: ride.offered over WebSocket
    alt driver accepts in time
        D->>API: POST /v1/rides/{id}/accept
        API->>S: OFFERED to ON_TRIP, only if still offered this trip
        API-->>R: ride.accepted
    else driver declines or the offer expires
        M->>S: OFFERED to AVAILABLE, only if still offered this trip
        Note over M: offer the next ranked driver
    end
```

**Say while drawing:** Claim, accept and release are all conditional updates, so a driver holds one offer at a time. If a driver accepts just as the timer fires, only one of the two updates changes the row.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Finding nearby drivers
An ordinary index on latitude and longitude searches one dimension at a time. Instead map each point to a **cell** and look up cells.
| Index | Note |
| :--- | :--- |
| Geohash | String prefixes; close points can have different prefixes at cell edges |
| Quadtree | Splits busy areas more; the tree changes as drivers move |
| H3 | Hexagons; neighbours are at a similar distance from the centre |

With H3, resolution 8 cells average about 0.74 km². Search the pickup cell and then growing rings of neighbours until there are enough candidates. Never search one cell only: the closest car may be just across the edge. Redis `GEOSEARCH` is a simpler alternative that returns points within a radius.

A driver update moves the id between cell sets only when the cell changes. Expire drivers whose last update is old.

### Matching without double booking
Straight-line distance misleads (rivers, one-way streets), so take the nearest ~20 candidates and rank by estimated arrival time. Then **claim** the driver atomically:
```sql
-- claim: 1 row means we got them
UPDATE driver_state SET status='OFFERED', current_trip_id=:trip, offer_expires_at=:deadline
WHERE driver_id=:d AND status='AVAILABLE';
-- accept
UPDATE driver_state SET status='ON_TRIP', offer_expires_at=NULL
WHERE driver_id=:d AND status='OFFERED' AND current_trip_id=:trip;
-- decline or timeout
UPDATE driver_state SET status='AVAILABLE', current_trip_id=NULL, offer_expires_at=NULL
WHERE driver_id=:d AND status='OFFERED' AND current_trip_id=:trip;
```
Accept and release both require `status='OFFERED'`, so when a driver accepts just as the timer fires, only one of the two changes a row. Without that check, the timeout could free a driver who has already accepted. A sweeper releases offers past `offer_expires_at`, which covers a crash after the claim. Offering to several drivers at once is faster but needs one winner and a clear "too late" message to the others.

### Trip as a state machine
`REQUESTED → OFFERED → ACCEPTED → ARRIVED → IN_PROGRESS → COMPLETED`, with `CANCELLED` allowed from defined states. Each change checks the current `version`, so a late or repeated message cannot move a trip backwards.

### Sharding by place
A ride is local, so partition by city or region. Trips near a border need the neighbouring cells, possibly on another shard; query both.

### Surge pricing
Per cell and per minute, compare open requests with available drivers, smooth the result, and limit how fast the price changes. Store the multiplier shown to the rider with the request, so the price does not change after they accept.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Geo index node lost | Rebuild within seconds from new driver updates |
| Driver loses network | Keep the trip; the app re-sends state on reconnect |
| Matching service restarts | Trip state is in the database; a sweeper re-queues stuck requests |
| ETA service slow | Rank by straight-line distance for now |
| Rider taps twice | Idempotency key returns the same ride |

---

## 6. Interview Checklist
- [ ] Location write rate identified as the main load
- [ ] Neighbouring cells searched, not just one
- [ ] Atomic driver claim prevents double booking
- [ ] Trip state protected against late messages
- [ ] Partitioned by geography, including the border case
