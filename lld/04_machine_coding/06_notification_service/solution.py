"""
Multi-Channel Notification Service - SDE-III Machine Coding Solution

Strategy : one provider per channel (stand-ins for Twilio, SendGrid, FCM).
Decorator: retry and rate limiting wrap any provider without changing it.
Also     : user opt-outs, templates, and idempotency keys against double sends.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import math
import string
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple


class Channel(Enum):
    SMS = "sms"
    EMAIL = "email"
    PUSH = "push"


class Status(Enum):
    SENT = "sent"
    OPTED_OUT = "opted_out"
    NO_ADDRESS = "no_address"
    FAILED = "failed"
    DUPLICATE = "duplicate"        # already sent with this key
    IN_PROGRESS = "in_progress"    # another call with this key is sending now: ask again later
    KEY_CONFLICT = "key_conflict"  # this key was used for a different message: nothing was sent


class NotificationError(Exception):
    """Base error for the notification service."""


class TemplateError(NotificationError):
    pass


class UnknownUserError(NotificationError):
    pass


class TransientSendError(NotificationError):
    """Timeout or 5xx: worth retrying."""


class PermanentSendError(NotificationError):
    """Bad address: retrying cannot help."""


class InvalidConfigError(NotificationError):
    pass


class RateLimitedError(NotificationError):
    """Not transient: a retry after a fraction of a second would meet the same full quota."""


@dataclass(frozen=True)
class OutboundMessage:
    address: str
    body: str


@dataclass(frozen=True)
class User:
    user_id: str
    addresses: Mapping[Channel, str]


@dataclass(frozen=True)
class DeliveryResult:
    channel: Channel
    status: Status
    detail: str = ""


class Provider(Protocol):
    def send(self, message: OutboundMessage) -> None: ...


class RetryingProvider:
    """Decorator: exponential backoff, transient errors only."""

    def __init__(self, inner: Provider, max_attempts: int = 3, base_delay_s: float = 0.1,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        if max_attempts < 1 or not (math.isfinite(base_delay_s) and base_delay_s >= 0):
            raise InvalidConfigError("need at least 1 attempt and a delay that is not negative")
        self._inner = inner
        self._max_attempts = max_attempts
        self._base_delay_s = base_delay_s
        self._sleep = sleep

    def send(self, message: OutboundMessage) -> None:
        for attempt in range(1, self._max_attempts + 1):
            try:
                return self._inner.send(message)
            except TransientSendError:
                if attempt == self._max_attempts:
                    raise
                self._sleep(self._base_delay_s * 2 ** (attempt - 1))  # add jitter in production


class RateLimitedProvider:
    """Decorator: token bucket that protects the provider's quota."""

    def __init__(self, inner: Provider, capacity: int, refill_per_s: float,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if capacity < 1 or not (math.isfinite(refill_per_s) and refill_per_s > 0):
            raise InvalidConfigError("capacity and refill rate must be positive")
        self._inner = inner
        self._capacity = capacity
        self._refill_per_s = refill_per_s
        self._clock = clock
        self._tokens = float(capacity)
        self._updated_at = clock()
        self._lock = threading.Lock()

    def send(self, message: OutboundMessage) -> None:
        with self._lock:
            now = max(self._clock(), self._updated_at)  # a clock step back must not take tokens
            self._tokens = min(self._capacity, self._tokens + (now - self._updated_at) * self._refill_per_s)
            self._updated_at = now
            if self._tokens < 1:
                raise RateLimitedError("provider quota used up")
            self._tokens -= 1
        self._inner.send(message)  # network call happens outside the lock


class TemplateStore:
    def __init__(self) -> None:
        self._templates: Dict[str, string.Template] = {}

    def register(self, name: str, text: str) -> None:
        self._templates[name] = string.Template(text)

    def render(self, name: str, variables: Mapping[str, object]) -> str:
        if name not in self._templates:
            raise TemplateError(f"unknown template '{name}'")
        try:
            return self._templates[name].substitute(variables)
        except (KeyError, ValueError) as error:
            raise TemplateError(f"cannot render '{name}': {error}") from error


class NotificationService:
    def __init__(self, providers: Mapping[Channel, Provider], templates: TemplateStore) -> None:
        self._providers = dict(providers)
        self._templates = templates
        self._users: Dict[str, User] = {}
        self._opt_outs: Set[Tuple[str, Channel]] = set()
        # (user, key, channel) -> (message body, what a repeated call is told)
        self._claims: Dict[Tuple[str, str, Channel], Tuple[str, DeliveryResult]] = {}
        self._lock = threading.Lock()

    def add_user(self, user: User) -> None:
        with self._lock:
            self._users[user.user_id] = user

    def set_opt_out(self, user_id: str, channel: Channel, opted_out: bool = True) -> None:
        with self._lock:
            (self._opt_outs.add if opted_out else self._opt_outs.discard)((user_id, channel))

    def notify(self, user_id: str, template: str, variables: Mapping[str, object],
               channels: Sequence[Channel], idempotency_key: Optional[str] = None) -> List[DeliveryResult]:
        body = self._templates.render(template, variables)  # fail before anything is sent
        with self._lock:
            user = self._users.get(user_id)
        if user is None:
            raise UnknownUserError(user_id)
        # One channel failing must not stop the others.
        return [self._deliver(user, channel, body, idempotency_key) for channel in channels]

    def _deliver(self, user: User, channel: Channel, body: str, key: Optional[str]) -> DeliveryResult:
        provider, address = self._providers.get(channel), user.addresses.get(channel)
        claim = (user.user_id, key, channel) if key is not None else None
        with self._lock:
            if (user.user_id, channel) in self._opt_outs:
                return DeliveryResult(channel, Status.OPTED_OUT)
            if address is None or provider is None:
                return DeliveryResult(channel, Status.NO_ADDRESS)
            if claim is not None:
                if claim in self._claims:
                    first_body, answer = self._claims[claim]
                    return answer if body == first_body else DeliveryResult(channel, Status.KEY_CONFLICT)
                # Claim before sending, so parallel calls cannot both send.
                self._claims[claim] = (body, DeliveryResult(channel, Status.IN_PROGRESS))
        repeat: Optional[DeliveryResult] = None  # None: drop the claim, so the caller can try again
        try:
            provider.send(OutboundMessage(address, body))
            result = DeliveryResult(channel, Status.SENT)
            repeat = DeliveryResult(channel, Status.DUPLICATE)
        except NotificationError as error:
            result = DeliveryResult(channel, Status.FAILED, str(error))
        except Exception as error:
            # Unexpected, so it may have been sent: never send again, and let other channels go on.
            result = repeat = DeliveryResult(channel, Status.FAILED, f"outcome unknown: {error!r}")
        if claim is not None:
            with self._lock:
                if repeat is None:
                    del self._claims[claim]
                else:
                    self._claims[claim] = (body, repeat)
        return result


class FakeProvider:
    def __init__(self, errors: Sequence[Exception] = ()) -> None:
        self.sent: List[OutboundMessage] = []
        self.attempts = 0
        self._errors = list(errors)

    def send(self, message: OutboundMessage) -> None:
        self.attempts += 1
        if self._errors:
            raise self._errors.pop(0)
        self.sent.append(message)


if __name__ == "__main__":
    templates = TemplateStore()
    templates.register("otp", "Hi $name, your code is $code")
    everyone = {Channel.SMS: "+100", Channel.EMAIL: "a@example.com", Channel.PUSH: "device-1"}
    values = {"name": "Asha", "code": 42}

    def build(**providers: Provider) -> NotificationService:
        s = NotificationService({Channel[k.upper()]: p for k, p in providers.items()}, templates)
        s.add_user(User("u1", everyone))
        return s

    print("=== Retry recovers; a permanent error is not retried and does not block others ===")
    sleeps: List[float] = []
    sms = FakeProvider([TransientSendError("timeout"), TransientSendError("timeout")])
    email = FakeProvider([PermanentSendError("bad address")])
    push = FakeProvider()
    service = build(sms=RetryingProvider(sms, sleep=sleeps.append),
                    email=RetryingProvider(email, sleep=sleeps.append), push=push)
    results = service.notify("u1", "otp", values, [Channel.SMS, Channel.EMAIL, Channel.PUSH])
    assert [r.status for r in results] == [Status.SENT, Status.FAILED, Status.SENT]
    assert sms.sent[0].body == "Hi Asha, your code is 42" and sleeps == [0.1, 0.2]
    assert email.attempts == 1

    print("=== Opt-out and missing template variable ===")
    service.set_opt_out("u1", Channel.PUSH)
    assert service.notify("u1", "otp", values, [Channel.PUSH])[0].status is Status.OPTED_OUT
    try:
        service.notify("u1", "otp", {"name": "Asha"}, [Channel.SMS])
        raise AssertionError("should have failed")
    except TemplateError:
        assert len(sms.sent) == 1

    print("=== Rate limit ===")
    now = [0.0]
    limited = build(sms=RateLimitedProvider(FakeProvider(), capacity=2, refill_per_s=1, clock=lambda: now[0]))
    send = lambda: limited.notify("u1", "otp", values, [Channel.SMS])[0].status
    assert [send() for _ in range(3)] == [Status.SENT, Status.SENT, Status.FAILED]
    now[0] = 1.0
    assert send() is Status.SENT

    print("=== 20 parallel calls with one idempotency key send once; a failure can be retried ===")
    once = FakeProvider()
    service = build(sms=once)
    threads = [threading.Thread(target=service.notify, args=("u1", "otp", values, [Channel.SMS], "k1"))
               for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(once.sent) == 1
    service = build(sms=FakeProvider([TransientSendError("down")]))
    statuses = [service.notify("u1", "otp", values, [Channel.SMS], "k2")[0].status for _ in range(3)]
    assert statuses == [Status.FAILED, Status.SENT, Status.DUPLICATE]

    print("=== A full quota is reported at once, without retries; bad settings are refused ===")
    waits: List[float] = []
    quota = RateLimitedProvider(FakeProvider(), capacity=1, refill_per_s=1, clock=lambda: 0.0)
    service = build(sms=RetryingProvider(quota, sleep=waits.append))
    statuses = [service.notify("u1", "otp", values, [Channel.SMS], key)[0].status for key in ("q1", "q2")]
    assert statuses == [Status.SENT, Status.FAILED] and waits == []
    for bad in (lambda: RetryingProvider(FakeProvider(), max_attempts=0),
                lambda: RateLimitedProvider(FakeProvider(), 1, float("nan"))):
        try:
            bad()
        except InvalidConfigError:
            continue
        raise AssertionError("expected InvalidConfigError")

    print("=== An unexpected provider error does not stop the other channels ===")
    push = FakeProvider()
    service = build(sms=FakeProvider([RuntimeError("bug in the client")]), push=push)
    results = service.notify("u1", "otp", values, [Channel.SMS, Channel.PUSH], "k3")
    assert [r.status for r in results] == [Status.FAILED, Status.SENT] and len(push.sent) == 1
    again = service.notify("u1", "otp", values, [Channel.SMS], "k3")[0]
    assert again.status is Status.FAILED and "unknown" in again.detail  # not sent a second time

    print("=== Same key: a different message is refused, and a running send is not called a duplicate ===")
    seen: List[Status] = []

    class SlowProvider:
        def send(self, message: OutboundMessage) -> None:
            if not seen:  # a second call arrives while the first one is still sending
                seen.append(service.notify("u1", "otp", values, [Channel.SMS], "k4")[0].status)
                raise TransientSendError("timeout")

    service = build(sms=SlowProvider())
    assert service.notify("u1", "otp", values, [Channel.SMS], "k4")[0].status is Status.FAILED
    assert seen == [Status.IN_PROGRESS]
    assert service.notify("u1", "otp", values, [Channel.SMS], "k4")[0].status is Status.SENT
    other = {"name": "Asha", "code": 99}
    assert service.notify("u1", "otp", other, [Channel.SMS], "k4")[0].status is Status.KEY_CONFLICT
    print("Notification service verified!")
