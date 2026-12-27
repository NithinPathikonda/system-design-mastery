# Machine Coding: BookMyShow / Movie Booking System
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Many people want the same seat, and a payment takes time or never answers.
- **Picture it**: A shop that puts a jacket aside with your name on it for ten minutes. Nobody else can buy it meanwhile. If you do not come back, it returns to the shelf. While you are paying, the clock stops.
- **Key idea**: This is a *hold* with an end time. Checking and holding seats is one step under the show's lock. The payment itself runs without the lock, and while it runs the hold cannot expire.
- **Why the simple way fails**: Check that the seat is free, take the payment, then mark it as sold. Ann and Bob both see A1 free, both pay, and there is only one A1. Keeping the lock during payment is no better: everybody else at that show has to wait for Ann's bank.
- **Remember**: "Hold first, pay outside the lock, and treat a missing answer as unknown, not as failed."

---

## 1. Functional Requirements (FR)
- Search shows by cinema, movie, and date.
- Select and temporarily lock seats for 10 minutes during checkout.
- Confirm booking upon payment or release locked seats on timeout/cancellation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Prevent double booking under high concurrency (concurrency lock on seat ids).
- TTL expiration mechanism for temporary seat locks.
- A payment timeout never frees the seats or charges twice; it waits for `resolve_payment()`.

---

## 3. Recommended Design Patterns
- State machine: HELD, PAYING, PAYMENT_UNKNOWN, CONFIRMED, RELEASED
- Strategy: pluggable pricing
- One lock per show; payment runs outside it

---

## 4. Edge Cases to Cover
- Many users want one seat: exactly one gets it.
- One seat of three is taken: the user gets none of them.
- A hold runs out while payment is running: the seats stay, because the state is `PAYING`.
- The gateway does not answer: no second charge, no freed seats, until `resolve_payment()`.
- The gateway reports the same result twice: nothing changes the second time.
- Cancelling an old booking never frees a seat that somebody else has taken since.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Show`, `Booking`, `BookingState` | Ask: how long is a hold, and may users pick seats? |
| 10–25 | `hold()`: all seats or none | Check and take under the show's lock |
| 25–40 | `confirm()` with payment outside the lock | `PAYING` freezes the expiry |
| 40–50 | Declined, timeout and `resolve_payment()` | No answer does not mean no payment |
| 50–60 | The one-seat race, then pricing | Then move the same idea to a database |

| Operation | Cost | Why |
|---|---|---|
| Hold | O(k) on average | For `k` wanted seats, under one show's lock. It may also free the seats of old holds it meets |
| Seat map | O(n log n) | All `n` seats of the show, sorted |
| Search | O(shows + m log m) | It reads every show and sorts the `m` matches. A real system uses an index by city, film and date |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/07_bookmyshow/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **The payment gateway times out. Do you free the seats?**
   No. The customer may have been charged. The booking moves to `PAYMENT_UNKNOWN`, keeps its seats, and refuses a second charge until `resolve_payment()` records the real result.
2. **Why one lock per show and not one per seat?**
   A booking takes several seats together. With seat locks you must take them in a fixed order to avoid deadlock. A show has few seats and the locked work is short, so one lock per show is simpler.
3. **How would you do this with a database and many servers?**
   A row per show and seat, claimed in one transaction with a conditional update such as `WHERE status = 'FREE' OR (status = 'HELD' AND expires_at < now())`. If fewer rows change than seats requested, roll back. Exclude seats in payment, as this code does.
4. **Why is no background job needed to release expired holds?**
   Expiry is checked whenever a seat is read or taken, so an expired hold is treated as free at once. A cleanup job is still useful to save space and to notify waiting users.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class BookingService {
        +add_show(show)
        +search(movie, cinema, on) List
        +available_seats(show_id) List
        +hold(show_id, user_id, seat_ids) Booking
        +confirm(booking_id) Booking
        +resolve_payment(booking_id, paid) Booking
        +cancel(booking_id)
    }
    class _ShowState {
        +Lock lock
        +Dict taken
    }
    class Show {
        +str show_id
        +datetime starts_at
        +Mapping seats
    }
    class Booking {
        +int booking_id
        +int amount
        +float expires_at
        +BookingState state
    }
    class PricingStrategy {
        <<interface>>
        +price(show, seat_type) int
    }
    class StandardPricing {
        +price(show, seat_type) int
    }
    class WeekendPricing {
        +price(show, seat_type) int
    }
    BookingService "1" *-- "many" _ShowState : one lock per show
    _ShowState --> Show
    _ShowState "1" o-- "many" Booking
    BookingService --> PricingStrategy
    PricingStrategy <|.. StandardPricing
    StandardPricing <|-- WeekendPricing
```

### States of a booking
```mermaid
stateDiagram-v2
    [*] --> HELD: hold()
    HELD --> PAYING: confirm()
    HELD --> RELEASED: cancel() or time is up
    PAYING --> CONFIRMED: paid
    PAYING --> RELEASED: declined
    PAYING --> PAYMENT_UNKNOWN: no answer
    PAYMENT_UNKNOWN --> CONFIRMED: resolve_payment(paid)
    PAYMENT_UNKNOWN --> RELEASED: resolve_payment(not paid)
    CONFIRMED --> [*]
    RELEASED --> [*]
```

### Paying for a booking
```mermaid
sequenceDiagram
    actor U as User
    participant B as BookingService
    participant P as Payment gateway
    U->>B: hold(show, user, seats)
    Note over B: show lock, all seats or none
    B-->>U: Booking, HELD
    U->>B: confirm(booking_id)
    Note over B: show lock, HELD to PAYING, unlock
    B->>P: charge with the booking's key
    alt paid
        P-->>B: yes
        B-->>U: CONFIRMED
    else declined
        P-->>B: no
        B--xU: PaymentFailedError, seats released
    else no answer
        P--xB: timeout
        B--xU: PaymentUnknownError, seats stay taken
        P->>B: resolve_payment(booking_id, paid)
        Note over B: CONFIRMED or RELEASED
    end
```

**Say while drawing:** Seats are free only in RELEASED. A timeout is not a decline, so it has its own state.
