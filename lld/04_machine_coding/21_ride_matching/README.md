# Machine Coding: Ride Matching & Dispatch System (Uber / Lyft)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Register drivers with vehicle types (`SEDAN`, `SUV`, `AUTO`), ratings, and live `(x, y)` coordinates indexed in a 2D spatial grid.
- Request a ride with pickup/dropoff locations, vehicle type, and integer minor-unit fare estimate computed by a pluggable `PricingStrategy`.
- Offer rides to nearby available drivers chosen by a pluggable `MatchingStrategy` with bounded offer TTL (`offer_ttl_s`).
- Enforce strict state transitions on both drivers (`OFFLINE`, `AVAILABLE`, `OFFERED`, `ON_TRIP`) and rides (`SEARCHING`, `OFFERED`, `ACCEPTED`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`).
- Handle offer accept, offer decline, offer expiry (both lazy and explicit), ride start, ride completion with fare charging, and cancellation.
- Support idempotent ride creation via `idempotency_key` and fault-isolated lifecycle listeners.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero double-booking under concurrency**: claiming a driver, accepting an offer, and releasing an expired/declined offer all require compound state guards (`driver.status is OFFERED AND driver.current_ride_id == ride_id`) inside a single locked step. A late offer timeout must never release a driver who already transitioned to `ON_TRIP`.
- **No user or external code under lock**: `MatchingStrategy`, `PricingStrategy`, `PaymentGateway`, and `RideListener` callbacks run strictly outside the dispatch lock.
- **Ambiguous fare payment handling**: if charging the rider at `complete_ride()` times out, the ride records `PaymentState.UNKNOWN` (preventing blind double-charges) while still releasing the driver cleanly back to `AVAILABLE`.
- **Clean recovery after timeout**: an expired driver offer or a timed-out matching strategy leaves both the driver and the dispatch engine completely healthy for future rides.

---

## 3. Recommended Design Patterns
- **State Machine (Dual Entity)**: coordinated state transitions across `Ride` and `Driver` guarded atomically under one lock.
- **Strategy Pattern**: pluggable `MatchingStrategy` (distance + rating) and `PricingStrategy` (base + distance + surge in integer minor units).
- **Spatial Grid Index**: partitions 2D space into fixed-size cells to narrow candidate drivers before scoring.
- **Observer Pattern**: decoupled push-notification/metrics listeners invoked lock-free with exception isolation.

---

## 4. Edge Cases to Cover
- Accept-vs-timeout race: if a driver accepts an offer and an expiry check runs right after, it sees `driver.status is ON_TRIP` (not `OFFERED`) and does nothing—preventing a second ride from double-booking the driver.
- Expired offer cannot be accepted (`OfferExpiredError`), and automatically releases the driver so another ride can immediately match with them.
- 30 concurrent ride requests competing for 1 nearby driver: exactly 1 gets the offer.
- Retrying `request_ride(..., idempotency_key="r-1")` returns the same `Ride` without creating duplicate trips; reusing `"r-1"` with different pickup/dropoff raises `IdempotencyConflictError`.
- `MatchingStrategy` raising `TimeoutError` runs outside the lock and leaves the ride and driver pool healthy.
- Fare charge timing out at `complete_ride()` raises `FarePaymentUnknownError`, marks `PaymentState.UNKNOWN`, still frees the driver to accept new rides, and refuses blind double-charging on retry.
- An `UNKNOWN` fare is settled with `reconcile_fare()`; a declined one can be charged again with `retry_fare()`.
- Crashing notification listener does not fail ride creation, acceptance, or completion.

---

## 5. Follow-Up Interview Questions
1. **Why must offer release check `status == OFFERED AND current_ride_id == ride_id` instead of only `current_ride_id == ride_id`?**
   If a driver accepts right as the offer timer expires, `current_ride_id` is still `ride_id` while `status` is now `ON_TRIP`. Omitting the `status == OFFERED` check would reset an `ON_TRIP` driver back to `AVAILABLE`, causing immediate double booking.
2. **Why run `MatchingStrategy` outside the lock instead of inside?**
   Production dispatch ranks candidates by road-network ETA and driver acceptance probability, which can call external services. Running ranking outside the lock prevents blocking all location updates and dispatch calls, while re-validating `AVAILABLE` under the lock preserves strict mutual exclusion.
3. **Why use a spatial grid (or H3 / Geohash) instead of scanning all drivers?**
   Scanning `N` drivers on every request is `O(N)`. Indexing drivers by grid cell restricts candidate lookup to the pickup cell and its surrounding rings (`O(k)` for local density), dramatically reducing CPU and lock hold time.
4. **How does `complete_ride()` handle a payment gateway timeout without trapping the driver?**
   The physical trip already finished, so the driver is freed to `AVAILABLE` at the dropoff location while the ride transitions to `COMPLETED` with `PaymentState.UNKNOWN`. A background reconciliation job settles the payment asynchronously without blocking the driver's next trip or double-charging the rider.

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/21_ride_matching/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class RideMatchingService {
        +register_driver(driver_id, name, vehicle_type, location, rating)
        +request_ride(rider_id, pickup, dropoff, vehicle_type) Ride
        +offer_to_driver(ride_id, exclude_driver_ids) Ride
        +accept_offer(ride_id, driver_id) Ride
        +release_offer(ride_id, driver_id) Ride
        +start_ride(ride_id, driver_id) Ride
        +complete_ride(ride_id, driver_id) Ride
        +reconcile_fare(ride_id, actually_paid, tx_id) Ride
        +retry_fare(ride_id) Ride
        +cancel_ride(ride_id) Ride
    }
    class MatchingStrategy {
        <<interface>>
        +rank_and_pick(pickup, candidates) DriverSnapshot
    }
    class NearestHighestRatedStrategy {
        +rank_and_pick(pickup, candidates) DriverSnapshot
    }
    class PricingStrategy {
        <<interface>>
        +estimate_minor(pickup, dropoff, vehicle_type, surge_numerator) int
    }
    class DistancePricingStrategy {
        +estimate_minor(pickup, dropoff, vehicle_type, surge_numerator) int
    }
    class FarePaymentGateway {
        <<interface>>
        +charge(ride_id, rider_id, amount_minor) ChargeResult
    }
    class _SpatialGrid {
        +upsert(driver_id, loc)
        +nearby_driver_ids(loc, max_radius) set
    }
    class _DriverState {
        +DriverStatus status
        +float offer_expires_at
    }
    class _RideState {
        +RideState state
        +PaymentState payment_state
    }
    RideMatchingService --> MatchingStrategy
    MatchingStrategy <|.. NearestHighestRatedStrategy
    RideMatchingService --> PricingStrategy
    PricingStrategy <|.. DistancePricingStrategy
    RideMatchingService --> FarePaymentGateway
    RideMatchingService *-- _SpatialGrid
    RideMatchingService "1" *-- "many" _DriverState
    RideMatchingService "1" *-- "many" _RideState
```

### States of a ride
```mermaid
stateDiagram-v2
    [*] --> SEARCHING: request_ride()
    SEARCHING --> OFFERED: offer_to_driver()
    OFFERED --> SEARCHING: release_offer() or the offer expires
    OFFERED --> ACCEPTED: accept_offer() in time
    ACCEPTED --> IN_PROGRESS: start_ride()
    IN_PROGRESS --> COMPLETED: complete_ride()
    SEARCHING --> CANCELLED: cancel_ride()
    OFFERED --> CANCELLED: cancel_ride()
    ACCEPTED --> CANCELLED: cancel_ride()
    COMPLETED --> [*]
    CANCELLED --> [*]
```

### States of the fare
```mermaid
stateDiagram-v2
    [*] --> UNPAID
    UNPAID --> CHARGING: complete_ride()
    UNPAID --> PAID: complete_ride() without a payment gateway
    CHARGING --> PAID: charged
    CHARGING --> DECLINED: declined
    CHARGING --> UNKNOWN: no clear answer
    UNKNOWN --> PAID: found paid
    UNKNOWN --> DECLINED: found unpaid
    DECLINED --> CHARGING: retry_fare()
```

**Say while drawing:** `reconcile_fare` settles an unknown fare. A completed trip and a paid trip are two different things, so they are two state machines. The driver is free as soon as the trip ends.
