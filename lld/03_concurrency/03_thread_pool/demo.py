"""
Concurrency Drill 3: Custom Thread Pool, Futures & Graceful Shutdown

Implements a fixed-size thread pool from scratch returning `concurrent.futures.Future`
objects so callers receive return values, exceptions, timeouts, and cancellation.
Guards against submit-vs-shutdown races, double shutdown, queue overflow
backpressure, and worker-thread exception isolation.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, TypeVar

T = TypeVar("T")
_SHUTDOWN_SENTINEL = object()


class ThreadPoolError(Exception):
    """Base error for CustomThreadPool."""


class PoolShutdownError(ThreadPoolError):
    """Raised when submitting work after shutdown has begun."""


class PoolOverloadedError(ThreadPoolError):
    """Raised when a bounded task queue is full and cannot accept new work."""


class CustomThreadPool:
    """
    Fixed-worker thread pool with optional bounded queue, Future results,
    and race-free idempotent shutdown.
    """

    def __init__(self, num_workers: int, max_queue_size: int = 0) -> None:
        if isinstance(num_workers, bool) or num_workers < 1:
            raise ValueError(f"num_workers must be >= 1, got {num_workers!r}")
        if isinstance(max_queue_size, bool) or max_queue_size < 0:
            raise ValueError(f"max_queue_size must be >= 0, got {max_queue_size!r}")

        self._num_workers = num_workers
        self._max_queue_size = max_queue_size
        # Reserve extra internal slots when bounded so shutdown sentinels never block.
        internal_max = 0 if max_queue_size == 0 else max_queue_size + num_workers
        self._task_queue: queue.Queue[Any] = queue.Queue(maxsize=internal_max)
        self._pending_tasks = 0
        self._state_lock = threading.Lock()
        self._is_shutdown = False
        self._sentinels_sent = False
        self._workers: list[threading.Thread] = []

        for i in range(num_workers):
            worker = threading.Thread(
                target=self._worker_loop, name=f"PoolWorker-{i + 1}", daemon=False
            )
            worker.start()
            self._workers.append(worker)

    def _worker_loop(self) -> None:
        while True:
            item = self._task_queue.get()
            if item is _SHUTDOWN_SENTINEL:
                self._task_queue.task_done()
                return

            fn, args, kwargs, fut = item
            with self._state_lock:
                self._pending_tasks -= 1

            # Respect Future cancellation before invoking the task.
            if fut.set_running_or_notify_cancel():
                try:
                    result = fn(*args, **kwargs)
                except BaseException as exc:
                    fut.set_exception(exc)
                else:
                    fut.set_result(result)
            self._task_queue.task_done()

    def submit(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> Future[T]:
        fut: Future[T] = Future()
        with self._state_lock:
            if self._is_shutdown:
                raise PoolShutdownError("cannot submit tasks after pool shutdown")
            if self._max_queue_size > 0 and self._pending_tasks >= self._max_queue_size:
                raise PoolOverloadedError(
                    f"task queue full ({self._max_queue_size} pending tasks)"
                )
            self._pending_tasks += 1
            self._task_queue.put_nowait((fn, args, kwargs, fut))
        return fut

    def shutdown(self, wait: bool = True) -> None:
        with self._state_lock:
            self._is_shutdown = True
            should_send = not self._sentinels_sent
            self._sentinels_sent = True
            if should_send:
                for _ in range(self._num_workers):
                    self._task_queue.put_nowait(_SHUTDOWN_SENTINEL)

        if wait:
            current = threading.current_thread()
            for w in self._workers:
                if w is not current:
                    w.join()

    def __enter__(self) -> CustomThreadPool:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.shutdown(wait=True)


if __name__ == "__main__":
    # 1. Fixed parallelism: peak active workers equals num_workers and all Futures return exact values
    active = [0]
    peak = [0]
    peak_lock = threading.Lock()
    barrier = threading.Barrier(3, timeout=2.0)

    def parallel_job(x: int) -> int:
        with peak_lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        try:
            if x < 3:
                barrier.wait()  # proves all 3 workers run concurrently
            return x * x
        finally:
            with peak_lock:
                active[0] -= 1

    with CustomThreadPool(num_workers=3) as pool:
        futs = [pool.submit(parallel_job, i) for i in range(9)]
        assert [f.result(timeout=2.0) for f in futs] == [i * i for i in range(9)]
    assert peak[0] == 3

    # 2. Edge case: task exception is surfaced on its Future without killing the worker thread
    with CustomThreadPool(num_workers=1) as pool:
        def boom() -> int:
            raise ValueError("bad input payload")

        f_bad = pool.submit(boom)
        f_good = pool.submit(lambda: 42)
        try:
            f_bad.result(timeout=2.0)
            raise AssertionError("task exception must propagate via Future.result()")
        except ValueError as err:
            assert "bad input payload" in str(err)
        assert f_good.result(timeout=2.0) == 42  # worker stayed alive!

    # 3. Edge case: bounded queue rejects overflow with PoolOverloadedError & supports cancellation
    started = threading.Event()
    release = threading.Event()

    def blocker() -> str:
        started.set()
        assert release.wait(timeout=2.0)
        return "unblocked"

    with CustomThreadPool(num_workers=1, max_queue_size=2) as pool:
        f1 = pool.submit(blocker)
        assert started.wait(timeout=2.0)
        # Worker popped f1 (pending=0), so 2 more tasks fill max_queue_size=2
        f2 = pool.submit(lambda: "second")
        f3 = pool.submit(lambda: "third")
        try:
            pool.submit(lambda: "overflow")
            raise AssertionError("queue overflow must raise PoolOverloadedError")
        except PoolOverloadedError:
            pass
        assert f3.cancel() is True  # cancel queued task before worker starts it
        release.set()
        assert f1.result(timeout=2.0) == "unblocked"
        assert f2.result(timeout=2.0) == "second"
        assert f3.cancelled()

    # 4. Edge case: concurrent submit vs shutdown — every accepted task completes, rejected ones raise
    race_pool = CustomThreadPool(num_workers=2)
    accepted: list[Future[int]] = []
    rejected = [0]
    acc_lock = threading.Lock()
    start_race = threading.Barrier(2)

    def spam_submit() -> None:
        start_race.wait()
        for i in range(100):
            try:
                f = race_pool.submit(lambda v=i: v)
                with acc_lock:
                    accepted.append(f)
            except PoolShutdownError:
                with acc_lock:
                    rejected[0] += 1

    def trigger_shutdown() -> None:
        start_race.wait()
        time.sleep(0.001)
        race_pool.shutdown(wait=True)
        race_pool.shutdown(wait=True)  # idempotent double shutdown

    t_sub = threading.Thread(target=spam_submit)
    t_sd = threading.Thread(target=trigger_shutdown)
    t_sub.start()
    t_sd.start()
    t_sub.join(timeout=5.0)
    t_sd.join(timeout=5.0)
    assert not t_sub.is_alive() and not t_sd.is_alive()
    assert len(accepted) + rejected[0] == 100
    # Every single task accepted before shutdown MUST have finished (none stranded after poison pills!)
    for f in accepted:
        assert isinstance(f.result(timeout=1.0), int)

    print("Custom thread pool verified!")
