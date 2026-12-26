"""
Repository & Unit of Work Patterns (Enterprise / PoEAA) - SDE-III Implementation
Scenario: Wallet Transfer + Transactional Outbox across two Repositories.

Demonstrates:
1. Repository Pattern: hides persistence details behind domain-oriented
   Protocols (`AccountRepository`, `OutboxRepository`).
2. Unit of Work Pattern: groups writes across multiple repositories into one
   atomic transaction with automatic rollback on exception or forgotten commit,
   plus optimistic concurrency control (`version` checks).
3. Both an `InMemoryUnitOfWork` (for millisecond unit tests) and a real stdlib
   `SqliteUnitOfWork` passing the exact same behavioral contract suite.
"""

from __future__ import annotations
from dataclasses import dataclass
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple


class PersistenceError(Exception):
    """Base error for repository and unit-of-work operations."""


class AccountNotFoundError(PersistenceError):
    """Raised when an account does not exist."""


class DuplicateAccountError(PersistenceError):
    """Raised when creating an account ID that already exists."""


class ConcurrencyConflictError(PersistenceError):
    """Raised when an optimistic version check fails due to a concurrent write."""


class DuplicateEventError(PersistenceError):
    """Raised when an outbox event id was already used (a repeated request)."""


class TransferError(Exception):
    """Raised on invalid transfer inputs or insufficient balance."""


# --- Domain Entities ----------------------------------------------------------

@dataclass(frozen=True)
class Account:
    account_id: str
    balance_cents: int
    version: int = 1


@dataclass(frozen=True)
class OutboxEvent:
    event_id: str
    event_type: str
    payload: str


# --- Domain-Owned Protocols ---------------------------------------------------

class AccountRepository(Protocol):
    def add(self, account: Account) -> None: ...
    def get(self, account_id: str) -> Optional[Account]: ...
    def update(self, account: Account, *, expected_version: int) -> Account: ...


class OutboxRepository(Protocol):
    def add(self, event: OutboxEvent) -> None: ...
    def list_all(self) -> Tuple[OutboxEvent, ...]: ...


class UnitOfWork(Protocol):
    accounts: AccountRepository
    outbox: OutboxRepository

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def __enter__(self) -> UnitOfWork: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None: ...


# --- 1. In-Memory Implementation (for fast, isolated unit tests) --------------

class InMemoryDatabase:
    """Shared committed state with snapshot-isolated transactions and optimistic locking."""

    def __init__(self) -> None:
        self.accounts: Dict[str, Account] = {}
        self.outbox: List[OutboxEvent] = []
        self.lock = threading.Lock()


class _InMemoryAccountRepo:
    def __init__(self, staged_accounts: Dict[str, Account], updates: List[Tuple[Account, int]], inserts: List[Account]) -> None:
        self._staged = staged_accounts
        self._updates = updates
        self._inserts = inserts

    def add(self, account: Account) -> None:
        if account.account_id in self._staged:
            raise DuplicateAccountError(f"account '{account.account_id}' already exists")
        self._staged[account.account_id] = account
        self._inserts.append(account)

    def get(self, account_id: str) -> Optional[Account]:
        return self._staged.get(account_id)

    def update(self, account: Account, *, expected_version: int) -> Account:
        current = self._staged.get(account.account_id)
        if current is None:
            raise AccountNotFoundError(f"account '{account.account_id}' not found")
        if current.version != expected_version:
            raise ConcurrencyConflictError(
                f"account '{account.account_id}' expected version {expected_version}, found {current.version}"
            )
        bumped = Account(account.account_id, account.balance_cents, expected_version + 1)
        self._staged[account.account_id] = bumped
        self._updates.append((bumped, expected_version))
        return bumped


class _InMemoryOutboxRepo:
    def __init__(self, staged_events: List[OutboxEvent], inserts: List[OutboxEvent]) -> None:
        self._staged = staged_events
        self._inserts = inserts

    def add(self, event: OutboxEvent) -> None:
        if any(e.event_id == event.event_id for e in self._staged):
            raise DuplicateEventError(f"event '{event.event_id}' already exists")
        self._staged.append(event)
        self._inserts.append(event)

    def list_all(self) -> Tuple[OutboxEvent, ...]:
        return tuple(self._staged)


class InMemoryUnitOfWork:
    """
    Snapshot-isolated in-memory Unit of Work.
    Staged writes stay invisible to other transactions until commit(); exiting
    without commit() or raising an exception discards all staged writes.
    """

    def __init__(self, db: InMemoryDatabase) -> None:
        self._db = db
        self._committed = False
        self._staged_accounts: Dict[str, Account] = {}
        self._staged_outbox: List[OutboxEvent] = []
        self._inserts: List[Account] = []
        self._updates: List[Tuple[Account, int]] = []
        self._outbox_inserts: List[OutboxEvent] = []
        self.accounts: AccountRepository = _InMemoryAccountRepo({}, [], [])
        self.outbox: OutboxRepository = _InMemoryOutboxRepo([], [])

    def __enter__(self) -> InMemoryUnitOfWork:
        self._committed = False
        with self._db.lock:
            self._staged_accounts = dict(self._db.accounts)
            self._staged_outbox = list(self._db.outbox)
        self._inserts = []
        self._updates = []
        self._outbox_inserts = []
        self.accounts = _InMemoryAccountRepo(self._staged_accounts, self._updates, self._inserts)
        self.outbox = _InMemoryOutboxRepo(self._staged_outbox, self._outbox_inserts)
        return self

    def commit(self) -> None:
        if self._committed:
            raise PersistenceError("unit of work already committed")
        with self._db.lock:
            # Verify all inserts and optimistic version checks against live committed state.
            for acc in self._inserts:
                if acc.account_id in self._db.accounts:
                    raise DuplicateAccountError(f"account '{acc.account_id}' already exists")
            # One account may be changed several times in this unit of work:
            # compare only the version it had when we FIRST read it.
            inserted = {acc.account_id for acc in self._inserts}
            first_versions: Dict[str, int] = {}
            for bumped, expected_ver in self._updates:
                first_versions.setdefault(bumped.account_id, expected_ver)
            used = {e.event_id for e in self._db.outbox}
            for event in self._outbox_inserts:
                if event.event_id in used:
                    raise DuplicateEventError(f"event '{event.event_id}' already exists")
            for account_id, expected_ver in first_versions.items():
                if account_id in inserted:
                    continue
                live = self._db.accounts.get(account_id)
                if live is None:
                    raise AccountNotFoundError(f"account '{account_id}' not found")
                if live.version != expected_ver:
                    raise ConcurrencyConflictError(
                        f"concurrent update on '{account_id}': expected v{expected_ver}, live v{live.version}"
                    )
            # Apply all writes atomically.
            for acc in self._inserts:
                self._db.accounts[acc.account_id] = acc
            for bumped, _ in self._updates:
                self._db.accounts[bumped.account_id] = bumped
            self._db.outbox.extend(self._outbox_inserts)
            self._committed = True

    def rollback(self) -> None:
        self._staged_accounts.clear()
        self._staged_outbox.clear()
        self._inserts.clear()
        self._updates.clear()
        self._outbox_inserts.clear()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None or not self._committed:
            self.rollback()


# --- 2. SQLite Implementation (real SQL transactions using stdlib sqlite3) ----

def init_sqlite_schema(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        # WAL mode allows concurrent readers without blocking a writer's COMMIT.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                balance_cents INTEGER NOT NULL,
                version INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


class _SqliteAccountRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, account: Account) -> None:
        try:
            self._conn.execute(
                "INSERT INTO accounts (account_id, balance_cents, version) VALUES (?, ?, ?)",
                (account.account_id, account.balance_cents, account.version),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateAccountError(f"account '{account.account_id}' already exists") from exc

    def get(self, account_id: str) -> Optional[Account]:
        row = self._conn.execute(
            "SELECT account_id, balance_cents, version FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        return None if row is None else Account(row[0], row[1], row[2])

    def update(self, account: Account, *, expected_version: int) -> Account:
        new_version = expected_version + 1
        try:
            cur = self._conn.execute(
                "UPDATE accounts SET balance_cents = ?, version = ? WHERE account_id = ? AND version = ?",
                (account.balance_cents, new_version, account.account_id, expected_version),
            )
        except sqlite3.OperationalError as exc:
            # In WAL mode, upgrading a stale read snapshot to a write raises SQLITE_BUSY_SNAPSHOT.
            raise ConcurrencyConflictError(
                f"snapshot conflict updating '{account.account_id}': {exc}"
            ) from exc
        if cur.rowcount == 0:
            exists = self.get(account.account_id)
            if exists is None:
                raise AccountNotFoundError(f"account '{account.account_id}' not found")
            raise ConcurrencyConflictError(
                f"concurrent update on '{account.account_id}': expected v{expected_version}, live v{exists.version}"
            )
        return Account(account.account_id, account.balance_cents, new_version)


class _SqliteOutboxRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, event: OutboxEvent) -> None:
        try:
            self._conn.execute(
                "INSERT INTO outbox (event_id, event_type, payload) VALUES (?, ?, ?)",
                (event.event_id, event.event_type, event.payload),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateEventError(f"event '{event.event_id}' already exists") from exc

    def list_all(self) -> Tuple[OutboxEvent, ...]:
        rows = self._conn.execute("SELECT event_id, event_type, payload FROM outbox").fetchall()
        return tuple(OutboxEvent(r[0], r[1], r[2]) for r in rows)


class SqliteUnitOfWork:
    """Real SQL Unit of Work with explicit transaction lifecycle and auto-rollback."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._committed = False
        self.accounts: AccountRepository
        self.outbox: OutboxRepository

    def __enter__(self) -> SqliteUnitOfWork:
        self._conn = sqlite3.connect(self._db_path, isolation_level=None)
        self._conn.execute("BEGIN")
        self._committed = False
        self.accounts = _SqliteAccountRepo(self._conn)
        self.outbox = _SqliteOutboxRepo(self._conn)
        return self

    def commit(self) -> None:
        assert self._conn is not None
        self._conn.execute("COMMIT")
        self._committed = True

    def rollback(self) -> None:
        if self._conn is not None and self._conn.in_transaction:
            self._conn.execute("ROLLBACK")

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is not None or not self._committed:
                self.rollback()
        finally:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


# --- Domain Service (Persistence-Agnostic) ------------------------------------

def transfer_funds(
    uow_factory: Callable[[], UnitOfWork],
    from_id: str,
    to_id: str,
    amount_cents: int,
    transfer_id: str,
    *,
    after_debit_hook: Optional[Callable[[], None]] = None,
) -> None:
    if isinstance(amount_cents, bool) or amount_cents <= 0:
        raise TransferError("amount_cents must be > 0")
    if from_id == to_id:
        raise TransferError("cannot transfer to the same account")

    with uow_factory() as uow:
        src = uow.accounts.get(from_id)
        dst = uow.accounts.get(to_id)
        if src is None:
            raise AccountNotFoundError(from_id)
        if dst is None:
            raise AccountNotFoundError(to_id)
        if src.balance_cents < amount_cents:
            raise TransferError("insufficient funds")

        uow.accounts.update(
            Account(src.account_id, src.balance_cents - amount_cents, src.version),
            expected_version=src.version,
        )
        if after_debit_hook is not None:
            after_debit_hook()
        uow.accounts.update(
            Account(dst.account_id, dst.balance_cents + amount_cents, dst.version),
            expected_version=dst.version,
        )
        uow.outbox.add(
            OutboxEvent(transfer_id, "FUNDS_TRANSFERRED", f"{from_id}->{to_id}:{amount_cents}")
        )
        uow.commit()


def run_contract_suite(uow_factory: Callable[[], UnitOfWork]) -> None:
    """Runs identical transactional & concurrency checks against any UnitOfWork implementation."""
    with uow_factory() as uow:
        uow.accounts.add(Account("alice", 10_000))
        uow.accounts.add(Account("bob", 5_000))
        uow.commit()

    # 1. Atomic transfer commits both accounts + outbox event together
    transfer_funds(uow_factory, "alice", "bob", 2_500, "tx-1")
    with uow_factory() as uow:
        alice = uow.accounts.get("alice")
        bob = uow.accounts.get("bob")
        assert alice is not None and alice.balance_cents == 7_500 and alice.version == 2
        assert bob is not None and bob.balance_cents == 7_500 and bob.version == 2
        assert len(uow.outbox.list_all()) == 1

    # 2. Edge case: crash AFTER debiting alice rolls back alice's debit & writes NO outbox event
    def crash_mid_transfer() -> None:
        raise RuntimeError("simulated mid-transaction failure")

    try:
        transfer_funds(uow_factory, "alice", "bob", 1_000, "tx-2", after_debit_hook=crash_mid_transfer)
        raise AssertionError("mid-transfer failure must raise")
    except RuntimeError:
        pass

    with uow_factory() as uow:
        alice = uow.accounts.get("alice")
        bob = uow.accounts.get("bob")
        assert alice is not None and alice.balance_cents == 7_500
        assert bob is not None and bob.balance_cents == 7_500
        assert len(uow.outbox.list_all()) == 1

    # 3. Edge case: exiting `with uow:` without calling commit() auto-rolls back
    with uow_factory() as uow:
        alice = uow.accounts.get("alice")
        assert alice is not None
        uow.accounts.update(Account("alice", 0, alice.version), expected_version=alice.version)
        # intentionally forgot uow.commit()!
    with uow_factory() as uow:
        alice = uow.accounts.get("alice")
        assert alice is not None and alice.balance_cents == 7_500

    # 4. Edge case: optimistic locking catches stale-version write & isolation hides uncommitted writes
    with uow_factory() as uow1:
        a1 = uow1.accounts.get("alice")
        assert a1 is not None
        # Concurrent tx2 reads alice BEFORE uow1 commits, updates and commits first
        with uow_factory() as uow2:
            a2 = uow2.accounts.get("alice")
            assert a2 is not None and a2.version == a1.version
            uow2.accounts.update(Account("alice", a2.balance_cents + 100, a2.version), expected_version=a2.version)
            uow2.commit()

        # Now uow1 tries to update using stale version a1.version -> must fail with ConcurrencyConflictError!
        try:
            uow1.accounts.update(Account("alice", a1.balance_cents - 100, a1.version), expected_version=a1.version)
            uow1.commit()
            raise AssertionError("stale version update must raise ConcurrencyConflictError")
        except ConcurrencyConflictError:
            pass

    with uow_factory() as uow:
        alice = uow.accounts.get("alice")
        assert alice is not None and alice.balance_cents == 7_600

    # Regression: a repeated transfer id must not move the money twice
    try:
        transfer_funds(uow_factory, "alice", "bob", 2_500, "tx-1")
        raise AssertionError("repeated transfer id must be refused")
    except DuplicateEventError:
        pass

    # Regression: insert then update, and two updates, in one unit of work
    with uow_factory() as uow:
        uow.accounts.add(Account("carol", 10))
        first = uow.accounts.update(Account("carol", 7, 1), expected_version=1)
        uow.accounts.update(Account("carol", 4, first.version), expected_version=first.version)
        uow.commit()
    with uow_factory() as uow:
        carol = uow.accounts.get("carol")
        assert carol is not None and carol.balance_cents == 4
        bumped = uow.accounts.update(Account("carol", 3, carol.version), expected_version=carol.version)
        uow.accounts.update(Account("carol", 2, bumped.version), expected_version=bumped.version)
        uow.commit()
    with uow_factory() as uow:
        carol = uow.accounts.get("carol")
        assert carol is not None and carol.balance_cents == 2

    # 5. Edge case: self-transfer and non-positive amounts fail cleanly
    for bad in (
        lambda: transfer_funds(uow_factory, "alice", "alice", 100, "tx-bad1"),
        lambda: transfer_funds(uow_factory, "alice", "bob", 0, "tx-bad2"),
        lambda: transfer_funds(uow_factory, "alice", "bob", -50, "tx-bad3"),
    ):
        try:
            bad()
            raise AssertionError("invalid transfer must fail")
        except TransferError:
            pass


if __name__ == "__main__":
    import os
    import tempfile

    # Verify InMemoryUnitOfWork
    mem_db = InMemoryDatabase()
    run_contract_suite(lambda: InMemoryUnitOfWork(mem_db))

    # Verify real SQLiteUnitOfWork passes the exact same contract suite
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = os.path.join(tmpdir, "ledger.db")
        init_sqlite_schema(db_file)
        run_contract_suite(lambda: SqliteUnitOfWork(db_file))

    print("Repository & Unit of Work patterns verified (InMemory + SQLite)!")
