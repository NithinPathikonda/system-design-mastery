"""
Multi-Provider LLM Gateway - AI/ML Machine Coding Solution

One entry point in front of several model providers. Handles routing (Strategy),
fallback, retries, circuit breaking (State), tenant token budgets and caching.
Providers here are fakes: nothing in this file touches the network.
"""

from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum, auto
import hashlib
import json
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

Clock = Callable[[], float]


class GatewayError(Exception):
    """Base error for the gateway."""


class BudgetExceededError(GatewayError):
    pass


class AllProvidersFailedError(GatewayError):
    pass


class TransientProviderError(GatewayError):
    """429, 5xx, timeout: worth a retry or a fallback."""


class InvalidRequestError(GatewayError):
    """4xx: wrong everywhere, so never retry and never fall back."""


@dataclass(frozen=True)
class LLMRequest:
    tenant_id: str
    prompt: str
    max_output_tokens: int = 256
    temperature: float = 0.0


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class LLMResponse:
    text: str
    provider: str
    total_tokens: int
    cached: bool = False


class LLMProvider(Protocol):
    name: str
    cost_per_1k_tokens: float

    def complete(self, request: LLMRequest) -> Completion: ...


# --- Routing strategies -------------------------------------------------------

class RoutingStrategy(Protocol):
    def order(self, request: LLMRequest, providers: Sequence[LLMProvider]) -> List[LLMProvider]: ...


class PriorityRouting:
    def order(self, request: LLMRequest, providers: Sequence[LLMProvider]) -> List[LLMProvider]:
        return list(providers)


class CheapestFirstRouting:
    def order(self, request: LLMRequest, providers: Sequence[LLMProvider]) -> List[LLMProvider]:
        return sorted(providers, key=lambda p: p.cost_per_1k_tokens)


# --- Circuit breaker ----------------------------------------------------------

class CircuitState(Enum):
    CLOSED = auto()
    OPEN = auto()
    HALF_OPEN = auto()


class CircuitBreaker:
    """Stops sending traffic to a failing provider, then lets one probe test it."""

    def __init__(self, failure_threshold: int, cooldown_s: float, clock: Clock) -> None:
        self._threshold = failure_threshold
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._state

    def try_acquire(self) -> bool:
        with self._lock:
            if self._state is CircuitState.CLOSED:
                return True
            if self._state is CircuitState.OPEN and self._clock() - self._opened_at >= self._cooldown_s:
                self._state = CircuitState.HALF_OPEN
                return True  # exactly one caller becomes the probe
            return False

    def record_success(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failures = 0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._state is CircuitState.HALF_OPEN or self._failures >= self._threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()


# --- Token budget -------------------------------------------------------------

class TokenBudget:
    """
    Reserve the worst case before the call, settle the real usage after it.
    Checking without reserving lets N parallel calls all pass and overspend.
    """

    def __init__(self, limits: Mapping[str, int]) -> None:
        self._limits = dict(limits)
        self._committed: Dict[str, int] = {}  # used + reserved
        self._lock = threading.Lock()

    def reserve(self, tenant_id: str, tokens: int) -> None:
        with self._lock:
            committed = self._committed.get(tenant_id, 0)
            if committed + tokens > self._limits.get(tenant_id, 0):
                raise BudgetExceededError(tenant_id)
            self._committed[tenant_id] = committed + tokens

    def settle(self, tenant_id: str, reserved: int, actual: int) -> None:
        with self._lock:
            self._committed[tenant_id] += actual - reserved

    def committed(self, tenant_id: str) -> int:
        with self._lock:
            return self._committed.get(tenant_id, 0)


# --- Response cache -----------------------------------------------------------

class ResponseCache:
    """LRU + TTL. The key includes the tenant so one tenant never sees another's answer."""

    def __init__(self, capacity: int, ttl_s: float, clock: Clock) -> None:
        self._capacity = capacity
        self._ttl_s = ttl_s
        self._clock = clock
        self._entries: "OrderedDict[str, Tuple[float, LLMResponse]]" = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(r: LLMRequest) -> str:
        # JSON, not string concatenation: ("a", "bc") and ("ab", "c") must differ.
        raw = json.dumps([r.tenant_id, r.prompt, r.max_output_tokens, r.temperature])
        return hashlib.sha256(raw.encode()).hexdigest()

    def get(self, request: LLMRequest) -> Optional[LLMResponse]:
        key = self.key(request)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self._clock() >= entry[0]:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def put(self, request: LLMRequest, response: LLMResponse) -> None:
        with self._lock:
            key = self.key(request)
            self._entries[key] = (self._clock() + self._ttl_s, response)
            self._entries.move_to_end(key)
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)


# --- Facade -------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """Rough upper guess (~3 chars/token). Production code uses the model's own tokenizer."""
    return len(text) // 3 + 1


class LLMGateway:
    def __init__(
        self,
        providers: Sequence[LLMProvider],
        budget: TokenBudget,
        routing: Optional[RoutingStrategy] = None,
        attempts_per_provider: int = 2,
        backoff_s: float = 0.2,
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        clock: Clock = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._providers = list(providers)
        self._budget = budget
        self._routing = routing or PriorityRouting()
        self._attempts = attempts_per_provider
        self._backoff_s = backoff_s
        self._sleep = sleep
        self._cache = ResponseCache(capacity=1000, ttl_s=300, clock=clock)
        self.breakers = {p.name: CircuitBreaker(failure_threshold, cooldown_s, clock) for p in providers}

    def complete(self, request: LLMRequest) -> LLMResponse:
        cacheable = request.temperature == 0  # sampled answers are meant to vary
        if cacheable and (hit := self._cache.get(request)) is not None:
            return LLMResponse(hit.text, hit.provider, 0, cached=True)

        reserved = estimate_tokens(request.prompt) + request.max_output_tokens
        self._budget.reserve(request.tenant_id, reserved)
        actual = 0  # a failed request gives its whole reservation back
        try:
            provider, completion = self._call_with_fallback(request)
            actual = completion.input_tokens + completion.output_tokens
        finally:
            self._budget.settle(request.tenant_id, reserved, actual)

        response = LLMResponse(completion.text, provider.name, actual)
        if cacheable:
            self._cache.put(request, response)
        return response

    def _call_with_fallback(self, request: LLMRequest) -> Tuple[LLMProvider, Completion]:
        errors: List[str] = []
        for provider in self._routing.order(request, self._providers):
            breaker = self.breakers[provider.name]
            for attempt in range(self._attempts):
                if not breaker.try_acquire():
                    errors.append(f"{provider.name}: circuit open")
                    break
                try:
                    completion = provider.complete(request)
                except TransientProviderError as error:
                    breaker.record_failure()
                    errors.append(f"{provider.name}: {error}")
                    if attempt + 1 < self._attempts:
                        self._sleep(self._backoff_s * 2 ** attempt)  # add jitter in production
                except InvalidRequestError:
                    breaker.record_success()  # the provider is healthy, the request is not
                    raise
                except BaseException:
                    breaker.record_failure()  # never leave a half-open probe dangling
                    raise
                else:
                    breaker.record_success()
                    return provider, completion
        raise AllProvidersFailedError("; ".join(errors))


class FakeProvider:
    def __init__(self, name: str, cost: float, error: Optional[Exception] = None) -> None:
        self.name = name
        self.cost_per_1k_tokens = cost
        self.error = error
        self.calls = 0
        self._lock = threading.Lock()

    def complete(self, request: LLMRequest) -> Completion:
        with self._lock:
            self.calls += 1
        if self.error is not None:
            raise self.error
        return Completion(f"{self.name} says hi", 5, 5)


if __name__ == "__main__":
    now = [0.0]
    options = dict(clock=lambda: now[0], sleep=lambda s: None)

    print("=== Fallback, then the circuit opens and the bad provider is skipped ===")
    primary = FakeProvider("primary", 5.0, TransientProviderError("503"))
    backup = FakeProvider("backup", 1.0)
    budget = TokenBudget({"acme": 100_000})
    gw = LLMGateway([primary, backup], budget, **options)
    for i in range(5):
        assert gw.complete(LLMRequest("acme", f"q{i}")).provider == "backup"
    assert primary.calls == 3 and gw.breakers["primary"].state is CircuitState.OPEN

    print("=== After the cooldown one probe heals it ===")
    primary.error, now[0] = None, 31.0
    assert gw.complete(LLMRequest("acme", "probe")).provider == "primary"
    assert gw.breakers["primary"].state is CircuitState.CLOSED

    print("=== Cache: free on repeat, isolated by tenant, skipped when sampling ===")
    budget = TokenBudget({"a": 1000, "b": 1000})
    solo = FakeProvider("solo", 1.0)
    gw = LLMGateway([solo], budget, **options)
    assert not gw.complete(LLMRequest("a", "hi")).cached
    assert gw.complete(LLMRequest("a", "hi")).cached and budget.committed("a") == 10
    assert not gw.complete(LLMRequest("b", "hi")).cached
    for _ in range(2):
        assert not gw.complete(LLMRequest("a", "hi", temperature=0.9)).cached

    print("=== Invalid request: no retry, no fallback, reservation refunded ===")
    bad, never = FakeProvider("bad", 1.0, InvalidRequestError("400")), FakeProvider("never", 1.0)
    budget = TokenBudget({"a": 1000})
    try:
        LLMGateway([bad, never], budget, **options).complete(LLMRequest("a", "x"))
        raise AssertionError("should have failed")
    except InvalidRequestError:
        assert (bad.calls, never.calls, budget.committed("a")) == (1, 0, 0)

    print("=== Budget cannot be overspent by 50 parallel reservations ===")
    budget, granted = TokenBudget({"a": 1000}), []

    def reserve() -> None:
        try:
            budget.reserve("a", 100)
            granted.append(1)
        except BudgetExceededError:
            pass

    threads = [threading.Thread(target=reserve) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(granted) == 10 and budget.committed("a") == 1000

    print("=== Routing is pluggable ===")
    gw = LLMGateway([FakeProvider("big", 9.0), FakeProvider("small", 0.5)], TokenBudget({"a": 1000}),
                    routing=CheapestFirstRouting(), **options)
    assert gw.complete(LLMRequest("a", "x")).provider == "small"
    print("LLM gateway verified!")
