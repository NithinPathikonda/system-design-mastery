# Machine Coding: Thread-Safe Connection Pool (HikariCP-lite)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: never opening more than `max_size` connections, although opening, testing and closing one is slow and must not happen under the lock.
- **Picture it**: a car-sharing garage with 5 keys on a board. You take a key and check the car outside. If all 5 keys are gone, you wait, but not forever. A broken car is replaced by a new one.
- **Key idea**: use a *Lock and a Condition* and reuse the connection that came back last (LIFO). Count the new connection first (`_total += 1`) under the lock, then call `factory()` outside it. If that fails, take the count back.
- **Why the simple way fails**: check `_total < 5` and count only after opening. 20 threads arrive at an empty pool, all of them see 0, and all open a connection. That is 20 connections, four times the limit of 5 that you promised the database.
- **Remember**: "Reserve the place first, do the slow work outside the lock, and give the place back on any error."

---

## 1. Functional Requirements (FR)
- Generic, bounded connection pool (`ConnectionPool[T]`) with `max_size`, optional `min_idle` pre-warming, `max_idle_s`, and `max_lifetime_s`.
- Borrow connections via `acquire(timeout_s=...)` or context manager `with pool.connection(timeout_s=...) as conn:`.
- Return connections via `release(lease, discard=False)` with automatic idempotent double-release protection and foreign-lease rejection.
- Validate borrowed connections (`validate_on_borrow`) and reset returned connections (`reset_fn`) to prevent handing dead or dirty connections to callers.
- Support graceful `close()` that immediately wakes waiting callers with `PoolClosedError`, closes idle connections, and closes in-flight connections as soon as they are returned.
- Emit pool lifecycle metrics (`CREATED`, `ACQUIRED`, `RELEASED`, `DISCARDED`, `TIMEOUT`) without letting listener errors fail pool operations.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Strict capacity bound under concurrency**: checking `total < max_size` and reserving a creation slot happen in a single locked step so `max_size` is never exceeded even when dozens of threads arrive simultaneously on an empty pool.
- **No I/O or user code under lock**: `factory()`, `validator()`, `reset_fn()`, `close_fn()`, and metrics callbacks all execute strictly outside the pool lock so a slow TCP handshake or health check never blocks other threads from releasing or borrowing connections.
- **Timeout & failure recovery**: a timed-out `acquire()`, a failing `factory()`, or a failing `validator()` must never leak capacity slots or wedge subsequent callers.
- **Double-release safety**: calling `release()` twice on the same lease must be a safe no-op, never inserting the same underlying connection into the idle queue twice.
- **Fault-isolated metrics**: an exception in a metrics hook never fails `acquire()` or `release()`.

---

## 3. Recommended Design Patterns
- **Object Pool Pattern**: amortizes expensive TCP/TLS/DB handshake costs across bounded reusable connections.
- **Monitor (Lock + Condition Variable)**: coordinates waiting borrowers and returning releasers without busy-spinning.
- **RAII / Context Manager (`ConnectionLease`)**: guarantees release even when caller code raises an exception.

---

## 4. Edge Cases to Cover
- Pool full (`max_size=2`): 3rd borrower with `timeout_s=0.05` raises `PoolTimeoutError`, and the pool remains completely healthy for the next borrower once a connection is released.
- `factory()` raising `TimeoutError` or `RuntimeError` releases the reserved creation slot and notifies waiting threads so later calls succeed once the database recovers.
- `validate_on_borrow` returning `False` or raising discards the dead connection, closes it outside the lock, and transparently creates a healthy replacement within the same `acquire()` timeout budget.
- Double `release(lease)` is a no-op (never duplicates the connection in the idle deque); releasing a lease from a different pool raises `InvalidLeaseError`.
- `max_lifetime_s` and `max_idle_s` evict stale connections cleanly and replace them with fresh ones.
- Calling `close()` while threads are blocked inside `acquire()` immediately wakes them with `PoolClosedError`; connections still checked out are closed automatically upon return.
- Metrics listener raising `RuntimeError` does not break `acquire()` or `release()`.
- 30 concurrent threads competing for `max_size=4` connections across 200 total borrows: active connections never exceed 4, and final pool stats are exact (`total <= 4`, `in_use == 0`).

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_PooledSlot`, `ConnectionLease`, `PoolStats`, exceptions | Ask: should idle connections reuse LIFO or FIFO, and how are broken ones discarded? |
| 10–25 | `ConnectionPool` monitor (`Lock` + `Condition`) with LIFO `_idle` deque | Pre-reserve `_total += 1` under the lock before calling `factory()` outside |
| 25–40 | `acquire(timeout_s)` with `max_idle_s`, `max_lifetime_s`, and `validator` | Drain expired slots under lock, then close and validate outside lock |
| 40–50 | `release(discard=...)`, idempotent double-release, `reset_fn`, `close()` | `close()` must call `notify_all()` so every waiter wakes immediately |
| 50–60 | Fault-isolated `on_event`, concurrency stress tests, factory-failure tests | Verify zero leaked slots after timeouts, failed checks, and factory errors |

| Operation | Cost | Why |
|---|---|---|
| `acquire()` | O(1) fast path, O(M) worst case | Pops LIFO from `_idle`; worst case drains up to `M = max_size` expired or unhealthy slots, plus external `validator()` / `factory()` I/O |
| `release()` | O(1) | Runs `reset_fn()` / `close_fn()` outside lock, updates `_in_use` and `_idle`, calls `notify()` for 1 waiter |
| `close()` | O(M + W) | Drains up to `M` idle slots, calls `notify_all()` waking all `W` waiting threads, closes idle connections outside lock |
| `stats()` | O(1) | Reads lengths and counters under lock |
| Memory | O(M) | Strictly bounded by `max_size`; no unbounded maps or lists |

---

## 6. Follow-Up Interview Questions
1. **Why reserve a slot (`_total += 1`) under lock *before* calling `factory()` outside the lock?**
   If you only incremented `_total` *after* `factory()` returned, 20 concurrent threads arriving at an empty pool with `max_size=5` would all see `_total == 0`, call `factory()` simultaneously, and open 20 connections. Pre-reserving the slot guarantees the `max_size` bound while keeping slow network handshakes outside the lock, and rolling back `_total -= 1` in `except` prevents slot leaks on failure.
2. **Why is LIFO (stack) often preferred over FIFO (queue) for idle connection reuse?**
   Reusing the most recently returned connection keeps hot connections active (avoiding idle disconnects by firewalls/NATs) while allowing truly unused excess connections to age out and be evicted by `max_idle_s`.
3. **What happens if a thread borrows a connection and forgets to release it (connection leak)?**
   Production pools like HikariCP track borrow timestamps and emit leak-detection warnings (with stack traces) after `leakDetectionThreshold`, and enforce bounded `acquire()` timeouts so callers fail fast instead of deadlocking the service.
4. **Why must `close()` notify all waiters (`notify_all()`) instead of `notify()`?**
   Multiple threads may be waiting for a connection when the pool shuts down. `notify()` would wake only one waiter, leaving the rest blocked until their timeouts expire (or forever if `timeout_s=None`).

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/24_connection_pool/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ConnectionPool {
        +acquire(timeout_s) ConnectionLease
        +connection(timeout_s) Iterator
        +release(lease, discard)
        +stats() PoolStats
        +close()
    }
    class ConnectionLease {
        +T conn
        +invalidate()
        +release(discard)
    }
    class _PooledSlot {
        +int slot_id
        +T conn
        +float created_at
        +float last_used_at
    }
    class PoolStats {
        +int total
        +int idle
        +int in_use
        +int creating
    }
    class PoolEvent {
        <<enumeration>>
        CREATED
        ACQUIRED
        RELEASED
        DISCARDED
        TIMEOUT
    }
    ConnectionPool "1" *-- "many" _PooledSlot
    ConnectionPool ..> ConnectionLease : creates
    ConnectionLease --> _PooledSlot
    ConnectionLease --> ConnectionPool : returns to
    ConnectionPool ..> PoolStats
    ConnectionPool ..> PoolEvent : reports
```

### Getting a connection
```mermaid
flowchart TD
    A["acquire(timeout_s), take the lock"] --> B{"idle connection that has not expired?"}
    B -->|yes| C["unlock, check that it works"]
    C -->|works| L["return a lease"]
    C -->|broken| D["close it, free its place"] --> A
    B -->|no| E{"fewer than max_size?"}
    E -->|yes| F["reserve a place, unlock, open a connection"]
    F -->|opened| L
    F -->|failed| G["give the place back, raise the error"]
    E -->|no| H{"time left?"}
    H -->|yes| I["wait until one is returned"] --> B
    H -->|no| X["PoolTimeoutError"]
```

**Say while drawing:** Opening a connection is slow, so it happens outside the lock. Reserving the place first is what keeps the pool within its limit.
