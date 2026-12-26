# Machine Coding: BookMyShow / Movie Booking System
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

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

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/07_bookmyshow/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **The payment gateway times out. Do you free the seats?**
   No. The customer may have been charged. The booking moves to `PAYMENT_UNKNOWN`, keeps its seats, and refuses a second charge until `resolve_payment()` records the real result.
2. **Why one lock per show and not one per seat?**
   A booking takes several seats together. With seat locks you must take them in a fixed order to avoid deadlock. A show has few seats and the locked work is short, so one lock per show is simpler.
3. **How would you do this with a database and many servers?**
   A row per show and seat, claimed in one transaction with a conditional update such as `WHERE status = 'FREE' OR (status = 'HELD' AND expires_at < now())`. If fewer rows change than seats requested, roll back. Exclude seats in payment, as this code does.
4. **Why is no background job needed to release expired holds?**
   Expiry is checked whenever a seat is read or taken, so an expired hold is treated as free at once. A cleanup job is still useful to save space and to notify waiting users.
