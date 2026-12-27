# Machine Coding: Hotel Booking System
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: preventing two guests from booking overlapping nights for the same room when a hold can expire mid-payment or a payment gateway can time out.
- **Picture it**: a small inn's reservation book with one page per room. A guest pencils in a 3-night hold while paying at the desk; if their card times out, those nights stay penciled until the bank confirms.
- **Key idea**: represent stays as *half-open date ranges* `[check_in, check_out)`, freeze expiry via `HELD -> PAYING` before calling the payment gateway outside the lock, and hold dates in `PAYMENT_UNKNOWN` until reconciled.
- **Why the simple way fails**: freeing a room after a 5-second payment timeout lets guest B book Friday–Sunday while guest A's first 400-dollar charge actually settles, double-booking the room.
- **Remember**: "Use half-open stay intervals, freeze TTL with a `PAYING` state before charging outside the lock, and block rooms during `PAYMENT_UNKNOWN`."

---

## 1. Functional Requirements (FR)
- Register rooms by floor, `RoomType` (`STANDARD`, `DELUXE`, `SUITE`), and base nightly rate in integer minor units.
- Search available rooms for a half-open stay `[check_in, check_out)` where back-to-back stays (`check_out == next.check_in`) are allowed.
- Hold a room (either by `RoomType` or explicit `room_id`) with a temporary TTL and optional `idempotency_key`, then confirm via an external `PaymentGateway`.
- Support check-in (`CONFIRMED -> CHECKED_IN`, only during the stay and once the room is empty), check-out (`CHECKED_IN -> CHECKED_OUT`), and cancellation with a tiered refund policy (`CancellationPolicy`).
- Reconcile timed-out payments (`PAYMENT_UNKNOWN -> CONFIRMED | RELEASED`) and retry failed/timed-out refunds (`REFUND_PENDING -> CANCELLED`).

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero double-booking**: two guests racing for the last room over overlapping dates result in exactly one hold/confirmation.
- **No locks across slow or caller code**: `PricingStrategy`, `CancellationPolicy`, `PaymentGateway`, and `ReservationListener`s all run strictly outside `self._lock`.
- **Ambiguous failures handled safely**: a payment timeout never releases room nights blindly (`PAYMENT_UNKNOWN`), and a refund failure never marks a booking silently refunded (`REFUND_PENDING`).
- **Lazy hold expiry**: expired holds release room dates on read/booking without requiring a background sweeper thread.
- **Integer money**: all nightly rates, quotes, and refunds use integer minor units (`int`), rejecting `bool` and non-positive values.

---

## 3. Recommended Design Patterns
- **Strategy**: `PricingStrategy` (`StandardRatePricing`, `WeekendPremiumPricing`) and `CancellationPolicy` (`TieredCancellationPolicy`) injected via protocols.
- **State Machine**: explicit `ReservationState` transitions with guarded terminal/in-flight states (`PAYING`, `PAYMENT_UNKNOWN`, `CANCELLING`, `REFUND_PENDING`).
- **Optimistic Re-validation**: price a candidate room outside the lock, then re-verify availability under lock before committing the hold.
- **Observer**: fault-isolated lifecycle listeners notified outside locks.

---

## 4. Edge Cases to Cover
1. Back-to-back reservations `[July 3, July 5)` and `[July 5, July 7)` on the same room must both succeed.
2. Confirming a hold after `hold_s` must transition it to `RELEASED` and raise `HoldExpiredError`.
3. Payment decline releases room nights and frees the `idempotency_key`; payment timeout keeps nights blocked in `PAYMENT_UNKNOWN`.
4. Confirming an already `CONFIRMED` reservation or replaying `reconcile_payment()` with the same settled outcome is idempotent and never double-charges.
5. Refund timeout moves the reservation to `REFUND_PENDING` (not `CANCELLED`) so `retry_refund()` can complete it safely.
6. A broken listener or invalid inputs (`check_out <= check_in`, `bool`, `NaN` hold TTL) must never corrupt state.
7. A guest who arrives early, or while the previous guest is still in the room, cannot check in yet.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `DateRange` (`[check_in, check_out)`), `Room`, `ReservationState` | Ask: can a guest check in on the same morning another checks out? |
| 10–25 | `available_rooms()` and `hold_room()` with lazy TTL expiry | Quote `PricingStrategy` outside lock, then re-verify room free under lock |
| 25–40 | `confirm()` (`HELD -> PAYING -> CONFIRMED`) and `reconcile_payment()` | Freeze expiry during payment and keep dates blocked on timeout |
| 40–50 | `check_in()`, `check_out()`, `cancel()`, `retry_refund()` | Compute `CancellationPolicy` and call `refund()` outside lock |
| 50–60 | Idempotency keys, fault-isolated listeners, concurrency tests | Test racing holds, expired holds, and payment timeouts |

| Operation | Cost | Why |
|---|---|---|
| `available_rooms()` | O(R log R + B) | Sorts all `R` room IDs and scans historical bookings `B` across matching rooms for overlap |
| `hold_room()` | O(R log R + B + N + listeners) per attempt | When auto-picking a room, sorts `R` rooms and scans bookings `B`; `WeekendPremiumPricing` loops over `N` stay nights; with explicit `room_id`, `O(B_r + N + listeners)` |
| `confirm()`, `reconcile_payment()`, `check_out()`, `cancel()`, `retry_refund()` | O(1 + listeners) | Direct reservation lookup plus external policy/gateway calls and listener dispatch outside lock |
| `check_in()` | O(B_r + listeners) | Scans room `r`'s booking list to ensure no other stay is currently `CHECKED_IN` |
| Memory | O(R + B + listeners) | Reservations, per-room booking histories, and idempotency keys stay in memory |

---

## 6. Follow-Up Interview Questions
1. **Why use half-open intervals `[check_in, check_out)` instead of storing every calendar night separately in memory?**
   Half-open intervals represent any stay in O(1) space and make overlap checks a single comparison (`a.check_in < b.check_out and b.check_in < a.check_out`), so checkout morning never conflicts with the next guest's check-in. In a SQL database, you still often materialize one row per `(room_id, night_date)` with a `UNIQUE` constraint or use a PostgreSQL `EXCLUDE USING gist (room_id WITH =, daterange(check_in, check_out) WITH &&)` constraint (this needs the `btree_gist` extension) so the database enforces non-overlap across servers.
2. **Why transition `HELD -> PAYING` before releasing the lock to charge the gateway?**
   Without `PAYING`, a second thread calling `confirm()` could charge the guest twice, or the hold's TTL could expire mid-payment so another guest books the room while the first guest's card is being charged. `PAYING` blocks both expiry and concurrent confirmation while letting other guests book other rooms without waiting on the lock.
3. **Why not free the room immediately when `PaymentGateway.charge()` times out?**
   A network timeout is ambiguous: the bank may have already debited the guest's card. Freeing the room could double-book it before the bank webhook confirms the charge. Keeping the dates blocked in `PAYMENT_UNKNOWN` until `reconcile_payment()` runs guarantees no double-booking and no duplicate charge.
4. **How would you handle overbooking (intentionally selling 105% of `STANDARD` rooms) in this design?**
   Decouple `RoomType` inventory holds from physical `room_id` assignment: track reserved counts per `(room_type, night_date)` up to `floor(total_rooms * overbook_factor)` during `hold_room()` and `confirm()`, and assign a concrete `room_id` at `check_in()` (with an upgrade fallback to `DELUXE` when standard rooms are full).

---

## 7. Practise, Then Compare
Try implementing the service yourself first, then compare with [solution.py](./solution.py).

```bash
python3 lld/04_machine_coding/26_hotel_booking/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class HotelBookingService {
        +add_room(room)
        +available_rooms(stay, room_type) list
        +hold_room(guest_id, room_type, stay, room_id, idempotency_key) Reservation
        +confirm(reservation_id) Reservation
        +reconcile_payment(reservation_id, actually_paid, tx_id) Reservation
        +check_in(reservation_id) Reservation
        +check_out(reservation_id) Reservation
        +cancel(reservation_id) Reservation
        +retry_refund(reservation_id) Reservation
    }
    class PricingStrategy {
        <<interface>>
        +quote_minor(room, stay) int
    }
    class StandardRatePricing {
        +quote_minor(room, stay) int
    }
    class WeekendPremiumPricing {
        +quote_minor(room, stay) int
    }
    class CancellationPolicy {
        <<interface>>
        +refund_amount_minor(reservation, cancelled_on) int
    }
    class TieredCancellationPolicy {
        +refund_amount_minor(reservation, cancelled_on) int
    }
    class PaymentGateway {
        <<interface>>
        +charge(reservation_id, guest_id, amount_minor) PaymentResult
        +refund(tx_id, amount_minor) bool
    }
    class Room {
        +str room_id
        +int floor
        +RoomType room_type
        +int base_rate_minor
    }
    class DateRange {
        +date check_in
        +date check_out
        +overlaps(other) bool
    }
    class _ReservationRecord {
        +str reservation_id
        +int total_minor
        +float expires_at
        +ReservationState state
        +snapshot() Reservation
    }
    HotelBookingService "1" *-- "many" Room
    HotelBookingService "1" *-- "many" _ReservationRecord
    HotelBookingService --> PricingStrategy
    HotelBookingService --> CancellationPolicy
    HotelBookingService --> PaymentGateway
    PricingStrategy <|.. StandardRatePricing
    PricingStrategy <|.. WeekendPremiumPricing
    CancellationPolicy <|.. TieredCancellationPolicy
    _ReservationRecord --> DateRange
```

### States of a reservation
```mermaid
stateDiagram-v2
    [*] --> HELD: hold_room()
    HELD --> PAYING: confirm()
    HELD --> RELEASED: hold expires lazily
    HELD --> CANCELLED: cancel()
    PAYING --> CONFIRMED: charge ok
    PAYING --> RELEASED: charge declined
    PAYING --> PAYMENT_UNKNOWN: charge timed out
    PAYMENT_UNKNOWN --> CONFIRMED: reconcile_payment() paid
    PAYMENT_UNKNOWN --> RELEASED: reconcile_payment() unpaid
    CONFIRMED --> CHECKED_IN: check_in() during the stay, room empty
    CHECKED_IN --> CHECKED_OUT: check_out()
    CONFIRMED --> CANCELLING: cancel() with refund
    CONFIRMED --> CANCELLED: cancel() with zero refund
    CANCELLING --> CANCELLED: refund succeeded
    CANCELLING --> REFUND_PENDING: refund failed or timed out
    REFUND_PENDING --> CANCELLING: retry_refund()
    CHECKED_OUT --> [*]
    CANCELLED --> [*]
    RELEASED --> [*]
```

**Say while drawing:** Room nights stay blocked in `HELD`, `PAYING`, `PAYMENT_UNKNOWN`, `CONFIRMED`, and `CHECKED_IN`. Pricing, cancellation policy, and payment calls all execute outside the lock, while `PAYING` and `CANCELLING` prevent concurrent double-charges or double-refunds.
