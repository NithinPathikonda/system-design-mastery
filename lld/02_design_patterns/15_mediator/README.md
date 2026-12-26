# Mediator Pattern (Behavioral)

## 1. In one minute
The Mediator pattern replaces a tangled web of many-to-many direct calls between collaborating objects (`O(N²)` links) with a **single central coordinator** (`AirTrafficControlTower`) that owns the interaction rules (`O(N)` links). Instead of Aircraft A asking Aircraft B, C, and D whether the runway is free, every aircraft talks **only** to the tower, and the tower enforces mutual exclusion, priority queueing, and notifications.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Mediator centralizes complex peer-to-peer coordination:
- **Mediator interface** (`TowerMediator` `Protocol`): exposes coordination operations (`register`, `request_landing`, `vacate_runway`).
- **Colleagues** (`Aircraft`): hold a reference only to `TowerMediator`—never to each other—and receive callbacks via `on_tower_message(TowerMessage)`.
- **Concrete Mediator** (`AirTrafficControlTower` in [pattern.py](./pattern.py)): maintains runway occupancy, an emergency priority queue, and a normal FIFO queue under `_lock`, and delivers `TowerMessage` notifications **outside `_lock`** so a colleague callback cannot deadlock the tower or block healthy peers when one colleague's radio raises an exception.

```mermaid
flowchart TD
    A1[Aircraft AI101] <--> Tower[AirTrafficControlTower Mediator]
    A2[Aircraft BA202] <--> Tower
    A3[Aircraft MAYDAY1] <--> Tower
    Tower --> RW1[RWY-1 Occupancy & Priority Queue]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/15_mediator/pattern.py
```

---

## 3. Use cases
1. **Chat rooms, auctions, and multiplayer game lobbies**: Users/bidders send messages or bids to a `ChatRoom` or `AuctionHouse` mediator, which enforces permissions, ordering, rate limits, and fan-out without users holding references to every other participant.
2. **Air traffic / resource dispatchers (ride matching, elevator banks, job schedulers)**: Coordinating shared physical or compute resources (runways, elevators, drivers) where global safety and priority rules span all participants.
3. **Complex UI forms and dialogs**: A form controller mediates interdependent fields (e.g., selecting "International Shipping" disables "Same-Day Delivery", enables "Customs Form", and recalculates totals) without widgets referencing each other directly.

---

## 4. When not to use it
- **Simple one-way broadcast notifications with no central rules**: If producers simply announce events and listeners react independently without shared invariants or arbitration, use **Observer**—don't invent a stateful coordinator that owns no rules.
- **Only 2–3 objects with one straightforward call**: Introducing a mediator between two tightly paired objects just adds an unnecessary hop.
- **Letting the Mediator turn into an unmaintainable God Object**: If one mediator accumulates 2,000 lines of unrelated domain rules across 30 colleagues, split it into smaller domain-scoped coordinators or sub-mediators.

---

## 5. Trade-offs

| Dimension | Mediator (`AirTrafficControlTower`) | Direct Peer-to-Peer Mesh | Observer / Event Bus |
| :--- | :--- | :--- | :--- |
| Coupling links for N peers | O(N) — peers know only Mediator | O(N²) — peers know every other peer | O(N) — peers know only Bus + events |
| Global invariants & priority | Strong — enforced atomically in one place | Very hard — race conditions & inconsistent views | Weak — observers react independently |
| Single point of complexity | Mediator can grow into a God Object | Complexity scattered everywhere | Cascading event chains hard to trace |
| Reusability of colleagues | High — `Aircraft` works with any `TowerMediator` | Low — coupled to concrete peers | High |

---

## 6. What goes wrong
1. **Calling colleague callbacks while holding the mediator's `_lock`**: If `vacate_runway()` invokes `aircraft.on_tower_message()` inside `with self._lock:`, and an aircraft's handler calls `tower.request_landing()` or `tower.runway_occupant()`, the thread immediately **deadlocks** on `_lock`!
   - *Fix*: Decide all state changes and collect `(target, message)` pairs under `_lock`, release `_lock`, and dispatch notifications outside the lock.
2. **One crashing colleague aborts notifications to remaining colleagues**: Letting an exception from `BROKEN9.on_tower_message()` bubble out of the notification loop stops `AI101` and `BA202` from receiving clearance or status updates.
   - *Fix*: Isolate each colleague dispatch in `try/except`, deliver to all remaining colleagues, and return explicit `DispatchFailure` records so failures are visible without breaking healthy peers.
3. **Mediator turning into a God Object**: Cramming aircraft physics, fuel calculation, and weather forecasting into `AirTrafficControlTower` violates SRP.
   - *Fix*: Keep the mediator focused strictly on **interaction and arbitration rules** (runway allocation, queueing, routing), delegating domain calculations to colleagues or dedicated services.
4. **Emergency priority starving normal traffic forever**: Always draining `_emergency_queue` ahead of `_normal_queue` is right for true emergencies, but in general priority mediators (like job schedulers) continuous high-priority arrivals can starve normal requests forever.
   - *Fix*: For non-safety priority queues, apply aging or weighted fair queuing so waiting low-priority items eventually advance.

---

## 7. Interview questions

1. **Mediator vs. Observer vs. Facade: how do you distinguish all three cleanly?**
   - *Answer*: **Facade** exposes a *unidirectional* simplified API *in front of* subsystems (subsystems don't know the Facade exists). **Observer** broadcasts one-way events to independent listeners without enforcing cross-listener rules. **Mediator** sits *between* peers that actively communicate *through* it bidirectionally, enforcing shared coordination and arbitration rules (like exclusive runway occupancy).
   - *Follow-up*: Can a Mediator use Observer internally? Yes—a Mediator often broadcasts status changes to registered peers while still centrally arbitrating state-changing commands like `request_landing()`.

2. **How do you stop a Mediator from becoming a "God Object" in a large system?**
   - *Answer*: Restrict the Mediator strictly to **coordination logic** (routing, arbitration, lifecycle rules) rather than domain computation; split large workflows into bounded-context mediators (e.g., `GroundControlTower` for taxiways vs. `RunwayTower` for takeoffs/landings); and extract policies like priority queueing into pluggable Strategy objects.
   - *Follow-up*: What is the clearest sign a Mediator has grown too big? When its test file needs 15 unrelated mocks and modifying one interaction breaks unrelated colleagues.

3. **In `AirTrafficControlTower`, why did we check `if self._runways[runway_id] != callsign:` inside `vacate_runway()`?**
   - *Answer*: Without ownership verification, a buggy or duplicate vacate call from `AI101` (after `AI101` already vacated and `MAYDAY1` was cleared onto `RWY-1`) would accidentally clear `MAYDAY1` off the runway and assign a *second* aircraft onto `RWY-1`—causing a collision!
   - *Follow-up*: How does this same bug show up in distributed locks (like Redis locks)? A client whose lease expired releasing the lock blindly deletes the *new* owner's lock—solved by comparing a unique fencing token/owner ID atomically before releasing.

4. **What happens in `AirTrafficControlTower.request_landing` if an aircraft is cleared immediately (`RWY-1` returned) AND also notified via `on_tower_message("CLEARED_TO_LAND")`?**
   - *Answer*: Callers using synchronous return values get `"RWY-1"` directly, while event-driven colleagues (like our concurrent test threads waiting on `cleared.wait()`) receive uniform `CLEARED_TO_LAND` notifications whether they landed immediately or waited in the queue. Because `CLEARED_TO_LAND` is dispatched *after* `_lock` is released, the handler can safely inspect tower state or trigger follow-up work without deadlocking.
   - *Follow-up*: What race exists if a colleague starts landing and calls `vacate_runway()` from inside `on_tower_message()`? Because `self._runways[rw] = callsign` was already committed under `_lock` *before* releasing `_lock`, an immediate re-entrant `vacate_runway()` sees consistent state and works cleanly!

5. **When would you replace an in-process Mediator with a distributed message broker or workflow engine?**
   - *Answer*: When colleagues live in separate microservices or need durability across crashes (e.g., Order, Payment, and Shipping services coordinated by a durable **Saga Orchestrator**—which is essentially a distributed, persistent Mediator).
   - *Follow-up*: How does Saga **Orchestration** vs. **Choreography** map to design patterns? Orchestration maps to **Mediator** (central coordinator owns the workflow); Choreography maps to **Observer / Pub-Sub** (services react to each other's events without a central coordinator).
