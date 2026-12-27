"""
Concurrency Drill 6: Classic Interview & Production Concurrency Problems

Implements and verifies four high-signal SDE-III concurrency problems:
1. Dining Philosophers (Dijkstra): deadlock-free via asymmetric fork ordering.
2. H2O Molecule Barrier: Semaphore(2) + Semaphore(1) + cyclic Barrier(3).
3. Thread-Safe Multi-Tenant Token Bucket Rate Limiter (strict burst cap).
4. Single-Flight Request Coalescer: deduplicates concurrent identical fetches
   without blocking unrelated keys or leaking waiters on failure.
"""

from __future__ import annotations
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Dict, Generic, List, Optional, Tuple, TypeVar

Clock = Callable[[], float]
T = TypeVar("T")


# ==============================================================================
# 1. DINING PHILOSOPHERS (RESOURCE ORDERING)
# ==============================================================================

class DiningTable:
    """
    N philosophers sharing N forks in a ring.
    Each philosopher acquires min(left, right) fork first, breaking Circular Wait.
    """

    def __init__(self, num_philosophers: int = 5) -> None:
        if isinstance(num_philosophers, bool) or num_philosophers < 2:
            raise ValueError("num_philosophers must be >= 2")
        self.n = num_philosophers
        self._forks = [threading.Lock() for _ in range(num_philosophers)]
        self._fork_owner: List[Optional[int]] = [None] * num_philosophers
        self._meals = [0] * num_philosophers
        self._check_lock = threading.Lock()

    def dine(self, phil_id: int, meals_target: int) -> None:
        left = phil_id
        right = (phil_id + 1) % self.n
        first, second = (left, right) if left < right else (right, left)

        for _ in range(meals_target):
            with self._forks[first]:
                with self._forks[second]:
                    # Verify mutual exclusion: neither fork can be owned by another philosopher.
                    with self._check_lock:
                        assert self._fork_owner[first] is None
                        assert self._fork_owner[second] is None
                        self._fork_owner[first] = phil_id
                        self._fork_owner[second] = phil_id
                    try:
                        self._meals[phil_id] += 1
                    finally:
                        with self._check_lock:
                            self._fork_owner[first] = None
                            self._fork_owner[second] = None

    @property
    def meals(self) -> Tuple[int, ...]:
        return tuple(self._meals)


# ==============================================================================
# 2. H2O MOLECULE BARRIER (2 HYDROGEN + 1 OXYGEN)
# ==============================================================================

class H2OBarrier:
    """
    Groups concurrent Hydrogen and Oxygen threads into strictly valid HHO triples.
    Semaphores admit at most 2 H and 1 O per wave; the cyclic Barrier's action
    commits the completed molecule on one thread before releasing the wave.
    """

    def __init__(self) -> None:
        self._h_sem = threading.Semaphore(2)
        self._o_sem = threading.Semaphore(1)
        self._state_lock = threading.Lock()
        self._current_wave: List[str] = []
        self._molecules: List[str] = []
        self._barrier = threading.Barrier(3, action=self._commit_molecule)

    def _commit_molecule(self) -> None:
        with self._state_lock:
            molecule = "".join(sorted(self._current_wave))
            assert molecule == "HHO", f"invalid molecule formed: {molecule!r}"
            self._molecules.append(molecule)
            self._current_wave.clear()

    def _join(self, atom: str, timeout: float) -> None:
        try:
            self._barrier.wait(timeout=timeout)
        except threading.BrokenBarrierError:
            # A timeout breaks a Barrier for good. The last thread to leave the
            # failed wave resets it, so later molecules can still form.
            with self._state_lock:
                self._current_wave.remove(atom)
                if not self._current_wave:
                    self._barrier.reset()
            raise

    def hydrogen(self, timeout: float = 2.0) -> None:
        if not self._h_sem.acquire(timeout=timeout):
            raise TimeoutError("timed out waiting for hydrogen slot")
        try:
            with self._state_lock:
                self._current_wave.append("H")
            self._join("H", timeout)
        finally:
            self._h_sem.release()

    def oxygen(self, timeout: float = 2.0) -> None:
        if not self._o_sem.acquire(timeout=timeout):
            raise TimeoutError("timed out waiting for oxygen slot")
        try:
            with self._state_lock:
                self._current_wave.append("O")
            self._join("O", timeout)
        finally:
            self._o_sem.release()

    @property
    def molecules(self) -> Tuple[str, ...]:
        with self._state_lock:
            return tuple(self._molecules)


# ==============================================================================
# 3. MULTI-TENANT TOKEN BUCKET RATE LIMITER
# ==============================================================================

class TokenBucketRateLimiter:
    """Thread-safe per-tenant Token Bucket with injectable monotonic clock."""

    def __init__(
        self,
        capacity: float,
        refill_per_sec: float,
        clock: Clock = time.monotonic,
    ) -> None:
        if capacity <= 0 or refill_per_sec <= 0:
            raise ValueError("capacity and refill_per_sec must be > 0")
        self._capacity = float(capacity)
        self._refill_per_sec = float(refill_per_sec)
        self._clock = clock
        self._buckets: Dict[str, Tuple[float, float]] = {}  # tenant -> (tokens, last_ts)
        self._lock = threading.Lock()

    def allow(self, tenant_id: str, tokens: float = 1.0) -> bool:
        if not tenant_id.strip():
            raise ValueError("tenant_id must be non-empty")
        if tokens <= 0:
            raise ValueError("tokens must be > 0")
        if tokens > self._capacity:
            return False

        with self._lock:
            # Read the clock inside the lock: an older reading taken before
            # waiting would move last_ts backwards and refill the same time twice.
            now = self._clock()
            avail, last_ts = self._buckets.get(tenant_id, (self._capacity, now))
            elapsed = max(0.0, now - last_ts)
            avail = min(self._capacity, avail + elapsed * self._refill_per_sec)
            if avail < tokens:
                self._buckets[tenant_id] = (avail, now)
                return False
            self._buckets[tenant_id] = (avail - tokens, now)
            return True


# ==============================================================================
# 4. SINGLE-FLIGHT REQUEST COALESCER (THUNDERING HERD PROTECTION)
# ==============================================================================

@dataclass
class _InFlightCall(Generic[T]):
    done: threading.Event
    value: Optional[T] = None
    error: Optional[BaseException] = None
    waiters: int = 0  # callers sharing this load, not counting the one doing it


class SingleFlight(Generic[T]):
    """
    Coalesces concurrent calls for the same key into a single loader execution.
    Unrelated keys run in parallel; exceptions propagate to every waiter and
    clean up the in-flight entry so future retries succeed.
    """

    def __init__(self) -> None:
        self._in_flight: Dict[str, _InFlightCall[T]] = {}
        self._lock = threading.Lock()

    def do(self, key: str, loader: Callable[[], T]) -> T:
        with self._lock:
            existing = self._in_flight.get(key)
            if existing is None:
                flight: _InFlightCall[T] = _InFlightCall(done=threading.Event())
                self._in_flight[key] = flight
                is_leader = True
            else:
                flight = existing
                flight.waiters += 1
                is_leader = False

        if not is_leader:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error
            return flight.value  # type: ignore[return-value]

        try:
            # Leader runs loader completely outside _lock.
            flight.value = loader()
            return flight.value
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._lock:
                self._in_flight.pop(key, None)
            flight.done.set()


if __name__ == "__main__":
    # 1. Dining Philosophers: 5 philosophers x 30 meals = 150 meals, zero deadlocks
    table = DiningTable(num_philosophers=5)
    start_eat = threading.Barrier(5)
    phil_errors: List[BaseException] = []

    def run_phil(pid: int) -> None:
        try:
            start_eat.wait()
            table.dine(pid, meals_target=30)
        except BaseException as exc:
            phil_errors.append(exc)

    phils = [threading.Thread(target=run_phil, args=(i,)) for i in range(5)]
    for t in phils:
        t.start()
    for t in phils:
        t.join(timeout=5.0)
        assert not t.is_alive(), "Dining Philosophers deadlocked!"
    assert not phil_errors and table.meals == (30, 30, 30, 30, 30)

    # 2. H2O Barrier: 20 H + 10 O threads -> 10 valid HHO molecules; unmatched atom times out cleanly
    h2o = H2OBarrier()
    h2o_errors: List[BaseException] = []
    atom_threads: List[threading.Thread] = []

    def run_atom(fn: Callable[[], None]) -> None:
        try:
            fn()
        except BaseException as exc:
            h2o_errors.append(exc)

    for _ in range(20):
        atom_threads.append(threading.Thread(target=run_atom, args=(h2o.hydrogen,)))
    for _ in range(10):
        atom_threads.append(threading.Thread(target=run_atom, args=(h2o.oxygen,)))
    for t in atom_threads:
        t.start()
    for t in atom_threads:
        t.join(timeout=5.0)
        assert not t.is_alive()
    assert not h2o_errors and len(h2o.molecules) == 10
    assert all(m == "HHO" for m in h2o.molecules)

    # Edge case: lone hydrogen with no oxygen times out with BrokenBarrierError instead of hanging
    orphan_h2o = H2OBarrier()
    try:
        orphan_h2o.hydrogen(timeout=0.03)
        raise AssertionError("unmatched hydrogen must time out")
    except threading.BrokenBarrierError:
        pass

    # 3. Token Bucket: 50 parallel threads cannot overspend burst capacity=10; tenant isolation & refill
    fake_now = [0.0]
    limiter = TokenBucketRateLimiter(capacity=10, refill_per_sec=5, clock=lambda: fake_now[0])
    granted = [0]
    g_lock = threading.Lock()
    tb_barrier = threading.Barrier(50)

    def try_take() -> None:
        tb_barrier.wait()
        if limiter.allow("tenant-a"):
            with g_lock:
                granted[0] += 1

    tb_threads = [threading.Thread(target=try_take) for _ in range(50)]
    for t in tb_threads:
        t.start()
    for t in tb_threads:
        t.join(timeout=3.0)
    assert granted[0] == 10
    # Unrelated tenant-b has its own untouched bucket
    assert limiter.allow("tenant-b", tokens=10) is True
    assert limiter.allow("tenant-b", tokens=1) is False
    # Advancing clock by 1.0s refills exactly 5 tokens for tenant-a
    fake_now[0] = 1.0
    assert sum(1 for _ in range(8) if limiter.allow("tenant-a")) == 5

    # 4. Single-Flight: 15 concurrent callers coalesce into 1 load; other keys run concurrently; errors propagate & clear
    sf: SingleFlight[str] = SingleFlight()
    load_calls = [0]
    load_started = threading.Event()
    release_load = threading.Event()

    def slow_hot_loader() -> str:
        load_calls[0] += 1
        load_started.set()
        assert release_load.wait(timeout=10.0)
        return "hot-result"

    sf_results: List[str] = []
    sf_lock = threading.Lock()

    def fetch_hot() -> None:
        val = sf.do("hot-key", slow_hot_loader)
        with sf_lock:
            sf_results.append(val)

    hot_threads = [threading.Thread(target=fetch_hot) for _ in range(15)]
    for t in hot_threads:
        t.start()
    assert load_started.wait(timeout=2.0)

    # Unrelated key executes immediately while hot-key is still blocked!
    assert sf.do("cold-key", lambda: "cold-result") == "cold-result"
    # A caller that arrives after the load ends correctly starts a new one, so wait for all 14 first.
    deadline = time.monotonic() + 5.0
    while sf._in_flight["hot-key"].waiters < 14 and time.monotonic() < deadline:
        time.sleep(0.001)
    release_load.set()
    for t in hot_threads:
        t.join(timeout=3.0)
    assert load_calls[0] == 1 and sf_results == ["hot-result"] * 15

    # Edge case: loader error propagates to all waiters and clears _in_flight so retry works
    err_started = threading.Event()
    err_release = threading.Event()
    err_seen: List[BaseException] = []

    def failing_loader() -> str:
        err_started.set()
        assert err_release.wait(timeout=2.0)
        raise ConnectionError("origin 503")

    def call_fail() -> None:
        try:
            sf.do("flaky-key", failing_loader)
        except ConnectionError as exc:
            with sf_lock:
                err_seen.append(exc)

    f_threads = [threading.Thread(target=call_fail) for _ in range(5)]
    for t in f_threads:
        t.start()
    assert err_started.wait(timeout=2.0)
    err_release.set()
    for t in f_threads:
        t.join(timeout=3.0)
    assert len(err_seen) == 5
    # Subsequent retry succeeds cleanly
    assert sf.do("flaky-key", lambda: "recovered") == "recovered"

    # Regression: one timed-out atom must not break all later molecules
    broken = H2OBarrier()
    try:
        broken.hydrogen(timeout=0.02)
        raise AssertionError("a lone atom must time out")
    except threading.BrokenBarrierError:
        pass
    trio = [threading.Thread(target=f) for f in (broken.hydrogen, broken.hydrogen, broken.oxygen)]
    for t in trio:
        t.start()
    for t in trio:
        t.join(timeout=3.0)
    assert broken.molecules == ("HHO",)

    # Regression: clock readings must never make the bucket refill twice
    ticks = iter([0.0, 10.0, 10.0, 10.0])
    bucket = TokenBucketRateLimiter(10, 1, clock=lambda: next(ticks))
    assert bucket.allow("t", 10) and bucket.allow("t", 10) and not bucket.allow("t", 5)

    print("Classic concurrency problems verified!")
