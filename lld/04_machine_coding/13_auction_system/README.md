# Machine Coding: Online Auction / Bidding System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Users can create auctions with reserve price and duration.
- Users place bids; each bid must be higher than current highest.
- Close auction and declare winner when timer expires.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Thread-safe concurrent bids handling without race conditions.
- Sniper protection: Bids in the last 30 seconds extend auction by 1 minute.

---

## 3. Recommended Design Patterns
- One lock per auction: checking and accepting a bid is one step
- Observer: bidders are told outside the lock
- Rules object for increments and extensions

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/13_auction_system/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Two equal bids arrive together. Who wins?**
   The one that takes the lock first. The second is then below the minimum and is rejected. In a distributed system, one owner per auction must decide the order; do not compare clocks from two machines.
2. **Why check the time inside `place_bid` when a timer closes auctions?**
   The timer can be late. Checking on every bid means a late bid is refused even if the auction has not been closed yet.
3. **How would you add automatic (proxy) bidding?**
   Store each bidder's maximum. When a bid arrives, compare the two highest maximums and set the price to the second one plus the increment, but not above the winner's maximum. Do it under the same lock.
4. **The winner does not pay. What then?**
   Closing and payment are separate steps. Give the winner a deadline, then offer the item to the next bidder or list it again. Keep all bids so this decision is possible.
