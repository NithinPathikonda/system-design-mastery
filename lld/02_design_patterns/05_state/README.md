# State Pattern (Behavioral)

## 1. In one minute
The State pattern turns each lifecycle state of an object (`CREATED`, `PAID`, `SHIPPED`, `DELIVERED`, `CANCELLED`) into its own class so the object's behavior changes automatically as its state changes. Instead of scattering `if self.status == "PAID": ... elif self.status == "SHIPPED": ...` across every method, each state class defines only the actions legal in that state and rejects everything else with a clear domain error.

**Picture it**: Think of a car's gearshift: pressing the accelerator or trying to open the trunk behaves differently in Park, Drive, and Reverse, and a modern car blocks unsafe jumps, such as shifting into Reverse at high speed. The car is the context object, driver actions are method calls, and each gear is a state class that defines only what is legal right now and which gear comes next.

**Where the picture stops**: with simple workflows. A car's gearbox justifies dedicated mechanics, whereas in code with only two flags and a few checks, a separate class per state adds unnecessary boilerplate—and unlike one driver at a wheel, concurrent software still needs locks around state transitions.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), State separates lifecycle behavior into three pieces:
- **State base class** (`OrderState`): defines every action (`pay`, `ship`, `deliver`, `cancel`) and defaults all of them to raising `InvalidStateTransitionError`.
- **Concrete states** (`CreatedState`, `PaidState`, `ShippedState`, `DeliveredState`, `CancelledState`): override *only* their legal transitions and return the next state. Because they store no per-order data, they are shared stateless flyweights (`CREATED`, `PAID`, `SHIPPED`, `DELIVERED`, `CANCELLED`).
- **Context** (`Order`): holds `_state` privately, acquires `_lock` for atomic state transitions, records a `TransitionRecord`, releases `_lock`, and invokes any `on_transition` callback outside the lock.

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PAID : pay()
    CREATED --> CANCELLED : cancel()
    PAID --> SHIPPED : ship()
    PAID --> CANCELLED : cancel()
    SHIPPED --> DELIVERED : deliver()
    DELIVERED --> [*]
    CANCELLED --> [*]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/05_state/pattern.py
```

---

## 3. Use cases
1. **E-commerce order and payment lifecycles**: Enforcing strict rules like "can cancel when `CREATED` or `PAID`, never after `SHIPPED`" and "terminal states (`DELIVERED`, `CANCELLED`) reject every further mutation."
2. **Circuit breakers (`CLOSED -> OPEN -> HALF_OPEN`)**: Each state handles `try_acquire()`, `record_success()`, and `record_failure()` differently—`CLOSED` counts failures, `OPEN` fast-fails until cooldown, and `HALF_OPEN` admits one probe.
3. **Vending machines, elevators, and TCP/network connections**: Hardware controllers and protocol stacks have well-defined states (`IDLE`, `HAS_COIN`, `DISPENSING`; `LISTEN`, `SYN_RECEIVED`, `ESTABLISHED`) where the same input event has completely different effects depending on current state.
4. **ML model lifecycle & workflow engines**: `STAGING -> CANARY -> PRODUCTION -> ARCHIVED` or durable agent runs (`PENDING -> RUNNING -> WAITING_APPROVAL -> COMPLETED`).

---

## 4. When not to use it
- **Only 2–3 states with trivial differences**: A boolean flag (`is_open`) or a tiny transition dict (`ALLOWED = {A: {B}, B: {C}}`) is simpler and easier to read than five classes.
- **Transitions are purely data-driven without per-state behavior**: If states don't have different logic—only a graph of allowed edges—a table-driven FSM (`Dict[Tuple[State, Event], State]`) keeps the entire graph visible in one screen.
- **External callers pick an algorithm rather than progressing through a lifecycle**: Use **Strategy** when the client chooses between independent algorithms.

---

## 5. Trade-offs

| Dimension | State Pattern (Classes) | Table-Driven FSM (`dict`) | `if / elif` on Enum inside Context |
| :--- | :--- | :--- | :--- |
| Adding a new state with rich behavior | Add one class; existing states rarely change | Add rows + handler functions | Edit every method's `if/elif` block |
| Seeing the whole transition graph at a glance | Harder — transitions are spread across state classes | Easiest — whole table in one place | Medium — scattered across methods |
| Boilerplate for small machines | High | Low | Lowest |
| Preventing illegal transitions | Explicit default deny on base class | Key lookup fails cleanly | Easy to miss an `elif` branch |

---

## 6. What goes wrong
1. **Printing an error instead of raising a domain exception**: Logging `"[ERROR] Cannot ship unpaid order"` and returning `None` lets callers proceed as if the transition succeeded, masking bugs in production.
   - *Fix*: Base `OrderState` defaults every action to raising `InvalidStateTransitionError`.
2. **Exposing public `set_state()`**: Letting outside code call `order.set_state(DELIVERED)` allows callers to skip `PAID` and `SHIPPED`, breaking business invariants.
   - *Fix*: Keep `_state` private and drive all transitions exclusively through domain methods (`pay()`, `ship()`, `deliver()`, `cancel()`).
3. **Concurrent transition races (`ship()` vs `cancel()` on a `PAID` order)**: Without synchronization, two threads can both observe `PAID`, dispatch the courier *and* issue a refund, leaving the database and external systems permanently inconsistent.
   - *Fix*: Guard check-and-transition atomically under a per-order lock in-memory, and use optimistic locking (`WHERE order_id = ? AND state = 'PAID'`) or `SELECT ... FOR UPDATE` in a database.
4. **Holding locks during side effects (email, payment refund, webhooks)**: Calling external APIs inside the state lock blocks all reads/writes to the order and risks deadlocks if a callback reads `order.state_name`.
   - *Fix*: Commit the state transition under the lock, release the lock, and execute hooks/outbox events outside the lock.

---

## 7. Interview questions

1. **How do you make the State pattern safe when two API requests (`POST /ship` and `POST /cancel`) hit different app servers at the same time?**
   - *Answer*: An in-process `threading.Lock` only protects one process. Across multiple servers, enforce the transition atomically in the database using an atomic conditional update (`UPDATE orders SET state = 'SHIPPED', version = version + 1 WHERE id = ? AND state = 'PAID'`). Only the server whose `UPDATE` affects 1 row succeeds; the other gets 0 rows and returns HTTP 409 Conflict.
   - *Follow-up*: What if shipping also has to call a courier API? Write the state transition and a courier task to an **outbox table** in the same DB transaction so you never call the courier without committing `SHIPPED` (and vice versa).

2. **Why make concrete State instances stateless flyweights (`CREATED`, `PAID`) instead of allocating `PaidState()` on every transition?**
   - *Answer*: If a state holds no per-order fields, sharing one immutable instance across all orders avoids millions of short-lived allocations and guarantees state objects cannot accidentally carry leaked data from one order to another.
   - *Follow-up*: When *would* a concrete state need its own per-context instance? When the state carries state-specific sub-data (e.g., `WaitingApprovalState(approval_id, expires_at)`), though even then an immutable frozen dataclass per context is safer than mutable fields.

3. **When do you choose a table-driven state machine over the GoF State pattern?**
   - *Answer*: Use a table (`{(current_state, event): next_state}`) when the transition graph is large, changes via config, or needs to be audited/visualized in one place with minimal state-specific logic. Use GoF State classes when each state has substantial, distinct behavior across multiple methods.
   - *Follow-up*: Can you combine both? Yes—keep a central transition table to validate legal edges and delegate state-specific execution to state handlers.

4. **Why should `OrderState` deny every action by default rather than leaving methods abstract on every subclass?**
   - *Answer*: Default-deny in the base class means `DeliveredState` and `CancelledState` are 2-line classes that automatically reject all future actions—including any new action (like `refund()`) added later—instead of duplicating identical error boilerplate in every terminal state.
   - *Follow-up*: What is the risk of default-deny when adding a new action? You might forget to override the new action on one state where it *should* be allowed; mitigate that with an explicit transition-matrix unit test covering every `(state, action)` pair.

5. **What should happen if an `on_transition` listener throws an exception after the state has already changed from `CREATED` to `PAID`?**
   - *Answer*: Because the hook runs outside the lock *after* committing the transition, the order stays `PAID` (the business transition happened) and the exception propagates to alert the caller/monitoring rather than being silently swallowed—or in production, you decouple side effects completely via a transactional outbox so listener crashes are retried asynchronously without rolling back or losing the event.
   - *Follow-up*: Should you ever run an external network call *before* updating the state while holding the lock? No—that holds locks across unbounded network latency and still fails if the DB commit crashes right after the network call.
