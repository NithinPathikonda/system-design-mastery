# Machine Coding: Transactional Key-Value Store
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: letting concurrent transactions read a stable view, nest rollbacks, and still catch conflicting writes without holding one lock while callers think.
- **Picture it**: transparent tracing sheets stacked over a blueprint. Each nested transaction writes on a fresh top sheet; committing copies it onto the sheet below, and rolling back throws the top sheet away.
- **Key idea**: take a *snapshot* at `begin()`, buffer edits in a *savepoint layer stack*, and validate versions under the store lock at commit (*optimistic concurrency control* with tombstones for deletes).
- **Why the simple way fails**: updating live keys directly lets two transactions both read balance 100 and write 90, losing one withdrawal, and rolling back an inner step erases the outer work too.
- **Remember**: "Isolate work on a snapshot plus nested overlay layers, and check version numbers atomically under the store lock at commit."

---

## 1. Functional Requirements (FR)
- Basic key-value operations: `get(key)`, `set(key, value, ttl_s=None)`, `delete(key)`, `exists(key)`.
- Support storing `None` as a real value without confusing it with a missing or deleted key.
- Multi-key ACID transactions via `begin()`, `commit()`, and `rollback()`.
- Nested transactions (savepoint stack) inside a transaction: inner `commit()` merges changes into the enclosing transaction without exposing them globally; inner `rollback()` discards only the innermost layer.
- Support both `SNAPSHOT` isolation (First-Committer-Wins on write-write and delete-write conflicts) and `SERIALIZABLE` isolation (validating the read-set at commit to prevent write skew).
- Support optional TTL per key using an injectable monotonic clock, plus optional transaction timeouts.
- Support idempotent commits via `idempotency_key` and decoupled commit listeners for audit/metrics.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic multi-key validation and commit**: checking key versions against the transaction's snapshot sequence and applying all mutations must occur inside a single locked step so partial commits are impossible.
- **Tombstone version tracking**: deleting a key must still advance its version number so a concurrent transaction updating that key triggers a conflict rather than silently resurrecting it.
- **No user code under lock**: `run_in_tx(fn)` callbacks and post-commit listeners run strictly outside the store lock to prevent deadlocks and lock convoying.
- **Defensive copying**: mutable values (lists, dicts) are deep-copied on write and read so callers cannot mutate committed store memory or another transaction's snapshot.
- **Isolated observer errors**: a listener failure after commit must never roll back or fail an already-committed transaction.

---

## 3. Recommended Design Patterns
- **Unit of Work / Memento Stack**: each `Transaction` holds a stack of local write-overlay dictionaries (`list[dict[str, _PendingOp]]`) on top of an immutable point-in-time snapshot.
- **Optimistic Concurrency Control (OCC)**: transactions read without holding locks and validate versions atomically at `commit()`.
- **Observer Pattern**: post-commit listeners receive an immutable `CommitResult` outside the lock.

---

## 4. Edge Cases to Cover
- Storing `None` as a value vs. deleting a key (`exists(k)` is `True` for `None`, `False` after `delete`).
- Nested `begin()` -> write -> `rollback()` discards inner writes while keeping outer uncommitted writes intact.
- Two concurrent transactions modifying the same key: first committer wins, second fails with `WriteConflictError`, and no partial writes leak.
- Delete-vs-write race: `tx2` deletes key `k` and commits; `tx1` (which read `k` earlier) attempts to update `k` and fails with `WriteConflictError` instead of resurrecting `k`.
- Write skew (two transactions read disjointly written keys that share a read invariant): allowed under `SNAPSHOT`, rejected under `SERIALIZABLE`.
- Transaction timeout raises `TransactionTimeoutError` and leaves the store healthy for subsequent transactions.
- Retrying `commit(idempotency_key=...)` with the same key and write-set returns the original `CommitResult`; reusing the key with different writes raises `IdempotencyConflictError`.
- `run_in_tx` with an idempotency key also needs a `request` description, because a function cannot be compared: same key and request returns the first result, another request raises `IdempotencyConflictError`.
- Expired TTL key becomes invisible to reads and can be overwritten cleanly.
- Mutating a list/dict passed into `set()` or returned by `get()` does not mutate the store.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_Entry` with version + sentinel `_DELETED`, `IsolationLevel`, exceptions | Ask: do we need Snapshot Isolation only, or Serializable too? |
| 10–25 | `Transaction` with snapshot view and nested `_layers` overlay stack | Inner `commit()` merges up one layer; inner `rollback()` pops it |
| 25–40 | `_commit_tx()` with OCC version check and tombstones under store lock | Keep tombstones so a delete never looks like an untouched key |
| 40–50 | `SERIALIZABLE` read-set validation, TTL, and transaction deadlines | Read-set checks catch write skew when write-sets do not overlap |
| 50–60 | `run_in_tx()`, idempotency keys, lock-free listeners, race tests | Test write skew, delete-vs-update races, and deep-copy isolation |

| Operation | Cost | Why |
|---|---|---|
| `begin()` | O(keys) | Shallow copy of `self._data` (including tombstones) gives an immutable snapshot view |
| `tx.get()` / `tx.set()` | O(depth) + value copy | `get()` walks nested layers from top down; both deep-copy mutable values |
| Nested `commit()` (`depth > 1`) | O(inner_writes) | Merges the top overlay dictionary into its parent layer |
| Top-level `commit()` | O(W log W + R + listeners) + value copy | Sorts `W` written keys for the idempotency fingerprint, validates `W` (plus `R` read keys in `SERIALIZABLE`), and notifies listeners outside locks |
| Memory | O(keys + idempotency_keys + active_tx × keys) | Deleted keys remain as tombstones, and each open transaction holds a snapshot dict copy |

---

## 6. Follow-Up Interview Questions
1. **Why does Snapshot Isolation allow write skew, and how does `SERIALIZABLE` prevent it here?**
   Under Snapshot Isolation, two transactions reading each other's keys and writing *different* keys have disjoint write-sets, so First-Committer-Wins sees no conflict. Adding read-set version validation at commit (`SERIALIZABLE`) aborts the second transaction whenever any key it read changed after its snapshot timestamp.
2. **Why must deleted keys leave behind a version tombstone?**
   If `delete()` completely removed the key from the version map, its version would reset to `0`, and an older concurrent transaction with `snapshot_seq > 0` would mistakenly think the key was untouched since its snapshot.
3. **What is the trade-off between pessimistic locking (2PL) and OCC?**
   OCC has zero lock contention during reads and cannot deadlock, making it ideal for read-heavy or low-contention workloads; under high contention on hot keys, OCC suffers repeated aborts and retries where 2PL or per-key locks perform better.
4. **How would you prevent unbounded memory growth from tombstones and idempotency keys?**
   Track the minimum `snapshot_seq` across all active transactions (the low-water mark) and garbage-collect tombstones older than that watermark, and expire idempotency records after a bounded retention TTL.

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/17_kv_store_transactions/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class TransactionalKVStore {
        +begin(isolation, timeout_s) Transaction
        +get(key, default) Any
        +set(key, value, ttl_s, idempotency_key)
        +delete(key, idempotency_key)
        +run_in_tx(fn) Any
    }
    class Transaction {
        -int _snapshot_seq
        +get(key, default) Any
        +set(key, value, ttl_s)
        +delete(key)
        +begin()
        +rollback()
        +commit(idempotency_key) CommitResult
    }
    class _Entry {
        +Any value
        +float expires_at
        +int version
    }
    class _PendingOp {
        +Any value
        +float ttl_s
    }
    class CommitResult {
        +int commit_seq
        +frozenset keys_written
    }
    class IsolationLevel {
        <<enumeration>>
        SNAPSHOT
        SERIALIZABLE
    }
    TransactionalKVStore "1" *-- "many" _Entry
    TransactionalKVStore ..> Transaction : creates
    Transaction --> TransactionalKVStore
    Transaction "1" *-- "many" _PendingOp : layers of writes
    Transaction --> IsolationLevel
    Transaction ..> CommitResult : returns
```

### Two transactions change the same key
```mermaid
sequenceDiagram
    participant A as Transaction A
    participant S as TransactionalKVStore
    participant B as Transaction B
    A->>S: begin()
    B->>S: begin()
    Note over A,B: both read the same snapshot
    A->>A: set(x, 1), kept in the transaction
    B->>B: set(x, 2), kept in the transaction
    A->>S: commit()
    Note over S: lock, x is unchanged since the snapshot, write it
    S-->>A: CommitResult
    B->>S: commit()
    Note over S: lock, x is newer than the snapshot
    S--xB: WriteConflictError, rolled back
    Note over B: the caller starts again
```

**Say while drawing:** Reads never block. SNAPSHOT checks only written keys; SERIALIZABLE also checks the keys that were read.
