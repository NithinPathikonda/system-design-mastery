"""
Rate Limiter - SDE-III Machine Coding Solution

Strategy: three algorithms behind one interface.
  TokenBucket     allows bursts up to its capacity, with a steady average rate.
  SlidingWindowLog is exact, but stores one timestamp per accepted request.
  LeakyBucket     smooths: accepted requests get a delay, so output leaves at a fixed rate.
Threads : clients are spread over shards, each with its own lock, so clients in
          different shards never wait for each other.
This limits one process. Several servers need shared state, for example in Redis.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


class RateLimitError(Exception):
    """Base error for the limiter."""


class InvalidConfigError(RateLimitError):
    pass


class InvalidCostError(RateLimitError):
    """The cost is not positive, or could never fit within the limit."""


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: float = 0.0  # when rejected: earliest time worth trying again (HTTP Retry-After)
    delay_s: float = 0.0        # when allowed by a leaky bucket: wait this long before starting


class Algorithm(Protocol):
    """State for one client. Not thread-safe by itself: the service holds the lock."""

    limit: int

    def check(self, now: float, cost: int) -> Decision: ...

    def is_idle(self, now: float) -> bool:
        """True when this state equals a brand new one, so it can be dropped safely."""
        ...


def _require_positive(**values: float) -> None:
    for name, value in values.items():
        if not (math.isfinite(value) and value > 0):  # NaN passes a plain `value <= 0` check
            raise InvalidConfigError(f"{name} must be a positive number")


class TokenBucket:
    def __init__(self, now: float, capacity: int, refill_per_s: float) -> None:
        _require_positive(capacity=capacity, refill_per_s=refill_per_s)
        self.limit = capacity
        self._refill_per_s = refill_per_s
        self._tokens = float(capacity)
        self._updated_at = now

    def check(self, now: float, cost: int) -> Decision:
        self._refill(now)
        if self._tokens >= cost:
            self._tokens -= cost
            return Decision(True)
        return Decision(False, retry_after_s=(cost - self._tokens) / self._refill_per_s)

    def is_idle(self, now: float) -> bool:
        self._refill(now)
        return self._tokens >= self.limit

    def _refill(self, now: float) -> None:
        if now <= self._updated_at:
            return  # a clock that steps back must not take tokens away
        earned = (now - self._updated_at) * self._refill_per_s
        self._tokens = min(float(self.limit), self._tokens + earned)
        self._updated_at = now


class SlidingWindowLog:
    def __init__(self, now: float, max_requests: int, window_s: float) -> None:
        _require_positive(max_requests=max_requests, window_s=window_s)
        self.limit = max_requests
        self._window_s = window_s
        self._accepted: deque[float] = deque()

    def check(self, now: float, cost: int) -> Decision:
        self._forget_old(now)
        excess = len(self._accepted) + cost - self.limit
        if excess <= 0:
            self._accepted.extend([now] * cost)
            return Decision(True)
        # Enough room appears once the `excess` oldest entries have left the window.
        return Decision(False, retry_after_s=self._accepted[excess - 1] + self._window_s - now)

    def is_idle(self, now: float) -> bool:
        self._forget_old(now)
        return not self._accepted

    def _forget_old(self, now: float) -> None:
        while self._accepted and now - self._accepted[0] >= self._window_s:
            self._accepted.popleft()


class LeakyBucket:
    def __init__(self, now: float, queue_size: int, leak_per_s: float) -> None:
        _require_positive(queue_size=queue_size, leak_per_s=leak_per_s)
        self.limit = queue_size
        self._leak_per_s = leak_per_s
        self._free_at = now  # when everything accepted so far has left

    def check(self, now: float, cost: int) -> Decision:
        delay = max(0.0, self._free_at - now)
        excess = delay * self._leak_per_s + cost - self.limit
        if excess > 1e-9:  # tolerate float rounding
            return Decision(False, retry_after_s=excess / self._leak_per_s)
        self._free_at = now + delay + cost / self._leak_per_s
        return Decision(True, delay_s=delay)

    def is_idle(self, now: float) -> bool:
        return now >= self._free_at


@dataclass
class _Shard:
    lock: threading.Lock = field(default_factory=threading.Lock)
    clients: dict[str, Algorithm] = field(default_factory=dict)


class RateLimiter:
    def __init__(self, new_client: Callable[[float], Algorithm], shards: int = 16,
                 clock: Callable[[], float] = time.monotonic) -> None:
        _require_positive(shards=shards)
        new_client(clock())  # fail on a bad configuration now, not on the first request
        self._new_client = new_client
        self._clock = clock
        self._shards = [_Shard() for _ in range(shards)]

    def check(self, client_id: str, cost: int = 1) -> Decision:
        # A negative cost would add tokens.
        if not isinstance(cost, int) or isinstance(cost, bool) or cost <= 0:
            raise InvalidCostError("cost must be a positive whole number")
        shard = self._shards[hash(client_id) % len(self._shards)]
        with shard.lock:
            now = self._clock()  # read inside the lock, so time never runs backwards for a client
            state = shard.clients.get(client_id) or self._new_client(now)
            if cost > state.limit:
                raise InvalidCostError(f"cost {cost} can never fit in a limit of {state.limit}")
            shard.clients[client_id] = state  # only valid requests use memory
            return state.check(now, cost)

    def purge_idle(self) -> int:
        """Call from a timer. Without it, one entry per client ever seen stays in memory."""
        removed = 0
        for shard in self._shards:
            with shard.lock:
                now = self._clock()
                idle = [client for client, state in shard.clients.items() if state.is_idle(now)]
                for client in idle:
                    del shard.clients[client]
                removed += len(idle)
        return removed


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    now = [100.0]
    clock = lambda: now[0]

    print("=== Token bucket: burst, then a steady rate; clients are separate ===")
    bucket = RateLimiter(lambda t: TokenBucket(t, capacity=3, refill_per_s=2), clock=clock)
    assert [bucket.check("a").allowed for _ in range(4)] == [True, True, True, False]
    assert bucket.check("a").retry_after_s == 0.5 and bucket.check("b").allowed
    now[0] += 0.5
    assert bucket.check("a").allowed and not bucket.check("a").allowed
    rejects(InvalidCostError, lambda: bucket.check("a", cost=-5))
    rejects(InvalidCostError, lambda: bucket.check("a", cost=4))

    now[0] -= 5
    assert bucket.check("b").allowed  # time went back, but no tokens were lost
    now[0] += 5
    rejects(InvalidConfigError, lambda: RateLimiter(lambda t: LeakyBucket(t, 1, float("nan"))))
    rejects(InvalidCostError, lambda: bucket.check("a", cost=0.5))  # type: ignore[arg-type]
    strict = RateLimiter(lambda t: TokenBucket(t, 1, 1), clock=clock)
    rejects(InvalidCostError, lambda: strict.check("new", cost=99))
    now[0] += 60
    assert strict.purge_idle() == 0  # the rejected client was never stored

    print("=== Sliding window: no double burst around a boundary ===")
    window = RateLimiter(lambda t: SlidingWindowLog(t, max_requests=2, window_s=10), clock=clock)
    start = now[0]
    assert window.check("a").allowed
    now[0] = start + 9
    assert window.check("a").allowed
    assert window.check("a").retry_after_s == 1 and window.check("a", cost=2).retry_after_s == 10
    now[0] = start + 10
    assert window.check("a").allowed and not window.check("a").allowed

    print("=== Leaky bucket: accepted requests leave one per second ===")
    leaky = RateLimiter(lambda t: LeakyBucket(t, queue_size=3, leak_per_s=1), clock=clock)
    assert [leaky.check("a").delay_s for _ in range(3)] == [0, 1, 2]
    assert leaky.check("a") == Decision(False, retry_after_s=1)
    now[0] += 1
    assert leaky.check("a") == Decision(True, delay_s=2)

    print("=== Idle clients are forgotten; busy ones are kept ===")
    now[0] += 0.5
    busy = RateLimiter(lambda t: TokenBucket(t, capacity=1, refill_per_s=1), clock=clock)
    busy.check("old")
    now[0] += 1
    busy.check("new")
    assert busy.purge_idle() == 1 and not busy.check("new").allowed

    print("=== 200 parallel requests against a limit of 50: exactly 50 pass ===")
    rejects(InvalidConfigError, lambda: RateLimiter(lambda t: TokenBucket(t, 0, 1)))
    for make in (lambda t: TokenBucket(t, 50, 1), lambda t: SlidingWindowLog(t, 50, 60),
                 lambda t: LeakyBucket(t, 50, 1)):
        limiter, passed = RateLimiter(make, clock=clock), []
        threads = [threading.Thread(target=lambda: passed.append(limiter.check("t").allowed))
                   for _ in range(200)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sum(passed) == 50
    print("Rate limiter verified!")
