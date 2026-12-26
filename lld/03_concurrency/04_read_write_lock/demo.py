"""
Concurrency Drill 4: Writer-Preference Read-Write Lock (RWLock)

Python's `threading` module does not provide a built-in Read-Write Lock.
This implementation builds a writer-preference RWLock from `Lock` + `Condition`
supporting:
- Multiple simultaneous readers (zero mutual exclusion among readers).
- Strict writer exclusivity (0 readers and 0 other writers during a write).
- Anti-starvation: newly arriving readers wait behind waiting writers.
- Monotonic timeouts that clean up `_waiting_writers` and wake blocked readers.
- Ownership checks and read->write lock-upgrade deadlock detection.
"""

from __future__ import annotations
from contextlib import contextmanager
import threading
import time
from typing import Dict, Iterator, List, Optional


class RWLockError(Exception):
    """Base error for ReadWriteLock."""


class RWLockTimeoutError(RWLockError):
    """Raised when acquiring a read or write lock exceeds its timeout."""


class RWLockStateError(RWLockError):
    """Raised when releasing a lock not held by the calling thread."""


class RWLockDeadlockError(RWLockError):
    """Raised when a thread attempts a non-reentrant write or read->write upgrade."""


class ReadWriteLock:
    """Writer-preference Read-Write Lock with ownership tracking and timeouts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._active_readers = 0
        self._reader_holds: Dict[int, int] = {}
        self._active_writer: Optional[int] = None
        self._waiting_writers = 0

    def acquire_read(self, timeout: Optional[float] = None) -> None:
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be >= 0")
        deadline = None if timeout is None else time.monotonic() + timeout
        tid = threading.get_ident()

        with self._cond:
            if self._active_writer == tid:
                raise RWLockDeadlockError("writer thread cannot acquire read lock re-entrantly")
            # Writer preference: block NEW readers if a writer is active or waiting.
            # A thread that already reads must be let in: the waiting writer is
            # waiting for it, so blocking it here would deadlock both forever.
            while tid not in self._reader_holds and (
                self._active_writer is not None or self._waiting_writers > 0
            ):
                if deadline is None:
                    self._cond.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RWLockTimeoutError("timed out acquiring read lock")
                    self._cond.wait(timeout=remaining)
            self._active_readers += 1
            self._reader_holds[tid] = self._reader_holds.get(tid, 0) + 1

    def release_read(self) -> None:
        tid = threading.get_ident()
        with self._cond:
            holds = self._reader_holds.get(tid, 0)
            if holds <= 0:
                raise RWLockStateError("current thread does not hold a read lock")
            if holds == 1:
                del self._reader_holds[tid]
            else:
                self._reader_holds[tid] = holds - 1
            self._active_readers -= 1
            if self._active_readers == 0:
                self._cond.notify_all()

    def acquire_write(self, timeout: Optional[float] = None) -> None:
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be >= 0")
        deadline = None if timeout is None else time.monotonic() + timeout
        tid = threading.get_ident()

        with self._cond:
            if self._active_writer == tid:
                raise RWLockDeadlockError("write lock is not reentrant")
            if tid in self._reader_holds:
                raise RWLockDeadlockError(
                    "upgrading a read lock to a write lock on the same thread would deadlock"
                )
            self._waiting_writers += 1
            acquired = False
            try:
                while self._active_writer is not None or self._active_readers > 0:
                    if deadline is None:
                        self._cond.wait()
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise RWLockTimeoutError("timed out acquiring write lock")
                        self._cond.wait(timeout=remaining)
                self._active_writer = tid
                acquired = True
            finally:
                self._waiting_writers -= 1
                if not acquired and self._waiting_writers == 0 and self._active_writer is None:
                    # Wake readers that were queued behind this timed-out writer!
                    self._cond.notify_all()

    def release_write(self) -> None:
        tid = threading.get_ident()
        with self._cond:
            if self._active_writer != tid:
                raise RWLockStateError("current thread does not hold the write lock")
            self._active_writer = None
            self._cond.notify_all()

    @contextmanager
    def read_lock(self, timeout: Optional[float] = None) -> Iterator[None]:
        self.acquire_read(timeout=timeout)
        try:
            yield
        finally:
            self.release_read()

    @contextmanager
    def write_lock(self, timeout: Optional[float] = None) -> Iterator[None]:
        self.acquire_write(timeout=timeout)
        try:
            yield
        finally:
            self.release_write()


if __name__ == "__main__":
    # 1. Multiple readers genuinely run concurrently (Barrier inside read_lock!)
    rw = ReadWriteLock()
    read_barrier = threading.Barrier(4, timeout=2.0)

    def concurrent_reader() -> None:
        with rw.read_lock(timeout=2.0):
            read_barrier.wait()  # Would deadlock if readers excluded each other

    readers = [threading.Thread(target=concurrent_reader) for _ in range(4)]
    for t in readers:
        t.start()
    for t in readers:
        t.join(timeout=3.0)
        assert not t.is_alive()

    # 2. Writer preference: waiting writer runs BEFORE a newly arriving reader
    order: List[str] = []
    r1_entered = threading.Event()
    r1_release = threading.Event()
    w1_waiting = threading.Event()

    def r1() -> None:
        with rw.read_lock():
            order.append("r1_start")
            r1_entered.set()
            assert r1_release.wait(timeout=2.0)
            order.append("r1_end")

    def w1() -> None:
        assert r1_entered.wait(timeout=2.0)
        w1_waiting.set()
        with rw.write_lock(timeout=2.0):
            order.append("w1")

    def r2() -> None:
        assert w1_waiting.wait(timeout=2.0)
        # Wait until w1 has actually incremented _waiting_writers
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with rw._lock:
                if rw._waiting_writers > 0:
                    break
            time.sleep(0.002)
        with rw.read_lock(timeout=2.0):
            order.append("r2")

    t_r1 = threading.Thread(target=r1)
    t_w1 = threading.Thread(target=w1)
    t_r2 = threading.Thread(target=r2)
    t_r1.start()
    t_w1.start()
    t_r2.start()
    time.sleep(0.03)
    r1_release.set()
    for t in (t_r1, t_w1, t_r2):
        t.join(timeout=3.0)
        assert not t.is_alive()
    assert order == ["r1_start", "r1_end", "w1", "r2"], f"unexpected order: {order}"

    # 3. Edge case: timed-out writer cleans up _waiting_writers and unblocks queued readers
    r_hold_ready = threading.Event()
    r_hold_done = threading.Event()
    w_timed_out = [False]
    r_after_timeout = [False]

    def hold_read() -> None:
        with rw.read_lock():
            r_hold_ready.set()
            r_hold_done.wait(timeout=2.0)

    def timeout_writer() -> None:
        assert r_hold_ready.wait(timeout=2.0)
        try:
            rw.acquire_write(timeout=0.03)
        except RWLockTimeoutError:
            w_timed_out[0] = True

    def reader_behind_timed_out_writer() -> None:
        time.sleep(0.01)
        with rw.read_lock(timeout=1.0):
            r_after_timeout[0] = True

    th_r = threading.Thread(target=hold_read)
    th_w = threading.Thread(target=timeout_writer)
    th_r2 = threading.Thread(target=reader_behind_timed_out_writer)
    th_r.start()
    th_w.start()
    th_r2.start()
    th_w.join(timeout=2.0)
    th_r2.join(timeout=2.0)
    r_hold_done.set()
    th_r.join(timeout=2.0)
    assert w_timed_out[0] and r_after_timeout[0]

    # 4. Edge case: read->write upgrade raises RWLockDeadlockError & invalid release raises RWLockStateError
    with rw.read_lock():
        try:
            rw.acquire_write(timeout=0.1)
            raise AssertionError("read->write upgrade must raise RWLockDeadlockError")
        except RWLockDeadlockError:
            pass

    try:
        rw.release_write()
        raise AssertionError("releasing unheld write lock must fail")
    except RWLockStateError:
        pass
    try:
        rw.release_read()
        raise AssertionError("releasing unheld read lock must fail")
    except RWLockStateError:
        pass

    # 5. Stress test: invariant (never active_writer with active_readers > 0 or >1 writer)
    shared_state = {"version": 0, "mirror": 0}
    errors: List[Exception] = []
    stress_barrier = threading.Barrier(8)

    def stress_worker(is_writer: bool) -> None:
        stress_barrier.wait()
        try:
            for _ in range(50):
                if is_writer:
                    with rw.write_lock(timeout=2.0):
                        v = shared_state["version"] + 1
                        shared_state["version"] = v
                        shared_state["mirror"] = v
                else:
                    with rw.read_lock(timeout=2.0):
                        assert shared_state["version"] == shared_state["mirror"]
        except Exception as exc:
            errors.append(exc)

    stress_threads = [threading.Thread(target=stress_worker, args=(i < 2,)) for i in range(8)]
    for t in stress_threads:
        t.start()
    for t in stress_threads:
        t.join(timeout=5.0)
        assert not t.is_alive()
    assert not errors and shared_state == {"version": 100, "mirror": 100}

    # 6. Regression: nested read while a writer waits must not deadlock
    nested = ReadWriteLock()
    with nested.read_lock():
        waiting = threading.Thread(target=lambda: (nested.acquire_write(timeout=2.0), nested.release_write()))
        waiting.start()
        while nested._waiting_writers == 0:
            time.sleep(0.001)
        with nested.read_lock(timeout=0.5):
            pass
    waiting.join(timeout=3.0)
    assert not waiting.is_alive()

    print("Read-Write Lock verified!")
