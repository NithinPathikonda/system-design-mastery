"""
Decorator Pattern (Structural) - SDE-III Implementation
Scenario: Layering Bounded LRU+TTL Caching and Latency/Error Metrics around a DataService.

Demonstrates transparent runtime composition without subclass explosion,
lock-free upstream calls inside CachingDecorator, exception-safe metrics
recording, tenant-isolated cache keys, and why wrapping order matters.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

Clock = Callable[[], float]


class DataServiceError(Exception):
    """Base error for data service operations."""


class InvalidRequestError(DataServiceError):
    """Raised when a request has an empty tenant_id or key."""


class InvalidDecoratorConfigError(DataServiceError):
    """Raised when decorator capacity or TTL is invalid."""


@dataclass(frozen=True)
class DataRequest:
    tenant_id: str
    key: str

    def __post_init__(self) -> None:
        if not self.tenant_id.strip():
            raise InvalidRequestError("tenant_id must be non-empty")
        if not self.key.strip():
            raise InvalidRequestError("key must be non-empty")


@dataclass(frozen=True)
class MetricRecord:
    tenant_id: str
    key: str
    elapsed_ms: float
    ok: bool


class DataService(Protocol):
    def fetch_data(self, request: DataRequest) -> str:
        ...


class SlowDatabaseService:
    """Core concrete component simulating an upstream database."""

    def __init__(self, delay_s: float = 0.01, fail_keys: set[str] | None = None) -> None:
        self._delay_s = delay_s
        self._fail_keys = set(fail_keys or ())
        self.calls = 0
        self._lock = threading.Lock()

    def fetch_data(self, request: DataRequest) -> str:
        with self._lock:
            self.calls += 1
        if self._delay_s > 0:
            time.sleep(self._delay_s)
        if request.key in self._fail_keys:
            raise ConnectionError(f"upstream DB failed for key '{request.key}'")
        return f"{request.tenant_id}:{request.key}:value"


class CachingDecorator:
    """
    Bounded LRU + TTL caching decorator keyed by (tenant_id, key) tuple.

    Never holds the cache lock while calling the wrapped DataService, and never
    caches exceptions. Tuple keys avoid concatenation collisions such as
    ("a", "bc") vs ("ab", "c").
    """

    def __init__(
        self,
        wrapped: DataService,
        capacity: int = 128,
        ttl_s: float = 60.0,
        clock: Clock = time.monotonic,
    ) -> None:
        if capacity < 1:
            raise InvalidDecoratorConfigError(f"capacity must be >= 1, got {capacity}")
        if ttl_s <= 0:
            raise InvalidDecoratorConfigError(f"ttl_s must be > 0, got {ttl_s}")
        self._wrapped = wrapped
        self._capacity = capacity
        self._ttl_s = ttl_s
        self._clock = clock
        self._entries: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def fetch_data(self, request: DataRequest) -> str:
        cache_key = (request.tenant_id, request.key)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(cache_key)
            if entry is not None:
                expires_at, value = entry
                if now < expires_at:
                    self._entries.move_to_end(cache_key)
                    self.hits += 1
                    return value
                del self._entries[cache_key]
            self.misses += 1

        # Upstream call runs completely outside the lock; exceptions propagate uncached.
        value = self._wrapped.fetch_data(request)

        with self._lock:
            self._entries[cache_key] = (self._clock() + self._ttl_s, value)
            self._entries.move_to_end(cache_key)
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        return value


class MetricsTimingDecorator:
    """Records latency and success/failure even when the wrapped service raises."""

    def __init__(
        self,
        wrapped: DataService,
        sink: Callable[[MetricRecord], None] | None = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        self._wrapped = wrapped
        self._sink = sink
        self._clock = clock
        self._records: list[MetricRecord] = []
        self.sink_errors = 0
        self._lock = threading.Lock()

    @property
    def records(self) -> tuple[MetricRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def fetch_data(self, request: DataRequest) -> str:
        start = self._clock()
        ok = False
        try:
            result = self._wrapped.fetch_data(request)
            ok = True
            return result
        finally:
            elapsed_ms = (self._clock() - start) * 1000.0
            rec = MetricRecord(request.tenant_id, request.key, elapsed_ms, ok)
            with self._lock:
                self._records.append(rec)
            if self._sink is not None:
                try:
                    self._sink(rec)
                except Exception:
                    # Monitoring must never fail the request or hide its error.
                    with self._lock:
                        self.sink_errors += 1


if __name__ == "__main__":
    fake_now = [0.0]
    clock = lambda: fake_now[0]

    # 1. Layering Metrics -> Caching -> DB: metrics see both miss and hit
    db = SlowDatabaseService(delay_s=0.0, fail_keys={"boom"})
    cached = CachingDecorator(db, capacity=2, ttl_s=10.0, clock=clock)
    service = MetricsTimingDecorator(cached)

    r1 = DataRequest("tenant-a", "user:101")
    assert service.fetch_data(r1) == "tenant-a:user:101:value"
    assert service.fetch_data(r1) == "tenant-a:user:101:value"
    assert db.calls == 1 and cached.misses == 1 and cached.hits == 1
    assert len(service.records) == 2 and all(m.ok for m in service.records)

    # 2. Edge case: tenant isolation & no string-concatenation key collisions
    assert service.fetch_data(DataRequest("a", "bc")) == "a:bc:value"
    assert service.fetch_data(DataRequest("ab", "c")) == "ab:c:value"
    assert db.calls == 3  # distinct tuples ("a", "bc") vs ("ab", "c")

    # 3. Edge case: LRU eviction (capacity=2 evicted r1) and TTL expiration
    assert service.fetch_data(r1) == "tenant-a:user:101:value"
    assert db.calls == 4  # r1 was evicted when ("ab", "c") filled capacity=2
    fake_now[0] = 10.0  # TTL expired
    assert service.fetch_data(r1) == "tenant-a:user:101:value"
    assert db.calls == 5

    # 4. Edge case: upstream error is recorded as ok=False and NEVER cached
    try:
        service.fetch_data(DataRequest("tenant-a", "boom"))
        raise AssertionError("upstream failure should propagate")
    except ConnectionError:
        pass
    assert service.records[-1].ok is False and service.records[-1].key == "boom"
    try:
        service.fetch_data(DataRequest("tenant-a", "boom"))
        raise AssertionError("failed key must not be cached")
    except ConnectionError:
        pass
    assert db.calls == 7  # both attempts hit DB

    # 5. Edge case: wrapping order changes semantics — Cache(Metrics(DB)) only times misses
    db2 = SlowDatabaseService(delay_s=0.0)
    inner_metrics = MetricsTimingDecorator(db2)
    outer_cache = CachingDecorator(inner_metrics, capacity=4, ttl_s=60.0, clock=clock)
    outer_cache.fetch_data(r1)
    outer_cache.fetch_data(r1)
    assert len(inner_metrics.records) == 1  # second call returned before reaching inner_metrics

    # 6. Edge case: invalid request & invalid config fail fast
    try:
        DataRequest("", "k")
        raise AssertionError("empty tenant_id must fail")
    except InvalidRequestError:
        pass
    try:
        CachingDecorator(db2, capacity=0)
        raise AssertionError("zero capacity must fail")
    except InvalidDecoratorConfigError:
        pass

    # Regression: a broken metrics sink must not fail the request
    def broken_sink(_record: MetricRecord) -> None:
        raise RuntimeError("metrics backend down")

    measured = MetricsTimingDecorator(SlowDatabaseService(0), sink=broken_sink)
    assert measured.fetch_data(DataRequest("t", "k")) == "t:k:value"
    assert measured.sink_errors == 1

    print("Decorator pattern verified!")
