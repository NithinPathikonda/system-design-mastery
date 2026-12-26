# Machine Coding: Online Auction / Bidding System
**Difficulty**: `Hard` | **Language**: `Python 3.10+`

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
- Strategy Pattern for pluggable policies
- Factory Pattern for object instantiation
- Thread-safe repository / state handling

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/13_auction_system/solution.py
```
