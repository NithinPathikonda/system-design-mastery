"""
Thread-Safe Connection Pool (HikariCP-lite) - SDE-III Machine Coding Solution

Highlights:
- Generic bounded ConnectionPool[T] using Lock + Condition monitor with LIFO idle reuse.
- Slot reservation under lock + connection creation/validation/reset/close strictly outside lock.
- Clean recovery from acquire() timeouts, factory errors, and failed health checks (zero leaked slots).
- Idempotent ConnectionLease double-release protection and foreign-lease rejection.
- Graceful close() wakes all waiters immediately and closes checked-out connections upon return.
- Fault-isolated metrics/event listener invoked outside all locks.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from typing import Generic, TypeVar

T = TypeVar("T")


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class PoolError(Exception):
    """Base error for connection pool."""


class InvalidConfigError(PoolError):
    """Raised when pool limits or timeouts are invalid."""


class PoolTimeoutError(PoolError):
    """Raised when no connection becomes available before timeout_s."""


class PoolClosedError(PoolError):
    """Raised when acquiring from a closed pool."""


class InvalidLeaseError(PoolError):
    """Raised when releasing a lease that does not belong to this pool."""


# ---------------------------------------------------------------------------
# Public Models & Stats
# ---------------------------------------------------------------------------


class PoolEvent(Enum):
    CREATED = auto()
    ACQUIRED = auto()
    RELEASED = auto()
    DISCARDED = auto()
    TIMEOUT = auto()


@dataclass(frozen=True)
class PoolStats:
    total: int
    idle: int
    in_use: int
    creating: int
    closed: bool


EventListener = Callable[[PoolEvent], None]
ListenerErrorHook = Callable[[EventListener, Exception], None]


@dataclass
class _PooledSlot(Generic[T]):
    slot_id: int
    conn: T
    created_at: float
    last_used_at: float


class ConnectionLease(Generic[T]):
    """Scoped handle to a borrowed connection. Double release is a safe no-op."""

    def __init__(self, pool: ConnectionPool[T], slot: _PooledSlot[T]) -> None:
        self._pool = pool
        self._slot = slot
        self._discard = False
        self._released = False
        self._lease_lock = threading.Lock()

    @property
    def conn(self) -> T:
        with self._lease_lock:
            if self._released:
                raise InvalidLeaseError("connection lease has already been released")
            return self._slot.conn

    def invalidate(self) -> None:
        """Mark this connection broken so it is discarded and closed on release."""
        with self._lease_lock:
            self._discard = True

    def release(self, discard: bool = False) -> None:
        self._pool.release(self, discard=discard)

    def __enter__(self) -> T:
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.release()


# ---------------------------------------------------------------------------
# Generic Thread-Safe Connection Pool
# ---------------------------------------------------------------------------


class ConnectionPool(Generic[T]):
    def __init__(
        self,
        factory: Callable[[], T],
        max_size: int,
        min_idle: int = 0,
        close_fn: Callable[[T], None] | None = None,
        validator: Callable[[T], bool] | None = None,
        reset_fn: Callable[[T], None] | None = None,
        max_idle_s: float | None = None,
        max_lifetime_s: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_event: EventListener | None = None,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(max_size, bool) or max_size <= 0:
            raise InvalidConfigError("max_size must be a positive integer")
        if isinstance(min_idle, bool) or not (0 <= min_idle <= max_size):
            raise InvalidConfigError("min_idle must satisfy 0 <= min_idle <= max_size")
        if max_idle_s is not None and (isinstance(max_idle_s, bool) or max_idle_s <= 0):
            raise InvalidConfigError("max_idle_s must be > 0")
        if max_lifetime_s is not None and (isinstance(max_lifetime_s, bool) or max_lifetime_s <= 0):
            raise InvalidConfigError("max_lifetime_s must be > 0")

        self._factory = factory
        self._max_size = max_size
        self._close_fn = close_fn
        self._validator = validator
        self._reset_fn = reset_fn
        self._max_idle_s = max_idle_s
        self._max_lifetime_s = max_lifetime_s
        self._clock = clock
        self._on_event = on_event
        self._on_listener_error = on_listener_error

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._idle: deque[_PooledSlot[T]] = deque()
        self._in_use: dict[int, _PooledSlot[T]] = {}
        self._total = 0
        self._creating = 0
        self._closed = False
        self._slot_seq = itertools.count(1)

        # Pre-warm min_idle connections outside the lock
        for _ in range(min_idle):
            with self._lock:
                if self._closed or self._total >= self._max_size:
                    break
                self._total += 1
                self._creating += 1
            try:
                conn = self._factory()
            except Exception:
                with self._lock:
                    self._total -= 1
                    self._creating -= 1
                    self._cond.notify()
                self.close()  # do not leak the connections already opened
                raise
            now = self._clock()
            slot = _PooledSlot(next(self._slot_seq), conn, created_at=now, last_used_at=now)
            with self._lock:
                self._creating -= 1
                if self._closed:
                    self._total -= 1
                    close_after = True
                else:
                    self._idle.append(slot)
                    self._cond.notify()
                    close_after = False
            if close_after:
                self._safe_close(conn)
            else:
                self._emit(PoolEvent.CREATED)

    def stats(self) -> PoolStats:
        with self._lock:
            return PoolStats(
                total=self._total,
                idle=len(self._idle),
                in_use=len(self._in_use),
                creating=self._creating,
                closed=self._closed,
            )

    def _emit(self, event: PoolEvent) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event)
        except Exception as exc:
            if self._on_listener_error is not None:
                try:
                    self._on_listener_error(self._on_event, exc)
                except Exception:
                    pass

    def _safe_close(self, conn: T) -> None:
        if self._close_fn is not None:
            try:
                self._close_fn(conn)
            except Exception:
                pass

    def _is_expired(self, slot: _PooledSlot[T], now: float) -> bool:
        if self._max_lifetime_s is not None and (now - slot.created_at) >= self._max_lifetime_s:
            return True
        if self._max_idle_s is not None and (now - slot.last_used_at) >= self._max_idle_s:
            return True
        return False

    def acquire(self, timeout_s: float | None = None) -> ConnectionLease[T]:
        if timeout_s is not None and (isinstance(timeout_s, bool) or timeout_s < 0):
            raise InvalidConfigError("timeout_s must be >= 0 when provided")

        deadline = None if timeout_s is None else time.monotonic() + timeout_s

        while True:
            slot_to_validate: _PooledSlot[T] | None = None
            should_create = False
            timed_out = False
            expired_to_close: list[T] = []

            with self._cond:
                while True:
                    if self._closed:
                        raise PoolClosedError("connection pool is closed")

                    # Drain expired idle connections (close them after releasing lock)
                    now = self._clock()
                    while self._idle:
                        candidate = self._idle.pop()  # LIFO keeps hot connections warm
                        if self._is_expired(candidate, now):
                            self._total -= 1
                            expired_to_close.append(candidate.conn)
                        else:
                            slot_to_validate = candidate
                            break

                    if slot_to_validate is not None:
                        break

                    if self._total < self._max_size:
                        # Reserve capacity atomically before creating connection outside lock
                        self._total += 1
                        self._creating += 1
                        should_create = True
                        break

                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True
                            break
                        self._cond.wait(timeout=remaining)
                    else:
                        self._cond.wait()

            for dead_conn in expired_to_close:
                self._safe_close(dead_conn)
                self._emit(PoolEvent.DISCARDED)

            if timed_out:
                self._emit(PoolEvent.TIMEOUT)
                raise PoolTimeoutError(f"timed out after {timeout_s}s waiting for a connection")

            # Case 1: validate borrowed idle connection strictly outside lock
            if slot_to_validate is not None:
                healthy = True
                if self._validator is not None:
                    try:
                        healthy = bool(self._validator(slot_to_validate.conn))
                    except Exception:
                        healthy = False

                if not healthy:
                    self._safe_close(slot_to_validate.conn)
                    with self._cond:
                        self._total -= 1
                        self._cond.notify()
                    self._emit(PoolEvent.DISCARDED)
                    if deadline is not None and time.monotonic() >= deadline:
                        self._emit(PoolEvent.TIMEOUT)
                        raise PoolTimeoutError(f"timed out after {timeout_s}s replacing unhealthy connection")
                    continue

                with self._cond:
                    if self._closed:
                        self._total -= 1
                        self._cond.notify_all()
                        closed_now = True
                    else:
                        self._in_use[slot_to_validate.slot_id] = slot_to_validate
                        closed_now = False
                if closed_now:
                    self._safe_close(slot_to_validate.conn)
                    raise PoolClosedError("connection pool closed during acquire")
                self._emit(PoolEvent.ACQUIRED)
                return ConnectionLease(self, slot_to_validate)

            # Case 2: create a new connection strictly outside lock
            assert should_create
            try:
                conn = self._factory()
            except Exception:
                with self._cond:
                    self._total -= 1
                    self._creating -= 1
                    self._cond.notify()
                raise

            now = self._clock()
            new_slot = _PooledSlot(next(self._slot_seq), conn, created_at=now, last_used_at=now)
            with self._cond:
                self._creating -= 1
                if self._closed:
                    self._total -= 1
                    self._cond.notify_all()
                    closed_now = True
                else:
                    self._in_use[new_slot.slot_id] = new_slot
                    closed_now = False

            if closed_now:
                self._safe_close(conn)
                raise PoolClosedError("connection pool closed while creating connection")
            self._emit(PoolEvent.CREATED)
            self._emit(PoolEvent.ACQUIRED)
            return ConnectionLease(self, new_slot)

    @contextmanager
    def connection(self, timeout_s: float | None = None) -> Iterator[T]:
        lease = self.acquire(timeout_s=timeout_s)
        try:
            yield lease.conn
        finally:
            lease.release()

    def release(self, lease: ConnectionLease[T], discard: bool = False) -> None:
        if lease._pool is not self:
            raise InvalidLeaseError("lease does not belong to this pool")
        with lease._lease_lock:
            if lease._released:
                return  # idempotent double release
            lease._released = True
            should_discard = discard or lease._discard
            slot = lease._slot

        # Reset connection strictly outside self._lock if returning to pool
        if not should_discard and self._reset_fn is not None:
            try:
                self._reset_fn(slot.conn)
            except Exception:
                should_discard = True

        close_conn = False
        with self._cond:
            if slot.slot_id not in self._in_use:
                return
            del self._in_use[slot.slot_id]
            now = self._clock()
            if (
                should_discard
                or self._closed
                or (self._max_lifetime_s is not None and (now - slot.created_at) >= self._max_lifetime_s)
            ):
                self._total -= 1
                close_conn = True
            else:
                slot.last_used_at = now
                self._idle.append(slot)
            self._cond.notify()

        if close_conn:
            self._safe_close(slot.conn)
            self._emit(PoolEvent.DISCARDED)
        else:
            self._emit(PoolEvent.RELEASED)

    def close(self) -> None:
        """Close pool, wake all waiters immediately, and close all idle connections outside lock."""
        to_close: list[T] = []
        with self._cond:
            if self._closed:
                return
            self._closed = True
            while self._idle:
                slot = self._idle.pop()
                self._total -= 1
                to_close.append(slot.conn)
            self._cond.notify_all()

        for conn in to_close:
            self._safe_close(conn)


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    opened: list[object] = []
    closed: list[object] = []

    def factory() -> object:
        if len(opened) == 2:
            raise OSError("server refused")
        opened.append(object())
        return opened[-1]

    try:
        ConnectionPool(factory, max_size=5, min_idle=3, close_fn=closed.append)
    except OSError:
        pass
    assert len(closed) == 2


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

    @dataclass
    class FakeConn:
        cid: int
        alive: bool = True
        closed: bool = False
        resets: int = 0

    now = [0.0]
    pool_ref: list[ConnectionPool[FakeConn]] = []
    cid_seq = itertools.count(1)
    fail_factory = [False]
    closed_conns: list[FakeConn] = []
    listener_errors: list[Exception] = []

    def make_conn() -> FakeConn:
        if pool_ref:
            assert not _is_held_here(pool_ref[0]._lock), "factory must run outside pool lock"
        if fail_factory[0]:
            raise TimeoutError("DB handshake timed out")
        return FakeConn(next(cid_seq))

    def validate_conn(c: FakeConn) -> bool:
        if pool_ref:
            assert not _is_held_here(pool_ref[0]._lock), "validator must run outside pool lock"
        return c.alive

    def reset_conn(c: FakeConn) -> None:
        if pool_ref:
            assert not _is_held_here(pool_ref[0]._lock), "reset_fn must run outside pool lock"
        c.resets += 1

    def close_conn(c: FakeConn) -> None:
        if pool_ref:
            assert not _is_held_here(pool_ref[0]._lock), "close_fn must run outside pool lock"
        c.closed = True
        closed_conns.append(c)

    def broken_metrics(_ev: PoolEvent) -> None:
        if pool_ref:
            assert not _is_held_here(pool_ref[0]._lock), "metrics hook must run outside pool lock"
        raise RuntimeError("metrics backend down")

    pool = ConnectionPool(
        factory=make_conn,
        max_size=2,
        min_idle=1,
        close_fn=close_conn,
        validator=validate_conn,
        reset_fn=reset_conn,
        max_idle_s=30.0,
        max_lifetime_s=100.0,
        clock=lambda: now[0],
        on_event=broken_metrics,
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    pool_ref.append(pool)

    print("=== 1. Pre-warm, timeout when full, clean recovery, & isolated metrics errors ===")
    assert pool.stats() == PoolStats(total=1, idle=1, in_use=0, creating=0, closed=False)
    l1 = pool.acquire(timeout_s=0.1)
    l1_cid = l1.conn.cid
    l2 = pool.acquire(timeout_s=0.1)
    assert pool.stats().in_use == 2
    # Pool is full -> 3rd acquire times out cleanly without breaking the pool
    rejects(PoolTimeoutError, lambda: pool.acquire(timeout_s=0.03))
    assert pool.stats() == PoolStats(total=2, idle=0, in_use=2, creating=0, closed=False)
    # Double release is idempotent (must NOT put l1 in idle twice!); use-after-release rejected
    l1.release()
    l1.release()
    rejects(InvalidLeaseError, lambda: l1.conn)
    assert pool.stats() == PoolStats(total=2, idle=1, in_use=1, creating=0, closed=False)
    # Next acquire works cleanly immediately after earlier timeout
    l3 = pool.acquire(timeout_s=0.1)
    assert l3.conn.cid == l1_cid and l3.conn.resets == 1
    assert len(listener_errors) > 0  # broken metrics never failed acquire/release
    l2.release()
    l3.release()

    print("=== 2. Dead connection fails validation and is replaced; factory timeout releases slot ===")
    l_check = pool.acquire()
    dead_cid = l_check.conn.cid
    l_check.conn.alive = False
    l_check.release()
    # Next acquire sees dead connection via validator, closes it, and borrows healthy one
    l_fresh = pool.acquire()
    assert l_fresh.conn.cid != dead_cid
    assert any(c.cid == dead_cid and c.closed for c in closed_conns)
    l_fresh.release()

    # Factory timeout when scaling up must NOT leak a capacity slot
    l_hold = pool.acquire()
    fail_factory[0] = True
    rejects(TimeoutError, lambda: pool.acquire(timeout_s=0.1))
    assert pool.stats().total == 1 and pool.stats().creating == 0
    fail_factory[0] = False
    l_ok = pool.acquire(timeout_s=0.1)
    assert pool.stats().total == 2
    l_hold.release()
    l_ok.release()

    print("=== 3. Idle expiration and max_lifetime eviction ===")
    now[0] += 35.0  # exceeds max_idle_s=30
    with pool.connection(timeout_s=0.1) as c:
        assert c.cid not in {1, 2}  # old idle connections were evicted and closed
    assert pool.stats().total == 1 and pool.stats().idle == 1

    print("=== 4. Concurrency: 30 threads share max_size=4 pool without exceeding bound ===")
    active = [0]
    peak = [0]
    a_lock = threading.Lock()
    conc_pool = ConnectionPool(factory=lambda: FakeConn(next(cid_seq)), max_size=4, close_fn=close_conn)
    barrier = threading.Barrier(30)

    def worker() -> None:
        barrier.wait()
        for _ in range(5):
            with conc_pool.connection(timeout_s=2.0) as _c:
                with a_lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.001)
                with a_lock:
                    active[0] -= 1

    threads = [threading.Thread(target=worker) for _ in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] <= 4
    st = conc_pool.stats()
    assert st.in_use == 0 and st.total == st.idle and st.total <= 4

    print("=== 5. Graceful close wakes blocked waiters & closes in-flight conn on return ===")
    l_in_flight = conc_pool.acquire(timeout_s=0.5)
    # Drain remaining slots so a waiter blocks
    others = [conc_pool.acquire(timeout_s=0.5) for _ in range(3)]
    waiter_err: list[Exception] = []

    def blocked_waiter() -> None:
        try:
            conc_pool.acquire(timeout_s=5.0)
        except Exception as exc:
            waiter_err.append(exc)

    wt = threading.Thread(target=blocked_waiter)
    wt.start()
    time.sleep(0.02)
    conc_pool.close()
    wt.join(timeout=1.0)
    assert not wt.is_alive() and len(waiter_err) == 1 and isinstance(waiter_err[0], PoolClosedError)
    # Returning in-flight connections closes them cleanly
    c_held = l_in_flight.conn
    l_in_flight.release()
    for o in others:
        o.release()
    assert c_held.closed is True
    assert conc_pool.stats().total == 0

    # Foreign lease rejection
    other_pool = ConnectionPool(factory=lambda: FakeConn(next(cid_seq)), max_size=1)
    foreign_lease = other_pool.acquire()
    rejects(InvalidLeaseError, lambda: pool.release(foreign_lease))
    foreign_lease.release()
    other_pool.close()

    print("Connection Pool verified!")
    _check_review_fixes()
