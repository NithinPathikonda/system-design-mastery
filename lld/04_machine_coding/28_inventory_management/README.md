# Machine Coding: Inventory Management System (Multi-Warehouse)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: reserving multi-SKU stock across several warehouses with expiry timers while running custom warehouse-selection logic outside the lock and never overselling.
- **Picture it**: a warehouse shelf split into open stock and a taped-off "packed for checkout" zone. Reservations move items into the taped zone with a timer; only payment ships them out, and expired baskets go back onto the shelf.
- **Key idea**: track `on_hand` and `reserved` separately (`available = on_hand - reserved`), run `WarehouseAllocationStrategy.plan()` outside the lock on a snapshot, validate the plan, and atomically re-verify every planned line under the lock.
- **Why the simple way fails**: subtracting `on_hand` directly during checkout breaks shelf audits when 40 out of 100 carts abandon, and letting a bad strategy skip validation loops forever instead of failing cleanly.
- **Remember**: "Separate `on_hand` from `reserved`, run allocation planning outside the lock with atomic re-verification, and sweep expired holds before reading stock."

---

## 1. Functional Requirements (FR)
- Track per-warehouse, per-SKU `on_hand`, `reserved`, `available` (`on_hand - reserved`), and `reorder_threshold`.
- Restock inventory and transfer available (never reserved) units atomically between warehouses with idempotency keys.
- Create all-or-nothing multi-SKU reservations (`reserve()`) with a configurable TTL, preferring single-warehouse fulfillment and falling back to multi-warehouse split via a pluggable `WarehouseAllocationStrategy`.
- Support `commit()` (deducts `on_hand` and `reserved`, writes append-only `StockLedgerEntry` records, emits `LowStockAlert`s) and `release()` (returns `reserved` to `available`).
- Expire stale reservations lazily so abandoned checkouts never permanently trap inventory.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero overselling**: under concurrent multi-SKU orders, `on_hand >= reserved >= 0` holds at all times and total committed units never exceed total stocked units.
- **Caller code outside locks**: `WarehouseAllocationStrategy.plan()` and `AlertListener`s run strictly outside `self._lock`; atomic re-verification under lock retries cleanly on contention.
- **All-or-nothing multi-SKU atomicity**: if a 3-SKU order is short on the third SKU, zero units are reserved on the first two.
- **Auditability**: every physical stock change appends an immutable `StockLedgerEntry` inside the same lock as the balance update.

---

## 3. Recommended Design Patterns
- **Strategy**: `WarehouseAllocationStrategy` (`SingleWarehouseFirstStrategy`) decouples routing/split policy from locking and reservation state.
- **Optimistic Concurrency Control**: snapshot available stock under lock -> plan allocation lock-free -> re-verify and reserve all lines atomically under lock.
- **Observer**: fault-isolated `LowStockAlert` listeners dispatched outside locks after commit or outbound transfer.
- **Append-Only Ledger**: `StockLedgerEntry` provides an immutable audit trail of `RESTOCK`, `COMMIT`, `TRANSFER_OUT`, and `TRANSFER_IN`.

---

## 4. Edge Cases to Cover
1. Single-warehouse fulfillment is preferred over split shipments when one warehouse holds every requested SKU.
2. When stock is split across warehouses, `reserve()` atomically reserves partial quantities from multiple warehouses or fails without partial holds.
3. `transfer()` refuses to move units that are currently `reserved` by active holds.
4. Committing after `ttl_s` raises `ReservationExpiredError` and restores stock lazily; committing twice on the same `COMMITTED` reservation is idempotent.
5. Reusing an `idempotency_key` with different order items raises `IdempotencyConflictError`.
6. Broken alert listeners, `bool` quantities, or `NaN` TTLs never corrupt stock counts.
7. A custom strategy that plans stock it was not offered is rejected. Retrying it would loop forever.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_SkuBucket` (`on_hand`, `reserved`, `reorder_threshold`), `ReservationStatus`, `StockLedgerEntry` | Ask: can one order split across multiple warehouses, and how long should holds last? |
| 10–25 | `add_warehouse()`, `restock()`, `transfer()`, `stock_level()` | Only `commit()` and `transfer()` touch `on_hand` and append ledger rows |
| 25–40 | `SingleWarehouseFirstStrategy` and lock-free `reserve()` with `_validate_plan()` | Validate the strategy's plan against the snapshot before retrying on races |
| 40–50 | Lazy expiry sweep (`_expire_all_due_locked`), `commit()`, `release()` | Re-verify every planned line atomically under lock so no SKU oversells |
| 50–60 | Low-stock alert listeners outside lock, idempotency, concurrency tests | Test racing orders, expired holds, and a broken allocation strategy |

| Operation | Cost | Why |
|---|---|---|
| `restock()`, `stock_level()`, `get_reservation()` | O(R_act + A_exp) | Lazily sweeps all `R_act` active reservation IDs and frees `A_exp` expired lines under lock |
| `transfer()` | O(R_act + A_exp + listeners) | Sweeps expired holds, updates two warehouses, and may emit a low-stock alert to listeners |
| `reserve()` | O(M log M + R_act + A_exp + S_total + W log W + W × M) per attempt | Snapshots all `S_total` `(warehouse, sku)` buckets; `SingleWarehouseFirstStrategy` sorts `W` warehouses and checks `M` order SKUs |
| `commit()` / `release()` | O(R_act + A_exp + P × listeners) / O(R_act + A_exp + P) | Sweeps expired holds and updates `P` allocation lines (`commit()` may fire a low-stock alert per line) |
| `ledger()` | O(E) | Returns a shallow copy of all `E` ledger entries |
| Memory | O(S_total + reservations + E + idempotency_keys) | Historical reservations, ledger entries, and idempotency records stay in memory |

---

## 6. Follow-Up Interview Questions
1. **Why track `on_hand` and `reserved` separately instead of decrementing `on_hand` immediately during `reserve()`?**
   Physical units have not left the warehouse until an order commits and ships. Tracking `on_hand` and `reserved` separately lets warehouse counts reconcile cleanly against physical shelf audits, makes expiring/releasing a hold a pure `reserved -= qty` change without creating phantom stock-in ledger events, and ensures `transfer()` only moves unreserved units.
2. **Why run `WarehouseAllocationStrategy.plan()` outside `self._lock` with a retry loop instead of holding the lock during planning?**
   Real fulfillment allocators call shipping-zone distance tables or external rate engines. Running `plan()` outside `self._lock` prevents slow routing logic from stalling all warehouses, while re-checking every planned line inside the second `with self._lock:` block guarantees zero overselling if another order grabbed the last unit mid-plan. Before that, the plan is checked against the snapshot the strategy received: a bad plan is an error, and only a real change in stock causes a retry.
3. **What happens if a hot SKU sees 5,000 reservations per second on a single warehouse row in PostgreSQL?**
   A single row (`warehouse_id, sku`) becomes a lock bottleneck. Split hot SKU inventory into `K` sub-buckets (`bucket_id = 0..K-1`, e.g., 16 buckets), route reservations to a random bucket (`UPDATE ... SET reserved = reserved + :q WHERE on_hand - reserved >= :q`), and only fall back to scanning other buckets or rebalancing when the chosen bucket runs low.
4. **How do you prevent a background sweeper from double-releasing an expired reservation that a buyer is simultaneously committing?**
   Perform the status guard and stock update in a single atomic conditional transition (`WHERE reservation_id = :id AND status = 'RESERVED'`): whichever transaction (commit or expiry) acquires the lock first transitions the state to `COMMITTED` or `EXPIRED`, and the loser sees the new terminal state and exits without touching stock counts.

---

## 7. Practise, Then Compare
Try implementing the service yourself first, then compare with [solution.py](./solution.py).

```bash
python3 lld/04_machine_coding/28_inventory_management/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class InventoryService {
        +add_warehouse(warehouse_id)
        +restock(warehouse_id, sku, quantity, reorder_threshold, idempotency_key) StockLevel
        +transfer(from_warehouse, to_warehouse, sku, quantity, idempotency_key) tuple
        +reserve(order_id, items, ttl_s, idempotency_key) Reservation
        +commit(reservation_id) Reservation
        +release(reservation_id) Reservation
        +stock_level(warehouse_id, sku) StockLevel
        +ledger() list
    }
    class WarehouseAllocationStrategy {
        <<interface>>
        +plan(requested, available_by_warehouse) tuple
    }
    class SingleWarehouseFirstStrategy {
        +plan(requested, available_by_warehouse) tuple
    }
    class _SkuBucket {
        +int on_hand
        +int reserved
        +int reorder_threshold
    }
    class _ReservationRecord {
        +str reservation_id
        +str order_id
        +float expires_at
        +ReservationStatus status
        +snapshot() Reservation
    }
    class AllocationLine {
        +str warehouse_id
        +str sku
        +int quantity
    }
    class StockLedgerEntry {
        +int entry_id
        +MovementKind kind
        +int delta
    }
    InventoryService --> WarehouseAllocationStrategy
    WarehouseAllocationStrategy <|.. SingleWarehouseFirstStrategy
    InventoryService "1" *-- "many" _SkuBucket : by warehouse and sku
    InventoryService "1" *-- "many" _ReservationRecord
    _ReservationRecord "1" *-- "many" AllocationLine
    InventoryService "1" *-- "many" StockLedgerEntry : append only
```

### States of a reservation
```mermaid
stateDiagram-v2
    [*] --> RESERVED: reserve()
    RESERVED --> COMMITTED: commit() before expires_at
    RESERVED --> RELEASED: release()
    RESERVED --> EXPIRED: ttl elapsed lazily
    COMMITTED --> [*]
    RELEASED --> [*]
    EXPIRED --> [*]
```

**Say while drawing:** `reserve()` snapshots available stock, runs `WarehouseAllocationStrategy.plan()` outside the lock, and re-verifies every line atomically under the lock before incrementing `reserved`. Only `commit()` reduces `on_hand` and appends to the stock ledger.
