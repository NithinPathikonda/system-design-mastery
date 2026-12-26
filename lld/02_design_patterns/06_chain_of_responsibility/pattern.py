"""
Chain of Responsibility Pattern (Behavioral) - SDE-III Implementation
Scenario: HTTP Middleware Pipeline (Auth -> RateLimit -> BodyValidation -> Endpoint).

Each handler either short-circuits with a structured HttpResponse or forwards
the immutable HttpRequest to the next handler. Linking rejects cycles up front,
and stateful handlers (RateLimitHandler) guard state with locks released before
calling downstream handlers.
"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import hmac
import threading
import time
from typing import Callable, Deque, Dict, Optional, Set

Clock = Callable[[], float]


class ChainError(Exception):
    """Base error for middleware chain construction or execution."""


class ChainCycleError(ChainError):
    """Raised when linking handlers would introduce a cycle."""


@dataclass(frozen=True)
class HttpRequest:
    user_token: Optional[str]
    client_ip: str
    body: str


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    message: str
    handled_by: str


class MiddlewareHandler:
    def __init__(self, next_handler: Optional[MiddlewareHandler] = None) -> None:
        self._next: Optional[MiddlewareHandler] = None
        if next_handler is not None:
            self.set_next(next_handler)

    def set_next(self, handler: MiddlewareHandler) -> MiddlewareHandler:
        # Reject cycles before any request ever enters the chain.
        cursor: Optional[MiddlewareHandler] = handler
        while cursor is not None:
            if cursor is self:
                raise ChainCycleError(
                    f"linking '{self.__class__.__name__}' -> '{handler.__class__.__name__}' creates a cycle"
                )
            cursor = cursor._next
        self._next = handler
        return handler

    def handle(self, request: HttpRequest) -> HttpResponse:
        if self._next is not None:
            return self._next.handle(request)
        return HttpResponse(200, "OK", self.__class__.__name__)


class AuthenticationHandler(MiddlewareHandler):
    def __init__(
        self,
        valid_tokens: Set[str],
        next_handler: Optional[MiddlewareHandler] = None,
    ) -> None:
        super().__init__(next_handler)
        self._valid_tokens = tuple(valid_tokens)

    def handle(self, request: HttpRequest) -> HttpResponse:
        token = request.user_token or ""
        matched = any(hmac.compare_digest(token, valid) for valid in self._valid_tokens)
        if not token or not matched:
            return HttpResponse(401, "Unauthorized: invalid or missing token", "AuthenticationHandler")
        return super().handle(request)


class RateLimitHandler(MiddlewareHandler):
    """Thread-safe sliding-window per-IP rate limiter."""

    def __init__(
        self,
        max_requests: int,
        window_s: float,
        clock: Clock = time.monotonic,
        next_handler: Optional[MiddlewareHandler] = None,
    ) -> None:
        super().__init__(next_handler)
        if max_requests < 1 or window_s <= 0:
            raise ChainError("max_requests must be >= 1 and window_s > 0")
        self._max_requests = max_requests
        self._window_s = window_s
        self._clock = clock
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def handle(self, request: HttpRequest) -> HttpResponse:
        now = self._clock()
        cutoff = now - self._window_s
        with self._lock:
            bucket = self._hits.setdefault(request.client_ip, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                return HttpResponse(429, f"Too Many Requests from {request.client_ip}", "RateLimitHandler")
            bucket.append(now)
        # Forward outside the lock so downstream handlers never block other IPs.
        return super().handle(request)


class BodyValidationHandler(MiddlewareHandler):
    def __init__(
        self,
        max_bytes: int = 1024,
        next_handler: Optional[MiddlewareHandler] = None,
    ) -> None:
        super().__init__(next_handler)
        self._max_bytes = max_bytes

    def handle(self, request: HttpRequest) -> HttpResponse:
        if not request.body.strip():
            return HttpResponse(400, "Bad Request: empty body", "BodyValidationHandler")
        if len(request.body.encode("utf-8")) > self._max_bytes:
            return HttpResponse(413, "Payload Too Large", "BodyValidationHandler")
        return super().handle(request)


class EndpointHandler(MiddlewareHandler):
    """Terminal handler that executes business logic only when all checks pass."""

    def __init__(self, action: Callable[[HttpRequest], str]) -> None:
        super().__init__()
        self._action = action
        self.calls = 0

    def handle(self, request: HttpRequest) -> HttpResponse:
        self.calls += 1
        result = self._action(request)
        return HttpResponse(200, result, "EndpointHandler")


if __name__ == "__main__":
    now = [0.0]
    auth = AuthenticationHandler(valid_tokens={"valid_token"})
    rate = RateLimitHandler(max_requests=2, window_s=10.0, clock=lambda: now[0])
    valid = BodyValidationHandler(max_bytes=64)
    endpoint = EndpointHandler(lambda req: f"processed:{req.body}")

    auth.set_next(rate).set_next(valid).set_next(endpoint)

    # 1. Valid request passes the entire chain
    r_ok = HttpRequest(user_token="valid_token", client_ip="10.0.0.1", body='{"data": 123}')
    resp = auth.handle(r_ok)
    assert resp == HttpResponse(200, 'processed:{"data": 123}', "EndpointHandler")
    assert endpoint.calls == 1

    # 2. Edge case: invalid token short-circuits at Auth without consuming rate-limit quota or hitting endpoint
    r_unauth = HttpRequest(user_token="wrong", client_ip="10.0.0.1", body='{"data": 1}')
    resp_401 = auth.handle(r_unauth)
    assert resp_401.status_code == 401 and resp_401.handled_by == "AuthenticationHandler"
    assert endpoint.calls == 1

    # 3. Edge case: per-IP rate limiting isolates IPs and recovers after window expires
    assert auth.handle(r_ok).status_code == 200  # 2nd hit for 10.0.0.1
    resp_429 = auth.handle(r_ok)                # 3rd hit within 10s -> throttled
    assert resp_429.status_code == 429 and resp_429.handled_by == "RateLimitHandler"
    assert endpoint.calls == 2

    # Different IP is unaffected by 10.0.0.1's throttling
    r_other_ip = HttpRequest(user_token="valid_token", client_ip="10.0.0.2", body='{"ok": true}')
    assert auth.handle(r_other_ip).status_code == 200
    assert endpoint.calls == 3

    # Advancing clock past window lets 10.0.0.1 pass again
    now[0] = 10.5
    assert auth.handle(r_ok).status_code == 200
    assert endpoint.calls == 4

    # 4. Edge case: whitespace-only body and oversized body rejected before endpoint
    r_blank = HttpRequest(user_token="valid_token", client_ip="10.0.0.2", body="   \n\t ")
    assert auth.handle(r_blank).status_code == 400
    r_huge = HttpRequest(user_token="valid_token", client_ip="10.0.0.3", body="x" * 100)
    assert auth.handle(r_huge).status_code == 413
    assert endpoint.calls == 4

    # 5. Edge case: linking a cycle is rejected immediately
    try:
        endpoint.set_next(auth)
        raise AssertionError("cycle in chain must be rejected")
    except ChainCycleError:
        pass

    # 6. Edge case: handler exception propagates cleanly and does not leak rate-limit lock
    broken_endpoint = EndpointHandler(lambda _req: (_ for _ in ()).throw(RuntimeError("db down")))
    valid.set_next(broken_endpoint)
    try:
        auth.handle(HttpRequest(user_token="valid_token", client_ip="10.0.0.9", body="hello"))
        raise AssertionError("downstream exception must propagate")
    except RuntimeError:
        pass
    # Rate limiter lock is still free for subsequent requests
    valid.set_next(endpoint)
    assert auth.handle(HttpRequest(user_token="valid_token", client_ip="10.0.0.9", body="hello")).status_code == 200

    print("Chain of Responsibility pattern verified!")
