# Machine Coding: Online Auction / Bidding System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Bids come at the same moment, and many arrive in the last second.
- **Picture it**: An auctioneer who listens to one hand at a time. For each bid they look at the clock, at the person and at the current price, and only then say the new price. If somebody bids at the very end, everyone gets a little more time.
- **Key idea**: Each auction has its own lock. Time, bidder and amount are checked, and the bid is stored, in one step. A late bid moves the end time. The clock decides if a bid is too late, not a background job that may be slow.
- **Why the simple way fails**: Read the price, compare, then save. The price is 100. Ann bids 110 and Bob bids 120, and both read 100. Bob saves 120, then Ann saves 110, and the lower bid leads.
- **Remember**: "Check and store a bid in one locked step, and test the time on every bid."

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

## 4. Edge Cases to Cover
- Many bids at once: every accepted bid is higher than the one before it.
- The background timer is late: a late bid is still refused, because each bid checks the time.
- A bid in the last 30 seconds adds time. A bid with 31 seconds left does not.
- The seller cannot bid, and a bid below the minimum step is refused.
- Closing twice gives one result and one message.
- The highest bid is under the reserve price: there is no winner.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Bid`, `AuctionRules`, amounts as integers | Ask: is there a reserve price, and is it visible? |
| 10–30 | `place_bid()` under the auction's lock | Time, bidder and amount in one step |
| 30–40 | `close_due()` | Safe to run twice |
| 40–50 | Extra time for late bids | A rule object, so another shop can use other numbers |
| 50–60 | Observers and the many-bids test | Tell people after the lock is released |

| Operation | Cost | Why |
|---|---|---|
| Place a bid | O(1 + observers) | Only this auction is locked |
| Close due auctions | O(auctions + closed × observers) | A heap by end time would avoid the scan |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/13_auction_system/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Two equal bids arrive together. Who wins?**
   The one that takes the lock first. The second is then below the minimum and is rejected. In a distributed system, one owner per auction must decide the order; do not compare clocks from two machines.
2. **Why check the time inside `place_bid` when a timer closes auctions?**
   The timer can be late. Checking on every bid means a late bid is refused even if the auction has not been closed yet.
3. **How would you add automatic (proxy) bidding?**
   Store each bidder's maximum. When a bid arrives, compare the two highest maximums and set the price to the second one plus the increment, but not above the winner's maximum. Do it under the same lock.
4. **The winner does not pay. What then?**
   Closing and payment are separate steps. Give the winner a deadline, then offer the item to the next bidder or list it again. Keep all bids so this decision is possible.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class AuctionService {
        +create(seller, item, reserve_price, duration_s, rules) int
        +place_bid(auction_id, bidder, amount) Bid
        +close_due() List
        +subscribe(observer)
    }
    class _Auction {
        +int reserve_price
        +float ends_at
        +Lock lock
        +AuctionResult result
    }
    class AuctionRules {
        +int min_increment
        +float snipe_window_s
        +float extension_s
    }
    class Bid {
        +str bidder
        +int amount
    }
    class AuctionResult {
        +str winner
        +int price
    }
    class AuctionEvent {
        +EventType type
        +str user
    }
    AuctionService "1" *-- "many" _Auction : one lock each
    _Auction --> AuctionRules
    _Auction "1" *-- "many" Bid
    _Auction --> AuctionResult
    AuctionService ..> AuctionEvent : sends to observers
```

### Placing a bid near the end
```mermaid
sequenceDiagram
    actor B as Bidder
    participant S as AuctionService
    participant O as Observers
    B->>S: place_bid(auction, bidder, amount)
    Note over S: auction lock, read the clock
    alt ended, too low, or the seller
        S--xB: error
    else accepted
        Note over S: add the bid, extend if inside the snipe window
        Note over S: unlock
        S->>O: OUTBID to the previous leader, EXTENDED
        S-->>B: Bid
    end
```

**Say while drawing:** Checking the amount and saving the bid happen under one lock. Observers run after it, so a slow one cannot delay the next bid.
