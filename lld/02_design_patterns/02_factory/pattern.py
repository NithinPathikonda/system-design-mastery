"""
Factory Registry & Abstract Factory Patterns (Creational) - SDE-III Implementation

Part 1: Thread-safe, self-registering Factory Registry for pluggable notification channels.
Part 2: Abstract Factory creating matched families of (Notifier, ReceiptVerifier) objects
        so production and sandbox components are never accidentally mixed.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class FactoryError(Exception):
    """Base error for factory creation and registration."""


class DuplicateRegistrationError(FactoryError):
    """Raised when registering a key that already exists."""


class UnknownProductError(FactoryError):
    """Raised when creating an unregistered product type."""


class InvalidRegistrationKeyError(FactoryError):
    """Raised when a registration or lookup key is empty or whitespace."""


# --- Part 1: Factory Registry -------------------------------------------------

@dataclass(frozen=True)
class DeliveryReceipt:
    channel: str
    recipient: str
    message: str
    provider_id: str


class Notifier(Protocol):
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        ...


class NotifierFactory:
    """
    Thread-safe factory registry mapping normalized channel names to builders.

    Prefer instantiating a registry per application container rather than relying
    solely on process-wide globals so tests stay isolated.
    """

    def __init__(self) -> None:
        self._registry: dict[str, Callable[[], Notifier]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _normalize_key(channel_type: str) -> str:
        key = channel_type.strip().lower()
        if not key:
            raise InvalidRegistrationKeyError("channel_type must be non-empty")
        return key

    def register(
        self, channel_type: str, *, allow_override: bool = False
    ) -> Callable[[Callable[[], Notifier]], Callable[[], Notifier]]:
        key = self._normalize_key(channel_type)

        def decorator(builder: Callable[[], Notifier]) -> Callable[[], Notifier]:
            with self._lock:
                if key in self._registry and not allow_override:
                    raise DuplicateRegistrationError(f"channel '{key}' is already registered")
                self._registry[key] = builder
            return builder

        return decorator

    def create(self, channel_type: str) -> Notifier:
        key = self._normalize_key(channel_type)
        with self._lock:
            builder = self._registry.get(key)
            supported = tuple(sorted(self._registry.keys()))
        if builder is None:
            raise UnknownProductError(f"unknown channel '{channel_type}'. Supported: {supported}")
        # Invoke builder outside the lock so slow or raising constructors cannot deadlock.
        return builder()

    def supported_channels(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._registry.keys()))


default_factory = NotifierFactory()


@default_factory.register("email")
class EmailNotifier:
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        return DeliveryReceipt("email", recipient, message, f"smtp-{recipient}")


@default_factory.register("sms")
class SMSNotifier:
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        return DeliveryReceipt("sms", recipient, message, f"twilio-{recipient}")


@default_factory.register("slack")
class SlackNotifier:
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        return DeliveryReceipt("slack", recipient, message, f"slack-{recipient}")


# --- Part 2: Abstract Factory (Matched Product Families) ----------------------

class ReceiptVerifier(Protocol):
    def verify(self, receipt: DeliveryReceipt) -> bool:
        ...


class NotificationToolkitFactory(Protocol):
    """Abstract Factory producing a compatible (Notifier, ReceiptVerifier) family."""

    def create_notifier(self) -> Notifier: ...
    def create_verifier(self) -> ReceiptVerifier: ...


class ProdNotifier:
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        return DeliveryReceipt("prod-email", recipient, message, "prod-sig-ok")


class ProdReceiptVerifier:
    def verify(self, receipt: DeliveryReceipt) -> bool:
        return receipt.provider_id.startswith("prod-sig-")


class SandboxNotifier:
    def send(self, recipient: str, message: str) -> DeliveryReceipt:
        return DeliveryReceipt("sandbox-email", recipient, message, "sandbox-mock-1")


class SandboxReceiptVerifier:
    def verify(self, receipt: DeliveryReceipt) -> bool:
        return receipt.provider_id.startswith("sandbox-mock-")


class ProdNotificationFactory:
    def create_notifier(self) -> Notifier:
        return ProdNotifier()

    def create_verifier(self) -> ReceiptVerifier:
        return ProdReceiptVerifier()


class SandboxNotificationFactory:
    def create_notifier(self) -> Notifier:
        return SandboxNotifier()

    def create_verifier(self) -> ReceiptVerifier:
        return SandboxReceiptVerifier()


def dispatch_and_verify(
    toolkit: NotificationToolkitFactory, recipient: str, message: str
) -> bool:
    notifier = toolkit.create_notifier()
    verifier = toolkit.create_verifier()
    receipt = notifier.send(recipient, message)
    return verifier.verify(receipt)


if __name__ == "__main__":
    # 1. Registry creates distinct instances and normalizes case/whitespace
    for ch in ("email", "SMS", " slack "):
        client_a = default_factory.create(ch)
        client_b = default_factory.create(ch)
        assert client_a is not client_b
        receipt = client_a.send("dev-team", "Alert: CPU > 90%")
        assert receipt.channel == ch.strip().lower()

    # 2. Edge case: duplicate registration (including case-insensitive collision) is rejected
    isolated = NotifierFactory()
    isolated.register("email")(EmailNotifier)
    try:
        isolated.register("EMAIL")(SMSNotifier)
        raise AssertionError("duplicate case-insensitive registration must fail")
    except DuplicateRegistrationError:
        pass

    # 3. Edge case: blank keys and unknown channels raise domain errors
    for bad_key in ("", "   "):
        try:
            isolated.create(bad_key)
            raise AssertionError("blank key must fail")
        except InvalidRegistrationKeyError:
            pass

    try:
        isolated.create("pagerduty")
        raise AssertionError("unknown channel must fail")
    except UnknownProductError:
        pass

    # 4. Edge case: raising builder does not corrupt registry or keep lock held
    def broken_builder() -> Notifier:
        raise RuntimeError("missing SMTP credentials")

    isolated.register("broken")(broken_builder)
    try:
        isolated.create("broken")
        raise AssertionError("builder error must propagate")
    except RuntimeError:
        pass
    assert isinstance(isolated.create("email"), EmailNotifier)

    # 5. Abstract Factory keeps product families consistent (Prod vs Sandbox)
    assert dispatch_and_verify(ProdNotificationFactory(), "ops@acme.io", "Up")
    assert dispatch_and_verify(SandboxNotificationFactory(), "test@acme.io", "Test")
    # Mixing a Sandbox receipt with a Prod verifier fails verification as expected
    sandbox_receipt = SandboxNotificationFactory().create_notifier().send("a", "b")
    assert not ProdNotificationFactory().create_verifier().verify(sandbox_receipt)

    print("Factory & Abstract Factory patterns verified!")
