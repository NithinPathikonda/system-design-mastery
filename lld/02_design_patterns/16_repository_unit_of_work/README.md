# Repository & Unit of Work Patterns (Enterprise / PoEAA)

## 1. In one minute
Defined by Martin Fowler (*Patterns of Enterprise Application Architecture*, 2002), these two patterns cleanly separate domain logic from database mechanics:
- **Repository** makes database storage look like a simple collection of domain objects (`accounts.get("alice")`, `accounts.update(...)`), hiding SQL tables and ORM queries behind a domain-owned `Protocol`.
- **Unit of Work (UoW)** manages an **atomic transaction boundary** across one or more repositories (`with uow: ... uow.commit()`), ensuring all changes commit together or roll back together if anything fails—or if the caller forgets to call `commit()`.

---

## 2. How it works
In [pattern.py](./pattern.py), `transfer_funds()` updates two `Account` rows *and* appends a `FUNDS_TRANSFERRED` event to an `OutboxRepository` inside one atomic transaction without knowing whether it is talking to RAM or SQLite:
- **Repositories** (`AccountRepository`, `OutboxRepository`): define domain operations and enforce **optimistic concurrency control** (`update(account, expected_version=...)` raises `ConcurrencyConflictError` if another transaction modified the row first).
- **Unit of Work** (`UnitOfWork` context manager): owns the transaction lifecycle and exposes `.accounts` and `.outbox` bound to the **same** underlying transaction/connection. `__exit__` automatically rolls back whenever an exception occurs *or* `commit()` was never called.
- **Dual implementations verified by one contract suite**: `InMemoryUnitOfWork` (snapshot-isolated in-memory store for millisecond unit tests) and `SqliteUnitOfWork` (real `sqlite3` `BEGIN` / `COMMIT` / `ROLLBACK` transactions) both pass `run_contract_suite()`.

```mermaid
flowchart LR
    Svc[transfer_funds Domain Service] -->|"with uow:"| UoW[UnitOfWork]
    UoW --> AccRepo[AccountRepository]
    UoW --> OutRepo[OutboxRepository]
    AccRepo --> Tx["Single Atomic Transaction (SQLite or In-Memory Snapshot)"]
    OutRepo --> Tx
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/16_repository_unit_of_work/pattern.py
```

---

## 3. Use cases
1. **Multi-entity domain transactions & Transactional Outbox**: Debiting Alice, crediting Bob, and recording an outbox event in one database transaction so you never move money without publishing the event (or publish an event for a rolled-back transfer).
2. **Fast, realistic unit testing without Dockerized databases**: Running domain service tests against `InMemoryUnitOfWork` in milliseconds while running a smaller integration suite (`run_contract_suite`) against `SqliteUnitOfWork` / PostgreSQL to prove behavioral parity (LSP).
3. **Migrating storage engines or ORMs cleanly**: Keeping SQLite/PostgreSQL/SQLAlchemy sessions encapsulated inside `SqliteUnitOfWork` so domain services never import ORM models or raw SQL drivers.

---

## 4. When not to use it
- **Simple read-only reporting or analytical queries (CQRS read side)**: Complex `JOIN` / `GROUP BY` dashboard queries do not map cleanly to per-aggregate Repositories—run explicit read-only SQL queries/DTOs directly for reporting instead of loading 50,000 entities into Python objects.
- **Thin CRUD apps where an ORM session already *is* your UoW**: Frameworks like SQLAlchemy (`Session` / `sessionmaker`) and Django (`transaction.atomic()`) already implement Identity Map + Unit of Work internally. Wrapping SQLAlchemy in a thin pass-through layer adds value only when you genuinely have rich domain logic you want decoupled from the ORM.

---

## 5. Trade-offs

| Dimension | Repository + Unit of Work | Separate Auto-Committing Repositories | Direct SQL / ORM in Service |
| :--- | :--- | :--- | :--- |
| Multi-repository atomicity | Guaranteed — single transaction boundary | Broken — partial commits on mid-flow crash | Possible, but couples service directly to DB driver |
| Unit testing speed | Milliseconds via `InMemoryUnitOfWork` | Fast, but fails to test rollback boundaries | Slower — requires real DB or heavy mocking |
| Boilerplate | Higher (Protocols + UoW + adapter classes) | Medium | Lowest |
| Complex reporting queries | Awkward (pair with CQRS read queries) | Awkward | Natural and fast |

---

## 6. What goes wrong
1. **Putting `commit()` inside individual Repository methods**: If `AccountRepository.update()` calls `conn.commit()`, then debiting Alice commits *before* crediting Bob—a crash between the two permanently destroys money!
   - *Fix*: Repositories **never** commit; only the enclosing `UnitOfWork.commit()` commits after the entire use case succeeds.
2. **Auto-committing on `__exit__` instead of auto-rolling back**: Some wrappers implicitly commit on normal block exit, accidentally persisting partial state if a function returns early on an error path.
   - *Fix*: Require explicit `uow.commit()`; `__exit__` always calls `rollback()` if `not self._committed` or an exception was raised.
3. **Fake `InMemoryUnitOfWork` that doesn't actually roll back or check versions**: A naive test fake that mutates a shared dict directly in `update()` passes happy-path tests while hiding real rollback bugs and lost-update races!
   - *Fix*: Make `InMemoryUnitOfWork` stage writes on a snapshot copy and validate optimistic `version` checks in `commit()`, and verify both fake and real SQL UoW with the exact same contract test suite.
4. **Holding a DB transaction open across external HTTP calls**: Opening `with uow:` and calling a slow payment or email API before `uow.commit()` holds database row locks and connection-pool slots for seconds, causing cascading connection starvation.
   - *Fix*: Keep UoW transactions short and DB-only; write an `OutboxEvent` inside the UoW and execute external network calls asynchronously *after* `commit()`.

---

## 7. Interview questions

1. **Why do you need Unit of Work if you already have the Repository pattern?**
   - *Answer*: A Repository abstracts persistence for *one* aggregate (`AccountRepository`), whereas a single business use case often updates *two* aggregates or an aggregate plus an `OutboxRepository` atomically. Without a Unit of Work sharing one connection/transaction across both repositories, each repository would commit separately and leave partial writes on failure.
   - *Follow-up*: Why should `AccountRepository` never have its own `.commit()` method? Because a repository does not know whether the caller's business transaction is finished; committing inside the repository breaks multi-step atomicity.

2. **How does optimistic locking (`WHERE account_id = ? AND version = ?`) prevent lost updates, and when would you pick pessimistic locking (`SELECT ... FOR UPDATE`) instead?**
   - *Answer*: Optimistic locking lets transactions read without holding row locks and verifies `version` at `UPDATE` time (`rowcount == 0` -> `ConcurrencyConflictError`), which excels when conflicts are rare. **Pessimistic locking** (`SELECT ... FOR UPDATE`) locks the row upfront—better under **heavy contention on hot accounts** (like a single flash-sale inventory row or platform settlement wallet) where optimistic locking would suffer repeated retry storms.
   - *Follow-up*: What lock-ordering rule applies if you use `SELECT ... FOR UPDATE` on two accounts (`alice` and `bob`)? Always lock rows in deterministic `account_id` order (`ORDER BY account_id`) so opposite-direction transfers never trigger database deadlocks!

3. **How do you prevent `InMemoryUnitOfWork` from drifting away from `SqliteUnitOfWork` / PostgreSQL behavior?**
   - *Answer*: Maintain a shared **contract test suite** (`run_contract_suite(uow_factory)`) testing atomic commits, mid-transaction rollbacks, forgotten-commit auto-rollback, isolation, and `ConcurrencyConflictError`, and execute it against *both* the in-memory fake and the real database UoW in CI.
   - *Follow-up*: What database behaviors are still hard to simulate in memory? Query planner performance, complex foreign-key cascades, serialization anomalies (`SERIALIZABLE` vs. `REPEATABLE READ`), and lock timeouts—always keep targeted integration tests against the real DB engine for those.

4. **How does the Transactional Outbox pattern fit into Unit of Work?**
   - *Answer*: Inside the same `with uow:` block that debits Alice and credits Bob, `uow.outbox.add(OutboxEvent(...))` inserts the event into an `outbox` table in the exact same SQL transaction. A background relay process polls or streams (`CDC`) committed outbox rows to Kafka/SQS—guaranteeing at-least-once event delivery without dual-write inconsistencies.
   - *Follow-up*: Because the outbox guarantees *at-least-once* delivery, what must downstream consumers do? Deduplicate by `event_id` (idempotent consumers).

5. **In Python with SQLAlchemy, isn't `Session` already a Unit of Work?**
   - *Answer*: Yes—SQLAlchemy's `Session` implements Unit of Work and Identity Map out of the box (tracking dirty objects and flushing in one transaction). Wrapping `Session` in a thin `SqlAlchemyUnitOfWork` is still useful in large domain-driven codebases to keep domain services decoupled from SQLAlchemy imports and testable with `InMemoryUnitOfWork`, while in smaller CRUD services using `Session` directly avoids unnecessary indirection.
   - *Follow-up*: What is the **Identity Map** pattern (also from Fowler's PoEAA) that often pairs with Unit of Work? Ensuring that loading `account_id="alice"` twice inside the same transaction returns the same in-memory object instance so two parts of a transaction never see conflicting copies of the same row.
