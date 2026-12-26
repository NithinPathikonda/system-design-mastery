"""
Concurrency Drill 2: Producer-Consumer with Condition Variables

Implements a bounded blocking queue from scratch using TWO Condition variables
sharing ONE Lock (`_not_full` and `_not_empty`, matching stdlib `queue.Queue`),
O(1) `collections.deque`, monotonic deadline timeouts, and graceful `close()`
draining so blocked producers/consumers never hang on shutdown.
"""

from __future__ import annotations
from collections import deque
import threading
import time
from typing import Deque, Generic, List, Optional, TypeVar

T = TypeVar("T")


class QueueError(Exception):
    """Base error for BoundedBlockingQueue."""


class QueueFullError(QueueError):
    """Raised when put() times out on a full queue."""


class QueueEmptyError(QueueError):
    """Raised when get() times out on an empty queue."""


class QueueClosedError(QueueError):
    """Raised when putting into a closed queue or getting from a closed, drained queue."""


class BoundedBlockingQueue(Generic[T]):
    """
    Thread-safe bounded FIFO queue using two Condition variables on one Lock.

    Why two Conditions? With one Condition and notify(), a consumer popping an
    item can accidentally wake another consumer instead of a waiting producer,
    causing a lost-wakeup deadlock when capacity is small.
    """

    def __init__(self, capacity: int) -> None:
        if isinstance(capacity, bool) or capacity <= 0:
            raise ValueError(f"capacity must be a positive int, got {capacity!r}")
        self._capacity = capacity
        self._buffer: Deque[T] = deque()
        self._closed = False
        self._lock = threading.Lock()
        self._not_empty = threading.Condition(self._lock)
        self._not_full = threading.Condition(self._lock)

    def put(self, item: T, timeout: Optional[float] = None) -> None:
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be >= 0")
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._not_full:
            while len(self._buffer) >= self._capacity and not self._closed:
                if deadline is None:
                    self._not_full.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise QueueFullError("timed out waiting for queue space")
                    self._not_full.wait(timeout=remaining)
            if self._closed:
                raise QueueClosedError("cannot put into a closed queue")
            self._buffer.append(item)
            self._not_empty.notify()

    def get(self, timeout: Optional[float] = None) -> T:
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be >= 0")
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._not_empty:
            while not self._buffer and not self._closed:
                if deadline is None:
                    self._not_empty.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise QueueEmptyError("timed out waiting for queue item")
                    self._not_empty.wait(timeout=remaining)
            if not self._buffer and self._closed:
                raise QueueClosedError("queue is closed and drained")
            item = self._buffer.popleft()
            self._not_full.notify()
            return item

    def close(self) -> None:
        """Close the queue: reject future puts, allow consumers to drain remaining items."""
        with self._lock:
            self._closed = True
            self._not_empty.notify_all()
            self._not_full.notify_all()

    def __len__(self) -> int:
        with self._lock:
            return len(self._buffer)


if __name__ == "__main__":
    # 1. Stress test capacity=1 with 4 producers and 4 consumers (catches single-Condition notify() deadlock!)
    q: BoundedBlockingQueue[int] = BoundedBlockingQueue(capacity=1)
    consumed: List[int] = []
    consumed_lock = threading.Lock()
    items_per_producer = 100
    num_producers = 4

    def producer(pid: int) -> None:
        base = pid * items_per_producer
        for offset in range(items_per_producer):
            q.put(base + offset, timeout=2.0)

    def consumer() -> None:
        while True:
            try:
                item = q.get(timeout=2.0)
            except QueueClosedError:
                return
            with consumed_lock:
                consumed.append(item)

    producers = [threading.Thread(target=producer, args=(p,)) for p in range(num_producers)]
    consumers = [threading.Thread(target=consumer) for _ in range(4)]
    for t in producers + consumers:
        t.start()
    for p in producers:
        p.join(timeout=5.0)
        assert not p.is_alive(), "producer hung!"
    q.close()  # Graceful shutdown wakes all idle consumers after buffer drains
    for c in consumers:
        c.join(timeout=5.0)
        assert not c.is_alive(), "consumer hung after close!"

    expected = list(range(num_producers * items_per_producer))
    assert sorted(consumed) == expected

    # 2. Edge case: put() timeout on full queue and get() timeout on empty queue
    small: BoundedBlockingQueue[str] = BoundedBlockingQueue(capacity=1)
    try:
        small.get(timeout=0.02)
        raise AssertionError("get() on empty queue must time out")
    except QueueEmptyError:
        pass

    small.put("a")
    try:
        small.put("b", timeout=0.02)
        raise AssertionError("put() on full queue must time out")
    except QueueFullError:
        pass
    assert small.get() == "a"

    # 3. Edge case: close() unblocks a waiting producer AND lets consumers drain buffered items first
    drain_q: BoundedBlockingQueue[str] = BoundedBlockingQueue(capacity=1)
    drain_q.put("buffered-item")
    producer_err: List[Exception] = []

    def blocked_producer() -> None:
        try:
            drain_q.put("late-item", timeout=2.0)
        except QueueClosedError as exc:
            producer_err.append(exc)

    bp = threading.Thread(target=blocked_producer)
    bp.start()
    time.sleep(0.02)
    drain_q.close()
    bp.join(timeout=2.0)
    assert len(producer_err) == 1
    # Buffered item is still drained before QueueClosedError is raised!
    assert drain_q.get() == "buffered-item"
    try:
        drain_q.get()
        raise AssertionError("drained closed queue must raise QueueClosedError")
    except QueueClosedError:
        pass

    # 4. Edge case: invalid capacity (0, negative, bool) rejected
    for bad_cap in (0, -3, True):
        try:
            BoundedBlockingQueue(bad_cap)  # type: ignore[arg-type]
            raise AssertionError("invalid capacity must fail")
        except ValueError:
            pass

    print("Producer-Consumer with Condition variables verified!")
