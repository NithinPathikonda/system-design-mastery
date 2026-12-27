"""
Transactional Key-Value Store - SDE-III Machine Coding Solution

Highlights:
- MVCC-style Snapshot Isolation with Optimistic Concurrency Control (First-Committer-Wins)
  and optional Serializable isolation (read-set validation at commit).
- Nested transactions (savepoint overlay stack) inside any transaction handle.
- Version tombstones catch concurrent delete-vs-update races.
- Optional per-key TTL and transaction deadlines via an injectable monotonic clock.
- Idempotent commits (safe retries, conflict detection) and lock-free, fault-isolated
  post-commit listeners.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, TypeVar

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class KVStoreError(Exception):
    """Base error for transactional KV store."""


class InvalidKeyError(KVStoreError):
    """Raised when a key or TTL argument is invalid."""


class TransactionClosedError(KVStoreError):
    """Raised when operating on an already committed or rolled-back transaction."""


class WriteConflictError(KVStoreError):
    """Raised when optimistic validation fails due to a concurrent commit."""


class TransactionTimeoutError(KVStoreError):
    """Raised when a transaction exceeds its configured deadline."""


class IdempotencyConflictError(KVStoreError):
    """Raised when an idempotency key is reused with different writes."""


# ---------------------------------------------------------------------------
# Internal & Public Data Models
# ---------------------------------------------------------------------------


_DELETED = object()
_MISSING = object()
T = TypeVar("T")


class IsolationLevel(Enum):
    SNAPSHOT = auto()       # First-Committer-Wins on write-set
    SERIALIZABLE = auto()   # Validates both read-set and write-set at commit


class TxState(Enum):
    ACTIVE = auto()
    COMMITTED = auto()
    ROLLED_BACK = auto()


@dataclass(frozen=True)
class _Entry:
    value: Any              # _DELETED sentinel for tombstones
    expires_at: float | None
    version: int


@dataclass(frozen=True)
class _PendingOp:
    value: Any              # _DELETED sentinel for delete
    ttl_s: float | None
    expires_at: float | None


@dataclass(frozen=True)
class CommitResult:
    commit_seq: int
    keys_written: frozenset[str]
    keys_deleted: frozenset[str]


CommitListener = Callable[[CommitResult], None]
ListenerErrorHook = Callable[[CommitListener, Exception], None]


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not key:
        raise InvalidKeyError("key must be a non-empty string")


def _validate_ttl(ttl_s: float | None) -> None:
    if ttl_s is not None and (isinstance(ttl_s, bool) or ttl_s <= 0):
        raise InvalidKeyError("ttl_s must be > 0 when provided")


def _is_expired(expires_at: float | None, now: float) -> bool:
    return expires_at is not None and now >= expires_at


def _freeze_fingerprint(ops: dict[str, _PendingOp]) -> str:
    # Deterministic fingerprint over sorted keys, op kind, value repr, and requested ttl_s
    # (uses requested ttl_s rather than expires_at so retries after clock tick match).
    parts: list[str] = []
    for k in sorted(ops):
        op = ops[k]
        if op.value is _DELETED:
            parts.append(f"D:{k}")
        else:
            parts.append(f"S:{k}={type(op.value).__qualname__}:{op.value!r}@ttl={op.ttl_s!r}")
    return "|".join(parts)


# ---------------------------------------------------------------------------
# Transaction Handle
# ---------------------------------------------------------------------------


class Transaction:
    """Isolated transaction handle supporting nested begin/commit/rollback layers."""

    def __init__(
        self,
        store: TransactionalKVStore,
        snapshot_seq: int,
        snapshot: dict[str, _Entry],
        isolation: IsolationLevel,
        deadline: float | None,
    ) -> None:
        self._store = store
        self._snapshot_seq = snapshot_seq
        self._snapshot = snapshot
        self._isolation = isolation
        self._deadline = deadline
        self._state = TxState.ACTIVE
        self._layers: list[dict[str, _PendingOp]] = [{}]
        self._read_keys: set[str] = set()
        self._tx_lock = threading.Lock()
        self._commit_result: CommitResult | None = None

    @property
    def state(self) -> TxState:
        with self._tx_lock:
            return self._state

    @property
    def depth(self) -> int:
        with self._tx_lock:
            return len(self._layers) if self._state is TxState.ACTIVE else 0

    def _ensure_active_locked(self) -> None:
        if self._state is not TxState.ACTIVE:
            raise TransactionClosedError(f"transaction is already {self._state.name}")
        if self._deadline is not None and self._store._clock() >= self._deadline:
            self._state = TxState.ROLLED_BACK
            self._layers.clear()
            raise TransactionTimeoutError("transaction exceeded deadline")

    def begin(self) -> int:
        """Start a nested transaction (savepoint) and return the new nesting depth."""
        with self._tx_lock:
            self._ensure_active_locked()
            self._layers.append({})
            return len(self._layers)

    def get(self, key: str, default: Any = None) -> Any:
        _validate_key(key)
        with self._tx_lock:
            self._ensure_active_locked()
            now = self._store._clock()
            # Check local overlays from innermost to outermost
            for layer in reversed(self._layers):
                if key in layer:
                    op = layer[key]
                    if op.value is _DELETED or _is_expired(op.expires_at, now):
                        return default
                    return copy.deepcopy(op.value)
            # Fall back to snapshot; record key in read-set for serializable validation
            self._read_keys.add(key)
            entry = self._snapshot.get(key)
            if entry is None or entry.value is _DELETED or _is_expired(entry.expires_at, now):
                return default
            return copy.deepcopy(entry.value)

    def exists(self, key: str) -> bool:
        return self.get(key, _MISSING) is not _MISSING

    def set(self, key: str, value: Any, ttl_s: float | None = None) -> None:
        _validate_key(key)
        _validate_ttl(ttl_s)
        stored_value = copy.deepcopy(value)
        with self._tx_lock:
            self._ensure_active_locked()
            expires_at = None if ttl_s is None else self._store._clock() + ttl_s
            self._layers[-1][key] = _PendingOp(stored_value, ttl_s, expires_at)

    def delete(self, key: str) -> None:
        _validate_key(key)
        with self._tx_lock:
            self._ensure_active_locked()
            self._layers[-1][key] = _PendingOp(_DELETED, None, None)

    def rollback(self) -> None:
        """Roll back the innermost nested layer, or abort the entire transaction at depth 1."""
        with self._tx_lock:
            if self._state is TxState.ROLLED_BACK:
                return
            if self._state is TxState.COMMITTED:
                raise TransactionClosedError("cannot roll back a committed transaction")
            if len(self._layers) > 1:
                self._layers.pop()
            else:
                self._layers.clear()
                self._state = TxState.ROLLED_BACK

    def commit(self, idempotency_key: str | None = None) -> CommitResult | None:
        """
        If inside a nested layer (depth > 1), merges writes into the parent layer and
        returns None. At depth 1, atomically validates and commits to the store.
        """
        if idempotency_key is not None and not idempotency_key:
            raise InvalidKeyError("idempotency_key must be non-empty when provided")

        listeners_to_notify: list[CommitListener] = []
        with self._tx_lock:
            if self._state is TxState.COMMITTED:
                if idempotency_key is not None and self._commit_result is not None:
                    # Delegate to store idempotency check so mismatched retries still error.
                    return self._store._lookup_idempotent_commit(
                        idempotency_key, self._commit_result
                    )
                raise TransactionClosedError("transaction is already COMMITTED")
            self._ensure_active_locked()
            if len(self._layers) > 1:
                inner = self._layers.pop()
                self._layers[-1].update(inner)
                return None

            ops = dict(self._layers[0])
            read_keys = frozenset(self._read_keys)

            try:
                result, listeners_to_notify = self._store._commit_tx(
                    snapshot_seq=self._snapshot_seq,
                    isolation=self._isolation,
                    ops=ops,
                    read_keys=read_keys,
                    idempotency_key=idempotency_key,
                )
            except Exception:
                self._state = TxState.ROLLED_BACK
                self._layers.clear()
                raise

            self._state = TxState.COMMITTED
            self._commit_result = result
            self._layers.clear()

        # Notify commit listeners outside BOTH self._tx_lock and self._store._lock.
        self._store._notify_listeners(result, listeners_to_notify)
        return result


# ---------------------------------------------------------------------------
# Transactional Key-Value Store
# ---------------------------------------------------------------------------


class TransactionalKVStore:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._clock = clock
        self._on_listener_error = on_listener_error
        self._lock = threading.Lock()
        self._commit_seq = 0
        self._data: dict[str, _Entry] = {}
        # idempotency_key -> (write_fingerprint, CommitResult)
        self._idempotency: dict[str, tuple[str, CommitResult]] = {}
        self._listeners: list[CommitListener] = []
        self._run_outputs: dict[str, tuple[str, Any, CommitResult]] = {}

    def add_commit_listener(self, listener: CommitListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def begin(
        self,
        isolation: IsolationLevel = IsolationLevel.SNAPSHOT,
        timeout_s: float | None = None,
    ) -> Transaction:
        if timeout_s is not None and (isinstance(timeout_s, bool) or timeout_s <= 0):
            raise InvalidKeyError("timeout_s must be > 0 when provided")
        with self._lock:
            snapshot_seq = self._commit_seq
            # Shallow copy of immutable _Entry records gives a frozen snapshot view
            snapshot = dict(self._data)
        deadline = None if timeout_s is None else self._clock() + timeout_s
        return Transaction(self, snapshot_seq, snapshot, isolation, deadline)

    def get(self, key: str, default: Any = None) -> Any:
        _validate_key(key)
        with self._lock:
            entry = self._data.get(key)
            if entry is None or entry.value is _DELETED or _is_expired(entry.expires_at, self._clock()):
                return default
            return copy.deepcopy(entry.value)

    def exists(self, key: str) -> bool:
        return self.get(key, _MISSING) is not _MISSING

    def set(
        self,
        key: str,
        value: Any,
        ttl_s: float | None = None,
        idempotency_key: str | None = None,
    ) -> CommitResult:
        tx = self.begin()
        tx.set(key, value, ttl_s=ttl_s)
        res = tx.commit(idempotency_key=idempotency_key)
        assert res is not None
        return res

    def delete(self, key: str, idempotency_key: str | None = None) -> CommitResult:
        tx = self.begin()
        tx.delete(key)
        res = tx.commit(idempotency_key=idempotency_key)
        assert res is not None
        return res

    def run_in_tx(
        self,
        fn: Callable[[Transaction], T],
        isolation: IsolationLevel = IsolationLevel.SNAPSHOT,
        timeout_s: float | None = None,
        idempotency_key: str | None = None,
        request: str | None = None,
    ) -> tuple[T, CommitResult]:
        """Run user callback outside store lock, commit on success, roll back on error."""
        if idempotency_key is not None and not request:
            # fn cannot be compared, so the caller must say what the request was.
            raise InvalidKeyError("request is required with idempotency_key in run_in_tx")
        if idempotency_key is not None:
            done = self._lookup_run(idempotency_key, request)
            if done is not None:
                return done
        tx = self.begin(isolation=isolation, timeout_s=timeout_s)
        try:
            output = fn(tx)
            commit_res = tx.commit(idempotency_key=idempotency_key)
            assert commit_res is not None
            if idempotency_key is not None:
                assert request is not None
                with self._lock:
                    self._run_outputs.setdefault(
                        idempotency_key, (request, copy.deepcopy(output), commit_res)
                    )
                saved = self._lookup_run(idempotency_key, request)
                assert saved is not None
                return saved
            return (output, commit_res)
        except Exception as exc:
            if tx.state is TxState.ACTIVE:
                tx.rollback()
            if idempotency_key is not None and isinstance(
                exc, (IdempotencyConflictError, WriteConflictError)
            ):
                # A concurrent call for the same request may have won.
                done = self._lookup_run(idempotency_key, request)
                if done is not None:
                    return done
            raise

    def _lookup_run(self, key: str, request: str | None) -> tuple[Any, CommitResult] | None:
        with self._lock:
            done = self._run_outputs.get(key)
        if done is None:
            return None
        if done[0] != request:
            raise IdempotencyConflictError(f"idempotency_key '{key}' reused for another request")
        return (copy.deepcopy(done[1]), done[2])

    def _lookup_idempotent_commit(
        self,
        idempotency_key: str,
        expected: CommitResult,
    ) -> CommitResult:
        with self._lock:
            seen = self._idempotency.get(idempotency_key)
            if seen is None or seen[1] != expected:
                raise IdempotencyConflictError(
                    f"idempotency_key '{idempotency_key}' does not match this committed transaction"
                )
            return seen[1]

    def _commit_tx(
        self,
        snapshot_seq: int,
        isolation: IsolationLevel,
        ops: dict[str, _PendingOp],
        read_keys: frozenset[str],
        idempotency_key: str | None,
    ) -> tuple[CommitResult, list[CommitListener]]:
        fingerprint = _freeze_fingerprint(ops)

        with self._lock:
            if idempotency_key is not None:
                seen = self._idempotency.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fingerprint:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different writes"
                        )
                    return seen[1], []

            # Validate conflict set atomically with commit under self._lock
            keys_to_check = set(ops.keys())
            if isolation is IsolationLevel.SERIALIZABLE:
                keys_to_check |= set(read_keys)

            for key in keys_to_check:
                current = self._data.get(key)
                if current is not None and current.version > snapshot_seq:
                    raise WriteConflictError(
                        f"conflict on key '{key}' (version {current.version} > snapshot {snapshot_seq})"
                    )

            self._commit_seq += 1
            new_seq = self._commit_seq
            written: set[str] = set()
            deleted: set[str] = set()

            for key, op in ops.items():
                if op.value is _DELETED:
                    # Keep tombstone with new_seq so concurrent updates detect delete-write conflicts
                    self._data[key] = _Entry(_DELETED, None, new_seq)
                    deleted.add(key)
                else:
                    self._data[key] = _Entry(copy.deepcopy(op.value), op.expires_at, new_seq)
                    written.add(key)

            result = CommitResult(
                commit_seq=new_seq,
                keys_written=frozenset(written),
                keys_deleted=frozenset(deleted),
            )
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = (fingerprint, result)
            return result, list(self._listeners)

    def _notify_listeners(
        self,
        result: CommitResult,
        listeners: list[CommitListener],
    ) -> None:
        for listener in listeners:
            try:
                listener(result)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    store = TransactionalKVStore()
    store.set("n", 0)

    def increment(tx: Transaction) -> int:
        value = tx.get("n") + 1
        tx.set("n", value)
        return value

    first = store.run_in_tx(increment, idempotency_key="k", request="add-1")
    assert store.run_in_tx(increment, idempotency_key="k", request="add-1") == first
    assert store.get("n") == 1
    try:
        store.run_in_tx(increment, idempotency_key="k", request="something-else")
        raise AssertionError("a reused key must not return another request's result")
    except IdempotencyConflictError:
        pass


def _is_held_here(lock: threading.Lock) -> bool:
    """For the checks: does this thread hold `lock`? `lock.locked()` is also true for other threads."""
    if lock.acquire(timeout=1.0):
        lock.release()
        return False
    return True


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    now = [100.0]
    listener_errors: list[Exception] = []
    commit_log: list[CommitResult] = []
    store = TransactionalKVStore(
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )

    def bad_listener(_res: CommitResult) -> None:
        assert not _is_held_here(store._lock), "listener must run outside store lock"
        raise RuntimeError("audit exporter down")

    def good_listener(res: CommitResult) -> None:
        assert not _is_held_here(store._lock), "listener must run outside store lock"
        commit_log.append(res)

    store.add_commit_listener(bad_listener)
    store.add_commit_listener(good_listener)

    print("=== 1. None values, defensive copying, TTL expiration, and isolated listeners ===")
    store.set("nullable", None)
    assert store.exists("nullable") is True
    assert store.get("nullable", "fallback") is None

    payload = {"items": [1, 2]}
    store.set("bag", payload)
    payload["items"].append(999)  # mutating caller's dict must not corrupt store
    got = store.get("bag")
    assert got == {"items": [1, 2]}
    got["items"].append(888)      # mutating returned dict must not corrupt store
    assert store.get("bag") == {"items": [1, 2]}

    store.set("temp", "alive", ttl_s=10.0)
    assert store.get("temp") == "alive"
    now[0] += 10.0
    assert store.get("temp") is None and store.exists("temp") is False
    assert len(listener_errors) == 3 and len(commit_log) == 3

    print("=== 2. Nested transactions (savepoint stack) ===")
    tx = store.begin()
    tx.set("a", 1)
    assert tx.begin() == 2
    tx.set("a", 2)
    tx.set("b", 20)
    assert tx.get("a") == 2 and store.get("a") is None  # no dirty read
    tx.rollback()  # discards inner layer only
    assert tx.depth == 1
    assert tx.get("a") == 1 and tx.get("b") is None
    tx.begin()
    tx.set("c", 30)
    assert tx.commit() is None  # merges into outer layer, still not globally visible
    assert store.get("c") is None
    res = tx.commit()
    assert res is not None and store.get("a") == 1 and store.get("c") == 30

    print("=== 3. Snapshot isolation, First-Committer-Wins, and delete-vs-write conflict ===")
    store.set("x", 10)
    t1 = store.begin()
    t2 = store.begin()
    assert t1.get("x") == 10
    t2.set("x", 20)
    t2.commit()
    assert t1.get("x") == 10  # repeatable read on t1's snapshot
    t1.set("x", 30)
    rejects(WriteConflictError, t1.commit)
    assert store.get("x") == 20

    # Delete-vs-write conflict via tombstone version
    store.set("del_me", "v1")
    td1 = store.begin()
    td2 = store.begin()
    assert td1.get("del_me") == "v1"
    td2.delete("del_me")
    td2.commit()
    td1.set("del_me", "resurrect")
    rejects(WriteConflictError, td1.commit)
    assert store.exists("del_me") is False

    print("=== 4. Write skew: allowed under SNAPSHOT, caught under SERIALIZABLE ===")
    store.set("doc_a", 1)
    store.set("doc_b", 1)
    s1 = store.begin(IsolationLevel.SERIALIZABLE)
    s2 = store.begin(IsolationLevel.SERIALIZABLE)
    assert s1.get("doc_a") == 1 and s1.get("doc_b") == 1
    assert s2.get("doc_a") == 1 and s2.get("doc_b") == 1
    s1.set("doc_a", 0)
    s2.set("doc_b", 0)
    s1.commit()
    rejects(WriteConflictError, s2.commit)  # serializable prevents both going to 0
    assert store.get("doc_a") == 0 and store.get("doc_b") == 1

    print("=== 5. Idempotent commit retries (including TTL after clock tick) and conflict rejection ===")
    c1 = store.set("acct", 500, idempotency_key="idem-1")
    c2 = store.set("acct", 500, idempotency_key="idem-1")
    assert c1 == c2  # same CommitResult, no second commit sequence increment
    rejects(IdempotencyConflictError, lambda: store.set("acct", 999, idempotency_key="idem-1"))
    t_ttl1 = store.set("sess", "tok", ttl_s=30.0, idempotency_key="idem-ttl")
    now[0] += 2.0
    t_ttl2 = store.set("sess", "tok", ttl_s=30.0, idempotency_key="idem-ttl")
    assert t_ttl1 == t_ttl2  # clock tick must not break idempotent TTL retry
    rejects(IdempotencyConflictError, lambda: store.set("sess", "tok", ttl_s=60.0, idempotency_key="idem-ttl"))

    print("=== 6. Transaction timeout leaves store healthy for later calls ===")
    t_slow = store.begin(timeout_s=5.0)
    t_slow.set("k_timeout", "stale")
    now[0] += 5.0
    rejects(TransactionTimeoutError, t_slow.commit)
    assert t_slow.state is TxState.ROLLED_BACK
    assert store.get("k_timeout") is None
    # Later transaction succeeds cleanly
    store.set("k_timeout", "fresh")
    assert store.get("k_timeout") == "fresh"

    print("=== 7. run_in_tx executes user callback outside store lock ===")
    def user_fn(handle: Transaction) -> int:
        assert not _is_held_here(store._lock), "user tx callback must never hold store lock"
        val = handle.get("acct")
        handle.set("acct", val + 50)
        return val + 50

    new_val, _ = store.run_in_tx(user_fn, isolation=IsolationLevel.SERIALIZABLE)
    assert new_val == 550 and store.get("acct") == 550

    print("=== 8. Concurrency: 40 threads race to increment one counter with OCC retries ===")
    store.set("counter", 0)
    barrier = threading.Barrier(40)

    def inc_once() -> None:
        barrier.wait()
        while True:
            try:
                store.run_in_tx(
                    lambda h: h.set("counter", h.get("counter") + 1),
                    isolation=IsolationLevel.SERIALIZABLE,
                )
                return
            except WriteConflictError:
                pass

    threads = [threading.Thread(target=inc_once) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.get("counter") == 40

    print("Transactional KV Store verified!")
    _check_review_fixes()
