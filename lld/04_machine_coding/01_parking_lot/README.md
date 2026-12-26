# Machine Coding: Multilevel Parking Lot System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Multi-floor parking lot with different spot types (Compact, Large, Motorcycle, EV).
- Vehicle entry gives ticket with timestamp and allocated spot.
- Vehicle exit calculates fee based on duration and vehicle type.
- Support multiple entry and exit gates.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Thread-safe spot allocation under concurrent entry gates.
- Extensible fee calculation strategies (Flat, Hourly, Peak hour).

---

## 3. Recommended Design Patterns
- Strategy: `SpotPolicy` decides which spots fit, `FeeStrategy` prices the stay
- Heap per spot type, so the nearest free spot is found without scanning
- No Singleton: pass the `ParkingLot` in, so tests can create a fresh one

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/01_parking_lot/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Why one lock for the whole lot instead of one per spot?**
   "Find a free spot and take it" must be one step. With only per-spot locks, two gates can pick the same spot and one must retry. The locked work here is a heap operation, so one lock is enough for a building. If it ever became a bottleneck, use one lock per spot type.
2. **Several gates run on different machines. What changes?**
   The in-memory lock no longer protects anything. Put spots in a database and claim one with a conditional update or `SELECT ... FOR UPDATE SKIP LOCKED`, with a unique constraint on the active ticket per spot.
3. **How would you add peak-hour pricing?**
   Write a `PeakHourFee` that implements `FeeStrategy` and splits the stay into peak and normal parts. `ParkingLot` does not change. Decide whether the rate is fixed at entry or read at exit.
4. **The payment machine fails at the exit. What state should the car be in?**
   Still parked. Add a `PAYING` state, free the spot only after payment is confirmed or an operator opens the gate, and use the ticket ID as the idempotency key so a retry cannot charge twice.
