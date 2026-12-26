"""
Concurrency Drill 1: Locks, Race Conditions, Deadlock Avoidance & Timeouts

Demonstrates:
1. Race condition on compound read-modify-write vs. mutex fix (threading.Lock).
2. Deadlock prevention via global lock ordering (eliminating Circular Wait),
   explicitly guarding self-transfers and equal-ID ties so they cannot deadlock.
3. Bounded lock acquisition with timeout (acquire(timeout=...)) that releases
   the first lock cleanly if the second lock times out.
4. Reentrant lock (threading.RLock) for nested critical sections on one thread.
"""

from __future__ import annotations
import threading
import time
from typing import Dict, List


class ConcurrencyError(Exception):
    """Base error for concurrency drill operations."""


class InvalidTransferError(ConcurrencyError):
    """Raised on non-positive transfer amount or invalid account."""


class InsufficientFundsError(ConcurrencyError):
    """Raised when the source account lacks balance for a transfer."""


class LockTimeoutError(ConcurrencyError):
    """Raised when a lock cannot be acquired within the requested timeout."""


# ==============================================================================
# 1. RACE CONDITION & MUTEX FIX
# ==============================================================================

class UnsafeCounter:
    """Broken under concurrency: read-modify-write can interleave across threads."""

    def __init__(self) -> None:
        self.value = 0

    def increment(self) -> None:
        current = self.value
        time.sleep(0.0001)  # Force thread interleaving
        self.value = current + 1


class ThreadSafeCounter:
    """Guarded by threading.Lock on both reads and writes."""

    def __init__(self) -> None:
        self._value = 0
        self._lock = threading.Lock()

    @property
    def value(self) -> int:
        with self._lock:
            return self._value

    def increment(self) -> None:
        with self._lock:
            self._value += 1


# ==============================================================================
# 2. DEADLOCK PREVENTION VIA GLOBAL LOCK ORDERING & TIMEOUTS
# ==============================================================================

class BankAccount:
    def __init__(self, account_id: int, balance_cents: int) -> None:
        if balance_cents < 0:
            raise InvalidTransferError("initial balance_cents must be >= 0")
        self.id = account_id
        self._balance_cents = balance_cents
        self.lock = threading.Lock()

    @property
    def balance_cents(self) -> int:
        with self.lock:
            return self._balance_cents


def _ordered_accounts(a: BankAccount, b: BankAccount) -> tuple[BankAccount, BankAccount]:
    """Total ordering by (account.id, id(account)) prevents circular wait even on equal IDs."""
    key_a = (a.id, id(a))
    key_b = (b.id, id(b))
    return (a, b) if key_a < key_b else (b, a)


def safe_transfer(from_acc: BankAccount, to_acc: BankAccount, amount_cents: int) -> None:
    """
    Deadlock-free transfer using global lock ordering.
    Handles self-transfer safely without attempting to acquire the same Lock twice.
    """
    if isinstance(amount_cents, bool) or amount_cents <= 0:
        raise InvalidTransferError(f"amount_cents must be > 0, got {amount_cents!r}")
    if from_acc is to_acc:
        # Self-transfer: acquiring the same non-reentrant Lock twice would deadlock!
        with from_acc.lock:
            if from_acc._balance_cents < amount_cents:
                raise InsufficientFundsError(f"account {from_acc.id} has insufficient funds")
        return

    first, second = _ordered_accounts(from_acc, to_acc)
    with first.lock:
        with second.lock:
            if from_acc._balance_cents < amount_cents:
                raise InsufficientFundsError(
                    f"account {from_acc.id} balance {from_acc._balance_cents} < {amount_cents}"
                )
            from_acc._balance_cents -= amount_cents
            to_acc._balance_cents += amount_cents


def try_transfer_with_timeout(
    from_acc: BankAccount,
    to_acc: BankAccount,
    amount_cents: int,
    timeout_s: float,
) -> None:
    """
    Acquires both locks within a shared total deadline. If the second lock times
    out, releases the first lock cleanly so no lock is ever leaked.
    """
    if isinstance(amount_cents, bool) or amount_cents <= 0:
        raise InvalidTransferError(f"amount_cents must be > 0, got {amount_cents!r}")
    if timeout_s <= 0:
        raise InvalidTransferError("timeout_s must be > 0")
    if from_acc is to_acc:
        if not from_acc.lock.acquire(timeout=timeout_s):
            raise LockTimeoutError(f"timed out acquiring lock on account {from_acc.id}")
        try:
            if from_acc._balance_cents < amount_cents:
                raise InsufficientFundsError("insufficient funds")
        finally:
            from_acc.lock.release()
        return

    deadline = time.monotonic() + timeout_s
    first, second = _ordered_accounts(from_acc, to_acc)

    if not first.lock.acquire(timeout=timeout_s):
        raise LockTimeoutError(f"timed out acquiring lock on account {first.id}")
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not second.lock.acquire(timeout=remaining):
            raise LockTimeoutError(f"timed out acquiring lock on account {second.id}")
        try:
            if from_acc._balance_cents < amount_cents:
                raise InsufficientFundsError("insufficient funds")
            from_acc._balance_cents -= amount_cents
            to_acc._balance_cents += amount_cents
        finally:
            second.lock.release()
    finally:
        first.lock.release()


# ==============================================================================
# 3. REENTRANT LOCK (RLOCK)
# ==============================================================================

class ReentrantDataStore:
    """RLock allows the same thread to re-acquire the lock without self-deadlocking."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: Dict[str, str] = {}

    def set_value(self, key: str, value: str) -> None:
        with self._lock:
            self._data[key] = value

    def set_multiple(self, items: Dict[str, str]) -> None:
        with self._lock:
            for k, v in items.items():
                self.set_value(k, v)  # Reentrant acquisition on the same thread

    def snapshot(self) -> Dict[str, str]:
        with self._lock:
            return dict(self._data)


if __name__ == "__main__":
    # 1. Thread-safe counter under heavy contention
    safe_counter = ThreadSafeCounter()
    threads: List[threading.Thread] = []
    for _ in range(10):
        def bump() -> None:
            for _ in range(200):
                safe_counter.increment()

        t = threading.Thread(target=bump)
        threads.append(t)
        t.start()
    for t in threads:
        t.join()
    assert safe_counter.value == 2000

    # 2. Stress test: 200 opposite-direction transfers across 8 threads — zero deadlocks, exact total
    acc1 = BankAccount(1, 100_000)
    acc2 = BankAccount(2, 100_000)
    barrier = threading.Barrier(8)

    def worker(direction: int) -> None:
        barrier.wait()
        for _ in range(25):
            if direction == 0:
                safe_transfer(acc1, acc2, 10)
            else:
                safe_transfer(acc2, acc1, 10)

    transfer_threads = [threading.Thread(target=worker, args=(i % 2,)) for i in range(8)]
    for t in transfer_threads:
        t.start()
    for t in transfer_threads:
        t.join(timeout=5.0)
        assert not t.is_alive(), "deadlock detected in concurrent transfers!"
    assert acc1.balance_cents == 100_000 and acc2.balance_cents == 100_000

    # 3. Edge case: self-transfer does NOT deadlock and still validates balance
    safe_transfer(acc1, acc1, 500)
    assert acc1.balance_cents == 100_000
    try:
        safe_transfer(acc1, acc1, 200_000)
        raise AssertionError("self-transfer exceeding balance must fail")
    except InsufficientFundsError:
        pass

    # 4. Edge case: negative/zero/bool amounts and insufficient funds raise domain errors
    for bad_amt in (0, -50, True):
        try:
            safe_transfer(acc1, acc2, bad_amt)  # type: ignore[arg-type]
            raise AssertionError("invalid amount must fail")
        except InvalidTransferError:
            pass
    try:
        safe_transfer(acc1, acc2, 500_000)
        raise AssertionError("insufficient funds must fail")
    except InsufficientFundsError:
        pass

    # 5. Edge case: lock timeout releases first lock cleanly when second lock is held
    holder_ready = threading.Event()
    release_holder = threading.Event()

    def hold_acc2() -> None:
        with acc2.lock:
            holder_ready.set()
            release_holder.wait(timeout=2.0)

    t_hold = threading.Thread(target=hold_acc2)
    t_hold.start()
    assert holder_ready.wait(timeout=2.0)
    try:
        try_transfer_with_timeout(acc1, acc2, 100, timeout_s=0.05)
        raise AssertionError("expected LockTimeoutError while acc2 is locked")
    except LockTimeoutError:
        pass
    finally:
        release_holder.set()
        t_hold.join(timeout=2.0)

    # Confirm acc1's lock was cleanly released and transfer succeeds now
    try_transfer_with_timeout(acc1, acc2, 100, timeout_s=0.5)
    assert acc1.balance_cents == 99_900 and acc2.balance_cents == 100_100

    # 6. RLock allows nested calls on same thread without self-deadlocking
    store = ReentrantDataStore()
    store.set_multiple({"k1": "v1", "k2": "v2"})
    snap = store.snapshot()
    snap["k1"] = "mutated_by_caller"
    assert store.snapshot() == {"k1": "v1", "k2": "v2"}

    print("Locks, deadlock avoidance & timeouts verified!")
