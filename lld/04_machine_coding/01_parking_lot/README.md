# Machine Coding: Multilevel Parking Lot System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Several gates work at the same moment, and each car must get the nearest spot that fits, never a spot somebody else just got.
- **Picture it**: One box of numbered cards for each spot size, sorted so that the nearest spot is always on top. The gate takes the top card. When a car leaves, its card goes back into the box.
- **Key idea**: Each box is a *heap*, a structure that keeps the smallest item on top. One lock makes "take the card and write down the car" a single step, so two gates cannot hold the same card.
- **Why the simple way fails**: Look through all spots for each car. With *5,000* spots that can be 5,000 checks for one car. Worse, two gates can both see spot 17 free before either of them takes it.
- **Remember**: "One heap per spot type gives the nearest free spot, and finding and taking it is one locked step."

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

## 4. Edge Cases to Cover
- Ten gates and ten free spots: ten different spots are given, never one twice.
- The same ticket is scanned at two exits together: one pays, the other gets `TicketNotFoundError`.
- A vehicle that is already inside cannot enter again, checked by its plate.
- No compact spot left: a car may take a large one, but a truck never takes a compact one.
- Pricing raises an error: the car stays parked, because nothing changed yet.
- The clock fails at entry: no spot is lost, because the time is read before a spot is taken.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `VehicleType`, `SpotType`, `Vehicle`, `Spot`, `Ticket` | Ask first: which vehicles fit in which spots, and is payment in scope? |
| 10–25 | `park()` with one heap per spot type | The heap gives the nearest free spot without a scan |
| 25–40 | `leave()` and `FeeStrategy` | Price first, free the spot second |
| 40–50 | The lock, then the ten-gates test | Finding and taking a spot must be one step |
| 50–60 | A second fee rule, questions | A new price needs a new class only |

| Operation | Cost | Why |
|---|---|---|
| Park or leave | O(log s) | A heap operation on the `s` free spots of one type |
| Count free spots | O(types) | The heap sizes |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/01_parking_lot/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Why one lock for the whole lot instead of one per spot?**
   "Find a free spot and take it" must be one step. With only per-spot locks, two gates can pick the same spot and one must retry. The locked work here is a heap operation, so one lock is enough for a building. If it ever became a bottleneck, use one lock per spot type.
2. **Several gates run on different machines. What changes?**
   The in-memory lock no longer protects anything. Put spots in a database and claim one with a conditional update or `SELECT ... FOR UPDATE SKIP LOCKED`, with a unique constraint on the active ticket per spot.
3. **How would you add peak-hour pricing?**
   Write a `PeakHourFee` that implements `FeeStrategy` and splits the stay into peak and normal parts. `ParkingLot` does not change. Decide whether the rate is fixed at entry or read at exit.
4. **The payment machine fails at the exit. What state should the car be in?**
   Still parked. Add a `PAYING` state, free the spot only after payment is confirmed or an operator opens the gate, and use the ticket ID as the idempotency key so a retry cannot charge twice.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ParkingLot {
        +park(vehicle) Ticket
        +leave(ticket_id) Receipt
        +free_spots() Mapping
    }
    class SpotPolicy {
        <<interface>>
        +allowed(vehicle_type) Sequence
    }
    class DefaultSpotPolicy {
        +allowed(vehicle_type) Sequence
    }
    class FeeStrategy {
        <<interface>>
        +fee(ticket, left_at) int
    }
    class HourlyFee {
        +fee(ticket, left_at) int
    }
    class FlatFee {
        +fee(ticket, left_at) int
    }
    class Ticket {
        +int ticket_id
        +float entered_at
    }
    class Receipt {
        +float left_at
        +int fee
    }
    class Spot {
        +int floor
        +str spot_id
    }
    class Vehicle {
        +str plate
    }
    ParkingLot --> SpotPolicy
    ParkingLot --> FeeStrategy
    SpotPolicy <|.. DefaultSpotPolicy
    FeeStrategy <|.. HourlyFee
    FeeStrategy <|.. FlatFee
    ParkingLot "1" o-- "many" Ticket : active
    ParkingLot "1" *-- "many" Spot : free
    Ticket --> Vehicle
    Ticket --> Spot
    Receipt --> Ticket
```

### Leaving, with the price worked out outside the lock
```mermaid
sequenceDiagram
    participant G as Exit gate
    participant L as ParkingLot
    participant F as FeeStrategy
    G->>L: leave(ticket_id)
    Note over L: lock, find the ticket, unlock
    L->>F: fee(ticket, left_at)
    alt pricing fails
        F--xL: error
        L--xG: error, the vehicle is still parked
    else priced
        F-->>L: amount
        Note over L: lock, remove the ticket, free the spot, unlock
        alt another gate finished first
            L--xG: TicketNotFoundError
        else this gate wins
            L-->>G: Receipt
        end
    end
```

**Say while drawing:** The fee strategy is caller code, so it never runs inside the lock. The second lock decides which gate wins.
