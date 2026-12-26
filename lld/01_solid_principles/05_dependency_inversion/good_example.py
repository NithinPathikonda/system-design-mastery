"""
Dependency Inversion Principle (DIP) - SDE-III Refactored

1. High-level policy (OrderProcessor) does not depend on low-level details
   (Postgres/in-memory stores, SMS/email gateways, system clock). Both depend
   on high-level abstractions (Protocols) owned by the domain.
2. Abstractions do not depend on details; details implement the abstractions.
"""

from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import threading
import time
from typing import Callable, Dict, List, Optional, Protocol, Tuple

Clock = Callable[[], float]


class OrderError(Exception):
    """Base domain error for order processing."""


class InvalidOrderError(OrderError):
    """Raised when order inputs are invalid."""


class DuplicateOrderError(OrderError):
    """Raised when saving an order_id that already exists."""


class PersistenceError(OrderError):
    """Domain-level persistence error hiding concrete DB driver exceptions."""


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    customer_contact: str
    amount_cents: int
    created_at: float


# --- 1. High-level abstractions owned by the domain ---------------------------

class OrderRepository(Protocol):
    def save(self, order: OrderRecord) -> None: ...
    def get(self, order_id: str) -> Optional[OrderRecord]: ...


class NotificationService(Protocol):
    def notify(self, recipient: str, message: str) -> None: ...


# --- 2. Low-level details depending on the abstractions -----------------------

class InMemoryOrderRepository:
    """Fast, deterministic repository for tests and local runs."""

    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self._orders: Dict[str, OrderRecord] = {}
        self._lock = threading.Lock()

    def save(self, order: OrderRecord) -> None:
        if self.should_fail:
            raise PersistenceError("database connection lost")
        with self._lock:
            if order.order_id in self._orders:
                raise DuplicateOrderError(f"order '{order.order_id}' already exists")
            self._orders[order.order_id] = order

    def get(self, order_id: str) -> Optional[OrderRecord]:
        with self._lock:
            return self._orders.get(order_id)


class SimulatedPostgresOrderRepository:
    """Simulated production adapter implementing the same OrderRepository Protocol."""

    def __init__(self) -> None:
        self._rows: Dict[str, OrderRecord] = {}
        self._lock = threading.Lock()

    def save(self, order: OrderRecord) -> None:
        with self._lock:
            if order.order_id in self._rows:
                raise DuplicateOrderError(f"unique_violation on orders.id={order.order_id}")
            self._rows[order.order_id] = order

    def get(self, order_id: str) -> Optional[OrderRecord]:
        with self._lock:
            return self._rows.get(order_id)


class RecordingNotificationService:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent_messages: List[Tuple[str, str]] = []
        self._lock = threading.Lock()

    def notify(self, recipient: str, message: str) -> None:
        if self.should_fail:
            raise ConnectionError("notification gateway timeout")
        with self._lock:
            self.sent_messages.append((recipient, message))


# --- 3. High-level policy module depending only on Protocols ------------------

class OrderProcessor:
    def __init__(
        self,
        repo: OrderRepository,
        notifier: NotificationService,
        clock: Clock = time.time,
    ) -> None:
        self._repo = repo
        self._notifier = notifier
        self.notification_failures: List[str] = []
        self._clock = clock

    def checkout(self, order_id: str, customer_contact: str, amount_cents: int) -> OrderRecord:
        if not order_id.strip() or not customer_contact.strip():
            raise InvalidOrderError("order_id and customer_contact must be non-empty")
        if isinstance(amount_cents, bool) or amount_cents <= 0:
            raise InvalidOrderError(f"amount_cents must be > 0, got {amount_cents!r}")

        order = OrderRecord(
            order_id=order_id.strip(),
            customer_contact=customer_contact.strip(),
            amount_cents=amount_cents,
            created_at=self._clock(),
        )
        self._repo.save(order)
        formatted = f"{(Decimal(amount_cents) / Decimal(100)):.2f}"
        try:
            self._notifier.notify(order.customer_contact, f"Order {order.order_id} confirmed for ${formatted}")
        except Exception:
            # The order is already saved: report success and resend later.
            self.notification_failures.append(order.order_id)
        return order


# --- 4. Composition Root (wires concrete details once at the app boundary) ----

def build_processor(env: str) -> OrderProcessor:
    if env == "prod":
        return OrderProcessor(
            repo=SimulatedPostgresOrderRepository(),
            notifier=RecordingNotificationService(),
        )
    return OrderProcessor(
        repo=InMemoryOrderRepository(),
        notifier=RecordingNotificationService(),
    )


if __name__ == "__main__":
    # 1. Deterministic unit test with injected fakes and fake clock
    fake_now = [1_700_000_000.0]
    repo = InMemoryOrderRepository()
    notifier = RecordingNotificationService()
    processor = OrderProcessor(repo=repo, notifier=notifier, clock=lambda: fake_now[0])

    rec = processor.checkout("ORD-999", "alice@example.com", 14950)
    assert rec == OrderRecord("ORD-999", "alice@example.com", 14950, 1_700_000_000.0)
    assert repo.get("ORD-999") == rec
    assert notifier.sent_messages == [("alice@example.com", "Order ORD-999 confirmed for $149.50")]

    # 2. Edge case: if persistence fails, notification is NEVER sent
    repo.should_fail = True
    try:
        processor.checkout("ORD-1000", "bob@example.com", 500)
        raise AssertionError("DB failure must propagate")
    except PersistenceError:
        pass
    assert len(notifier.sent_messages) == 1
    repo.should_fail = False

    # 3. Edge case: duplicate order_id is rejected and sends no duplicate notification
    try:
        processor.checkout("ORD-999", "alice@example.com", 14950)
        raise AssertionError("duplicate order must fail")
    except DuplicateOrderError:
        pass
    assert len(notifier.sent_messages) == 1

    # 4. Edge case: the saved order succeeds even if the notification fails; it is recorded
    notifier.should_fail = True
    processor.checkout("ORD-1001", "carol@example.com", 999)
    assert repo.get("ORD-1001") is not None
    assert processor.notification_failures == ["ORD-1001"]

    # 5. Edge case: invalid inputs rejected before touching repo or notifier
    for bad in (
        lambda: processor.checkout("", "a@b.com", 100),
        lambda: processor.checkout("ORD-1", "   ", 100),
        lambda: processor.checkout("ORD-1", "a@b.com", 0),
        lambda: processor.checkout("ORD-1", "a@b.com", True),
    ):
        try:
            bad()
            raise AssertionError("invalid checkout input must fail")
        except InvalidOrderError:
            pass

    # 6. Composition root swaps prod vs test wiring without touching OrderProcessor
    prod_proc = build_processor("prod")
    prod_order = prod_proc.checkout("ORD-PROD-1", "ops@acme.io", 2500)
    assert prod_order.amount_cents == 2500

    print("Dependency Inversion Principle verified!")
