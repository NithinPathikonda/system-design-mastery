"""
Dynamic Batching Inference Server - AI/ML Machine Coding Solution

A GPU runs 32 inputs in nearly the time of 1, but requests arrive one by one.
The batcher holds the first request for at most `max_wait_s` while others join it.

Covers: size-or-deadline flush, backpressure, request timeouts, cancellation,
poison-input isolation, and graceful shutdown.
"""

from __future__ import annotations
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
import threading
import time
from typing import Callable, Deque, Generic, List, Optional, Sequence, TypeVar

In = TypeVar("In")
Out = TypeVar("Out")
BatchModel = Callable[[Sequence[In]], Sequence[Out]]


class InferenceError(Exception):
    """Base error for the serving layer."""


class QueueFullError(InferenceError):
    """Shed load now (HTTP 429) instead of timing out later."""


class RequestExpiredError(InferenceError):
    pass


class ServerClosedError(InferenceError):
    pass


class ModelContractError(InferenceError):
    pass


@dataclass(frozen=True)
class BatchConfig:
    max_batch_size: int = 32
    max_wait_s: float = 0.005
    max_queue_size: int = 1000

    def __post_init__(self) -> None:
        if self.max_batch_size < 1 or self.max_queue_size < 1 or self.max_wait_s < 0:
            raise ValueError("invalid batch configuration")


@dataclass
class _Request(Generic[In, Out]):
    payload: In
    enqueued_at: float
    expires_at: Optional[float]
    future: "Future[Out]" = field(default_factory=Future)


class DynamicBatcher(Generic[In, Out]):
    def __init__(self, model: "BatchModel[In, Out]", config: BatchConfig = BatchConfig()) -> None:
        self._model = model
        self._config = config
        self._queue: Deque[_Request[In, Out]] = deque()
        self._cond = threading.Condition()
        self._closed = False
        self.batch_sizes: List[int] = []  # written by the worker thread only
        self._worker = threading.Thread(target=self._run, name="batcher", daemon=True)
        self._worker.start()

    def submit(self, payload: In, timeout_s: Optional[float] = None) -> "Future[Out]":
        now = time.monotonic()
        request: _Request[In, Out] = _Request(payload, now, None if timeout_s is None else now + timeout_s)
        with self._cond:
            if self._closed:
                raise ServerClosedError("server is shutting down")
            if len(self._queue) >= self._config.max_queue_size:
                raise QueueFullError("inference queue is full")
            self._queue.append(request)
            self._cond.notify()
        return request.future

    def close(self) -> None:
        """Refuse new work, finish everything already accepted."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._worker.join()

    def _next_batch(self) -> Optional[List[_Request[In, Out]]]:
        with self._cond:
            while not self._queue and not self._closed:
                self._cond.wait()
            if not self._queue:
                return None
            # The clock starts when the oldest request arrived, not when we woke up.
            flush_at = self._queue[0].enqueued_at + self._config.max_wait_s
            while len(self._queue) < self._config.max_batch_size and not self._closed:
                remaining = flush_at - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
            size = min(len(self._queue), self._config.max_batch_size)
            return [self._queue.popleft() for _ in range(size)]

    def _run(self) -> None:
        while (batch := self._next_batch()) is not None:
            now = time.monotonic()
            runnable = []
            for r in batch:
                if not r.future.set_running_or_notify_cancel():
                    continue  # caller cancelled: do not spend GPU on it
                if r.expires_at is not None and now >= r.expires_at:
                    r.future.set_exception(RequestExpiredError("expired while queued"))
                else:
                    runnable.append(r)
            if runnable:
                self._execute(runnable)

    def _execute(self, batch: List[_Request[In, Out]]) -> None:
        """The model runs outside the lock, so callers can keep submitting."""
        self.batch_sizes.append(len(batch))
        try:
            outputs = self._model([r.payload for r in batch])
            if len(outputs) != len(batch):
                raise ModelContractError(f"{len(batch)} inputs but {len(outputs)} outputs")
        except ModelContractError as error:
            for r in batch:
                r.future.set_exception(error)
        except Exception as error:
            if len(batch) == 1:
                batch[0].future.set_exception(error)
                return
            # One bad input must not fail its neighbours: bisect to isolate it in O(log n) depth.
            mid = len(batch) // 2
            self._execute(batch[:mid])
            self._execute(batch[mid:])
        else:
            for r, out in zip(batch, outputs):
                r.future.set_result(out)


if __name__ == "__main__":
    def model(xs: Sequence[int]) -> List[int]:
        time.sleep(0.01)  # fixed cost per call, like a GPU forward pass
        if any(x < 0 for x in xs):
            raise ValueError("negative input")
        return [x * 2 for x in xs]

    print("=== 200 concurrent callers are batched, results are not mixed up ===")
    server = DynamicBatcher(model, BatchConfig(max_batch_size=32, max_wait_s=0.02))
    with ThreadPoolExecutor(50) as pool:
        results = list(pool.map(lambda x: server.submit(x).result(timeout=5), range(200)))
    assert results == [x * 2 for x in range(200)]
    print(f"200 requests in {len(server.batch_sizes)} model calls, largest batch {max(server.batch_sizes)}")
    assert len(server.batch_sizes) < 100 and max(server.batch_sizes) <= 32

    print("=== A lone request is flushed by the deadline ===")
    assert server.submit(7).result(timeout=1) == 14

    print("=== Poison input only fails itself ===")
    futures = [server.submit(x) for x in (1, 2, -1, 4)]
    assert isinstance(futures[2].exception(timeout=5), ValueError)
    assert [futures[i].result(timeout=5) for i in (0, 1, 3)] == [2, 4, 8]
    server.close()

    print("=== Backpressure, expiry, cancel, graceful shutdown ===")
    started, gate = threading.Event(), threading.Event()

    def blocked(xs: Sequence[int]) -> List[int]:
        started.set()
        gate.wait(5)
        return list(xs)

    small = DynamicBatcher(blocked, BatchConfig(max_batch_size=1, max_wait_s=0, max_queue_size=3))
    running = small.submit(1)
    assert started.wait(5)  # the worker now holds request 1
    expiring, cancelled, waiting = small.submit(2, timeout_s=0.01), small.submit(3), small.submit(4)
    try:
        small.submit(5)
        raise AssertionError("queue should be full")
    except QueueFullError:
        pass
    assert cancelled.cancel()
    time.sleep(0.02)
    gate.set()
    small.close()
    assert isinstance(expiring.exception(), RequestExpiredError)
    assert running.result() == 1 and waiting.result() == 4
    try:
        small.submit(6)
        raise AssertionError("server should be closed")
    except ServerClosedError:
        pass
    print("Dynamic batcher verified!")
