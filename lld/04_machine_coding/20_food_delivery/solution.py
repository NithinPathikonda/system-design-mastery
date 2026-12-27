"""
Food Delivery Platform (Swiggy / DoorDash) - SDE-III Machine Coding Solution

Highlights:
- Integer minor-unit pricing (no floats for money) and atomic restaurant inventory reservation.
- Idempotent place_order with payload fingerprint checks (never double-charges).
- Payment gateway runs strictly outside the service lock; payment timeout transitions to
  PAYMENT_UNKNOWN (keeping stock held and idempotency locked) until reconcile_payment().
- Lock-free CourierSelectionStrategy with atomic re-verification under lock (no double-assigned
  couriers even under heavy concurrency).
- Cancellation handles refund timeouts cleanly (REFUND_PENDING instead of silent success).
- Order lifecycle observers execute outside the lock with full exception isolation.
"""

from __future__ import annotations

import itertools
import math
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class DeliveryError(Exception):
    """Base error for food delivery platform."""


class InvalidInputError(DeliveryError):
    """Raised on invalid IDs, quantities, or prices."""


class NotFoundError(DeliveryError):
    """Raised when a restaurant, menu item, courier, or order is missing."""


class OutOfStockError(DeliveryError):
    """Raised when a restaurant lacks sufficient quantity for an order."""


class PaymentDeclinedError(DeliveryError):
    """Raised when the payment gateway definitively declines the charge."""


class PaymentOutcomeUnknownError(DeliveryError):
    """Raised when payment timed out or errored ambiguously; requires reconciliation."""


class RefundPendingError(DeliveryError):
    """Raised when cancellation succeeded locally but the refund call timed out/failed."""


class NoCourierAvailableError(DeliveryError):
    """Raised when no courier is currently available for assignment."""


class InvalidStateError(DeliveryError):
    """Raised on an illegal order state transition."""


class IdempotencyConflictError(DeliveryError):
    """Raised when an idempotency_key is reused with different order details."""


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class OrderState(Enum):
    PAYMENT_PENDING = auto()
    PAYMENT_UNKNOWN = auto()
    CONFIRMED = auto()
    PREPARING = auto()
    READY_FOR_PICKUP = auto()
    PICKED_UP = auto()
    DELIVERED = auto()
    CANCELLING = auto()
    CANCELLED = auto()
    REFUND_PENDING = auto()
    FAILED = auto()


class CourierStatus(Enum):
    AVAILABLE = auto()
    ASSIGNED = auto()
    OFFLINE = auto()


@dataclass(frozen=True)
class Location:
    x: float
    y: float

    def distance_to(self, other: Location) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass(frozen=True)
class MenuItemSpec:
    item_id: str
    name: str
    price_minor: int
    initial_stock: int

    def __post_init__(self) -> None:
        if not self.item_id or not self.name:
            raise InvalidInputError("item_id and name must be non-empty")
        if isinstance(self.price_minor, bool) or self.price_minor <= 0:
            raise InvalidInputError("price_minor must be a positive integer")
        if isinstance(self.initial_stock, bool) or self.initial_stock < 0:
            raise InvalidInputError("initial_stock must be >= 0")


@dataclass(frozen=True)
class OrderItem:
    item_id: str
    name: str
    unit_price_minor: int
    quantity: int


@dataclass(frozen=True)
class Order:
    order_id: str
    customer_id: str
    restaurant_id: str
    items: tuple[OrderItem, ...]
    total_minor: int
    delivery_location: Location
    state: OrderState
    courier_id: str | None = None
    payment_tx_id: str | None = None


@dataclass(frozen=True)
class CourierSnapshot:
    courier_id: str
    name: str
    location: Location
    status: CourierStatus
    current_order_id: str | None


@dataclass(frozen=True)
class PaymentResult:
    ok: bool
    tx_id: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Protocols & Strategies
# ---------------------------------------------------------------------------


class PaymentGateway(Protocol):
    def charge(self, order_id: str, customer_id: str, amount_minor: int) -> PaymentResult: ...
    def refund(self, tx_id: str, amount_minor: int) -> bool: ...


class CourierSelectionStrategy(Protocol):
    def select(
        self,
        restaurant_location: Location,
        candidates: Sequence[CourierSnapshot],
    ) -> CourierSnapshot: ...


class NearestCourierStrategy:
    def select(
        self,
        restaurant_location: Location,
        candidates: Sequence[CourierSnapshot],
    ) -> CourierSnapshot:
        if not candidates:
            raise NoCourierAvailableError("no couriers available")
        return min(
            candidates,
            key=lambda c: (restaurant_location.distance_to(c.location), c.courier_id),
        )


OrderListener = Callable[[Order], None]
ListenerErrorHook = Callable[[OrderListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State
# ---------------------------------------------------------------------------


@dataclass
class _MenuItemState:
    item_id: str
    name: str
    price_minor: int
    stock: int


@dataclass
class _RestaurantState:
    restaurant_id: str
    name: str
    location: Location
    menu: dict[str, _MenuItemState] = field(default_factory=dict)


@dataclass
class _CourierState:
    courier_id: str
    name: str
    location: Location
    status: CourierStatus = CourierStatus.AVAILABLE
    current_order_id: str | None = None

    def snapshot(self) -> CourierSnapshot:
        return CourierSnapshot(
            courier_id=self.courier_id,
            name=self.name,
            location=self.location,
            status=self.status,
            current_order_id=self.current_order_id,
        )


@dataclass
class _OrderState:
    order_id: str
    customer_id: str
    restaurant_id: str
    items: tuple[OrderItem, ...]
    total_minor: int
    delivery_location: Location
    state: OrderState = OrderState.PAYMENT_PENDING
    courier_id: str | None = None
    payment_tx_id: str | None = None
    idempotency_key: str | None = None

    def snapshot(self) -> Order:
        return Order(
            order_id=self.order_id,
            customer_id=self.customer_id,
            restaurant_id=self.restaurant_id,
            items=self.items,
            total_minor=self.total_minor,
            delivery_location=self.delivery_location,
            state=self.state,
            courier_id=self.courier_id,
            payment_tx_id=self.payment_tx_id,
        )


# ---------------------------------------------------------------------------
# Food Delivery Service
# ---------------------------------------------------------------------------


class FoodDeliveryService:
    def __init__(
        self,
        payment_gateway: PaymentGateway,
        courier_strategy: CourierSelectionStrategy | None = None,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._payment = payment_gateway
        self._courier_strategy: CourierSelectionStrategy = courier_strategy or NearestCourierStrategy()
        self._on_listener_error = on_listener_error
        self._restaurants: dict[str, _RestaurantState] = {}
        self._couriers: dict[str, _CourierState] = {}
        self._orders: dict[str, _OrderState] = {}
        # idempotency_key -> (fingerprint, order_id)
        self._idempotency: dict[str, tuple[tuple[object, ...], str]] = {}
        self._listeners: list[OrderListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_restaurant(
        self,
        restaurant_id: str,
        name: str,
        location: Location,
        menu: Sequence[MenuItemSpec],
    ) -> None:
        if not restaurant_id or not name:
            raise InvalidInputError("restaurant_id and name must be non-empty")
        with self._lock:
            if restaurant_id in self._restaurants:
                raise InvalidInputError(f"restaurant '{restaurant_id}' already exists")
            items = {
                spec.item_id: _MenuItemState(spec.item_id, spec.name, spec.price_minor, spec.initial_stock)
                for spec in menu
            }
            self._restaurants[restaurant_id] = _RestaurantState(restaurant_id, name, location, items)

    def register_courier(self, courier_id: str, name: str, location: Location) -> None:
        if not courier_id or not name:
            raise InvalidInputError("courier_id and name must be non-empty")
        with self._lock:
            if courier_id in self._couriers:
                raise InvalidInputError(f"courier '{courier_id}' already exists")
            self._couriers[courier_id] = _CourierState(courier_id, name, location)

    def add_listener(self, listener: OrderListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def get_order(self, order_id: str) -> Order:
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            return rec.snapshot()

    def item_stock(self, restaurant_id: str, item_id: str) -> int:
        with self._lock:
            rest = self._restaurants.get(restaurant_id)
            if rest is None or item_id not in rest.menu:
                raise NotFoundError(f"item '{item_id}' at '{restaurant_id}' not found")
            return rest.menu[item_id].stock

    def _notify(self, order: Order, listeners: list[OrderListener]) -> None:
        for listener in listeners:
            try:
                listener(order)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def _restock_locked(self, rec: _OrderState) -> None:
        rest = self._restaurants[rec.restaurant_id]
        for item in rec.items:
            rest.menu[item.item_id].stock += item.quantity

    def place_order(
        self,
        customer_id: str,
        restaurant_id: str,
        item_quantities: Mapping[str, int],
        delivery_location: Location,
        idempotency_key: str | None = None,
    ) -> Order:
        if not customer_id or not restaurant_id or not item_quantities:
            raise InvalidInputError("customer_id, restaurant_id, and item_quantities are required")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")
        for iid, qty in item_quantities.items():
            if not iid or isinstance(qty, bool) or qty <= 0:
                raise InvalidInputError(f"invalid item/quantity: {iid!r}={qty!r}")

        sorted_req = tuple(sorted(item_quantities.items()))
        fingerprint: tuple[object, ...] = (customer_id, restaurant_id, sorted_req, delivery_location)

        # Phase 1 (under lock): check idempotency, validate & reserve stock atomically.
        with self._lock:
            if idempotency_key is not None:
                seen = self._idempotency.get(idempotency_key)
                if seen is not None:
                    prev_fp, prev_oid = seen
                    if prev_fp != fingerprint:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different order details"
                        )
                    prev_order = self._orders[prev_oid]
                    if prev_order.state in (OrderState.PAYMENT_PENDING, OrderState.PAYMENT_UNKNOWN):
                        raise PaymentOutcomeUnknownError(
                            f"order '{prev_oid}' is {prev_order.state.name}; reconcile before retrying"
                        )
                    return prev_order.snapshot()

            rest = self._restaurants.get(restaurant_id)
            if rest is None:
                raise NotFoundError(f"restaurant '{restaurant_id}' not found")

            order_items: list[OrderItem] = []
            total_minor = 0
            # Validate all items first (all-or-nothing)
            for iid, qty in sorted_req:
                m = rest.menu.get(iid)
                if m is None:
                    raise NotFoundError(f"item '{iid}' not found at '{restaurant_id}'")
                if m.stock < qty:
                    raise OutOfStockError(f"item '{iid}' has stock {m.stock}, requested {qty}")
                order_items.append(OrderItem(m.item_id, m.name, m.price_minor, qty))
                total_minor += m.price_minor * qty

            # Deduct stock atomically inside the same lock
            for item in order_items:
                rest.menu[item.item_id].stock -= item.quantity

            oid = f"ord-{next(self._seq)}"
            rec = _OrderState(
                order_id=oid,
                customer_id=customer_id,
                restaurant_id=restaurant_id,
                items=tuple(order_items),
                total_minor=total_minor,
                delivery_location=delivery_location,
                state=OrderState.PAYMENT_PENDING,
                idempotency_key=idempotency_key,
            )
            self._orders[oid] = rec
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = (fingerprint, oid)

        # Phase 2 (strictly outside lock): charge payment gateway.
        try:
            payment_res = self._payment.charge(oid, customer_id, total_minor)
        except Exception as exc:
            # Ambiguous failure/timeout: do NOT restock or clear idempotency key!
            with self._lock:
                rec.state = OrderState.PAYMENT_UNKNOWN
                snap = rec.snapshot()
                listeners = list(self._listeners)
            self._notify(snap, listeners)
            raise PaymentOutcomeUnknownError(
                f"payment outcome unknown for order '{oid}'; stock held pending reconciliation"
            ) from exc

        # Phase 3 (under lock): finalize order based on definitive payment response.
        with self._lock:
            if payment_res.ok and payment_res.tx_id:
                rec.state = OrderState.CONFIRMED
                rec.payment_tx_id = payment_res.tx_id
                snap = rec.snapshot()
                listeners = list(self._listeners)
            elif not payment_res.ok:
                # Definitive decline: release stock and allow fresh retry with same key
                self._restock_locked(rec)
                rec.state = OrderState.FAILED
                if idempotency_key is not None and self._idempotency.get(idempotency_key) == (fingerprint, oid):
                    del self._idempotency[idempotency_key]
                snap = rec.snapshot()
                listeners = list(self._listeners)
                declined_reason = payment_res.reason or "payment declined"
                failed_definitively = True
                malformed = False
            else:
                # Malformed response (ok=True without tx_id): treat as unknown, do NOT restock
                rec.state = OrderState.PAYMENT_UNKNOWN
                snap = rec.snapshot()
                listeners = list(self._listeners)
                failed_definitively = False
                malformed = True

            if payment_res.ok and payment_res.tx_id:
                failed_definitively = False
                malformed = False

        self._notify(snap, listeners)
        if failed_definitively:
            raise PaymentDeclinedError(declined_reason)
        if malformed:
            raise PaymentOutcomeUnknownError(
                f"malformed payment response (missing tx_id) for order '{oid}'"
            )
        return snap

    def reconcile_payment(
        self,
        order_id: str,
        actually_paid: bool,
        tx_id: str | None = None,
    ) -> Order:
        """Settle a PAYMENT_UNKNOWN order once gateway status is verified."""
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state is not OrderState.PAYMENT_UNKNOWN:
                raise InvalidStateError(f"order '{order_id}' is {rec.state.name}, not PAYMENT_UNKNOWN")
            if actually_paid:
                if not tx_id:
                    raise InvalidInputError("tx_id is required when actually_paid=True")
                rec.state = OrderState.CONFIRMED
                rec.payment_tx_id = tx_id
            else:
                self._restock_locked(rec)
                rec.state = OrderState.FAILED
                if rec.idempotency_key is not None:
                    seen = self._idempotency.get(rec.idempotency_key)
                    if seen is not None and seen[1] == order_id:
                        del self._idempotency[rec.idempotency_key]
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        return snap

    def assign_courier(self, order_id: str) -> Order:
        """Select a courier outside the lock, then atomically validate and claim under lock."""
        while True:
            with self._lock:
                rec = self._orders.get(order_id)
                if rec is None:
                    raise NotFoundError(f"order '{order_id}' not found")
                if rec.state not in (
                    OrderState.CONFIRMED,
                    OrderState.PREPARING,
                    OrderState.READY_FOR_PICKUP,
                ):
                    raise InvalidStateError(f"cannot assign courier in state {rec.state.name}")
                if rec.courier_id is not None:
                    return rec.snapshot()  # idempotent if already assigned
                rest_loc = self._restaurants[rec.restaurant_id].location
                candidates = [
                    c.snapshot()
                    for c in self._couriers.values()
                    if c.status is CourierStatus.AVAILABLE and c.current_order_id is None
                ]
                if not candidates:
                    raise NoCourierAvailableError("no couriers currently available")

            # Run user-supplied selection strategy strictly outside self._lock
            chosen = self._courier_strategy.select(rest_loc, tuple(candidates))
            if chosen.courier_id not in {c.courier_id for c in candidates}:
                raise NoCourierAvailableError(f"strategy chose non-candidate courier '{chosen.courier_id}'")

            # Re-verify both order and courier atomically under lock
            with self._lock:
                rec = self._orders[order_id]
                if rec.state not in (
                    OrderState.CONFIRMED,
                    OrderState.PREPARING,
                    OrderState.READY_FOR_PICKUP,
                ):
                    raise InvalidStateError(f"order '{order_id}' moved to {rec.state.name}")
                if rec.courier_id is not None:
                    return rec.snapshot()
                courier = self._couriers[chosen.courier_id]
                if courier.status is CourierStatus.AVAILABLE and courier.current_order_id is None:
                    courier.status = CourierStatus.ASSIGNED
                    courier.current_order_id = order_id
                    rec.courier_id = courier.courier_id
                    snap = rec.snapshot()
                    listeners = list(self._listeners)
                    break
                # Courier was taken concurrently; loop and re-snapshot

        self._notify(snap, listeners)
        return snap

    def mark_preparing(self, order_id: str) -> Order:
        return self._transition(order_id, {OrderState.CONFIRMED}, OrderState.PREPARING)

    def mark_ready(self, order_id: str) -> Order:
        return self._transition(order_id, {OrderState.PREPARING}, OrderState.READY_FOR_PICKUP)

    def mark_picked_up(self, order_id: str, courier_id: str) -> Order:
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state is not OrderState.READY_FOR_PICKUP:
                raise InvalidStateError(f"order '{order_id}' is {rec.state.name}, expected READY_FOR_PICKUP")
            if rec.courier_id != courier_id:
                raise InvalidStateError(f"courier '{courier_id}' is not assigned to order '{order_id}'")
            rec.state = OrderState.PICKED_UP
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def mark_delivered(self, order_id: str, courier_id: str) -> Order:
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state is not OrderState.PICKED_UP:
                raise InvalidStateError(f"order '{order_id}' is {rec.state.name}, expected PICKED_UP")
            if rec.courier_id != courier_id:
                raise InvalidStateError(f"courier '{courier_id}' is not assigned to order '{order_id}'")
            rec.state = OrderState.DELIVERED
            courier = self._couriers[courier_id]
            if courier.current_order_id == order_id:
                courier.status = CourierStatus.AVAILABLE
                courier.current_order_id = None
                courier.location = rec.delivery_location
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def cancel_order(self, order_id: str) -> Order:
        """Cancel before pickup; release courier, restock if not yet cooking, refund outside lock."""
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state is OrderState.CANCELLED:
                return rec.snapshot()
            if rec.state not in (OrderState.CONFIRMED, OrderState.PREPARING, OrderState.READY_FOR_PICKUP):
                raise InvalidStateError(f"cannot cancel order in state {rec.state.name}")
            was_unstarted = rec.state is OrderState.CONFIRMED
            tx_id = rec.payment_tx_id
            amount = rec.total_minor
            rec.state = OrderState.CANCELLING
            if was_unstarted:
                self._restock_locked(rec)
            if rec.courier_id is not None:
                courier = self._couriers[rec.courier_id]
                if courier.current_order_id == order_id:
                    courier.status = CourierStatus.AVAILABLE
                    courier.current_order_id = None
                rec.courier_id = None

        # Refund outside self._lock
        refunded = False
        try:
            if tx_id is not None:
                refunded = bool(self._payment.refund(tx_id, amount))
        except Exception:
            refunded = False

        with self._lock:
            rec.state = OrderState.CANCELLED if refunded else OrderState.REFUND_PENDING
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        if not refunded:
            raise RefundPendingError(f"order '{order_id}' cancelled locally; refund is pending")
        return snap


    def retry_refund(self, order_id: str) -> Order:
        """Retry a refund that failed. The gateway must treat tx_id as idempotent."""
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state is not OrderState.REFUND_PENDING or rec.payment_tx_id is None:
                raise InvalidStateError(f"order '{order_id}' has no refund pending")
            rec.state = OrderState.CANCELLING
            tx_id, amount = rec.payment_tx_id, rec.total_minor
        try:
            refunded = bool(self._payment.refund(tx_id, amount))
        except Exception:
            refunded = False
        with self._lock:
            rec.state = OrderState.CANCELLED if refunded else OrderState.REFUND_PENDING
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        if not refunded:
            raise RefundPendingError(f"order '{order_id}' refund is still pending")
        return snap

    def _transition(
        self,
        order_id: str,
        allowed_from: set[OrderState],
        target: OrderState,
    ) -> Order:
        with self._lock:
            rec = self._orders.get(order_id)
            if rec is None:
                raise NotFoundError(f"order '{order_id}' not found")
            if rec.state not in allowed_from:
                raise InvalidStateError(f"cannot move order '{order_id}' from {rec.state.name} to {target.name}")
            rec.state = target
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Gateway:
        up = False

        def charge(self, order_id: str, customer_id: str, amount_minor: int) -> PaymentResult:
            return PaymentResult(ok=True, tx_id="t1")

        def refund(self, tx_id: str, amount_minor: int) -> bool:
            if not self.up:
                raise TimeoutError("refund down")
            return True

    gateway = Gateway()
    service = FoodDeliveryService(gateway)
    service.add_restaurant("r", "R", Location(0, 0), [MenuItemSpec("i", "I", 100, 5)])
    order = service.place_order("u", "r", {"i": 1}, Location(1, 1))
    try:
        service.cancel_order(order.order_id)
    except RefundPendingError:
        pass
    gateway.up = True
    assert service.retry_refund(order.order_id).state is OrderState.CANCELLED


def _is_held_here(lock: threading.Lock) -> bool:
    """For the checks: does this thread hold `lock`? `lock.locked()` is also true for other threads."""
    if lock.acquire(timeout=1.0):
        lock.release()
        return False
    return True


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    class FakePaymentGateway:
        def __init__(self, service_ref: list[FoodDeliveryService]) -> None:
            self.mode = "ok"  # "ok" | "decline" | "timeout"
            self.refund_ok = True
            self.charges: list[tuple[str, int]] = []
            self.refunds: list[tuple[str, int]] = []
            self._service_ref = service_ref
            self._tx_seq = itertools.count(1)

        def charge(self, order_id: str, customer_id: str, amount_minor: int) -> PaymentResult:
            del customer_id
            if self._service_ref:
                assert not _is_held_here(self._service_ref[0]._lock), "payment gateway must run outside lock"
            if self.mode == "timeout":
                raise TimeoutError("bank gateway timed out")
            if self.mode == "decline":
                return PaymentResult(ok=False, reason="insufficient funds")
            self.charges.append((order_id, amount_minor))
            return PaymentResult(ok=True, tx_id=f"tx-{next(self._tx_seq)}")

        def refund(self, tx_id: str, amount_minor: int) -> bool:
            if self._service_ref:
                assert not _is_held_here(self._service_ref[0]._lock), "refund must run outside lock"
            if not self.refund_ok:
                raise TimeoutError("refund endpoint down")
            self.refunds.append((tx_id, amount_minor))
            return True

    svc_ref: list[FoodDeliveryService] = []
    gw = FakePaymentGateway(svc_ref)
    listener_errors: list[Exception] = []
    events: list[Order] = []
    svc = FoodDeliveryService(gw, on_listener_error=lambda _l, e: listener_errors.append(e))
    svc_ref.append(svc)

    def flaky_metrics(_o: Order) -> None:
        assert not _is_held_here(svc._lock), "listener must run outside lock"
        raise RuntimeError("metrics collector down")

    def audit_log(o: Order) -> None:
        assert not _is_held_here(svc._lock), "listener must run outside lock"
        events.append(o)

    svc.add_listener(flaky_metrics)
    svc.add_listener(audit_log)
    svc.add_restaurant(
        "r1", "Spice Route", Location(0.0, 0.0),
        [MenuItemSpec("biryani", "Biryani", 25000, initial_stock=5)],
    )
    svc.register_courier("c-far", "Far", Location(10.0, 10.0))
    svc.register_courier("c-near", "Near", Location(1.0, 1.0))

    print("=== 1. Happy path, idempotent order retry, nearest courier, and isolated listeners ===")
    o1 = svc.place_order("u1", "r1", {"biryani": 2}, Location(3.0, 4.0), idempotency_key="req-1")
    assert o1.state is OrderState.CONFIRMED and o1.total_minor == 50000
    assert svc.item_stock("r1", "biryani") == 3
    # Retrying same idempotency_key returns same order without double-charging or double-deducting
    o1_retry = svc.place_order("u1", "r1", {"biryani": 2}, Location(3.0, 4.0), idempotency_key="req-1")
    assert o1_retry == o1 and len(gw.charges) == 1 and svc.item_stock("r1", "biryani") == 3
    rejects(
        IdempotencyConflictError,
        lambda: svc.place_order("u1", "r1", {"biryani": 1}, Location(3.0, 4.0), idempotency_key="req-1"),
    )
    assigned = svc.assign_courier(o1.order_id)
    assert assigned.courier_id == "c-near"
    svc.mark_preparing(o1.order_id)
    svc.mark_ready(o1.order_id)
    svc.mark_picked_up(o1.order_id, "c-near")
    rejects(InvalidStateError, lambda: svc.cancel_order(o1.order_id))  # cannot cancel after pickup
    delivered = svc.mark_delivered(o1.order_id, "c-near")
    assert delivered.state is OrderState.DELIVERED
    assert len(listener_errors) > 0 and len(events) == len(listener_errors)

    print("=== 2. Payment timeout holds stock in PAYMENT_UNKNOWN (no double charge) & reconciles ===")
    gw.mode = "timeout"
    rejects(
        PaymentOutcomeUnknownError,
        lambda: svc.place_order("u2", "r1", {"biryani": 2}, Location(2.0, 2.0), idempotency_key="req-2"),
    )
    # Stock MUST remain reserved (3 -> 1) until reconciled; retry must NOT charge again
    assert svc.item_stock("r1", "biryani") == 1
    rejects(
        PaymentOutcomeUnknownError,
        lambda: svc.place_order("u2", "r1", {"biryani": 2}, Location(2.0, 2.0), idempotency_key="req-2"),
    )
    # Other orders continue working cleanly despite one order timing out
    gw.mode = "ok"
    o_other = svc.place_order("u3", "r1", {"biryani": 1}, Location(1.0, 0.0), idempotency_key="req-3")
    assert o_other.state is OrderState.CONFIRMED and svc.item_stock("r1", "biryani") == 0
    # Reconcile timed-out order as NOT paid -> releases the 2 reserved units
    unknown_oid = [o.order_id for o in events if o.state is OrderState.PAYMENT_UNKNOWN][0]
    settled = svc.reconcile_payment(unknown_oid, actually_paid=False)
    assert settled.state is OrderState.FAILED and svc.item_stock("r1", "biryani") == 2

    print("=== 3. Definitive decline releases stock; refund timeout marks REFUND_PENDING ===")
    gw.mode = "decline"
    rejects(
        PaymentDeclinedError,
        lambda: svc.place_order("u4", "r1", {"biryani": 2}, Location(0.0, 1.0), idempotency_key="req-4"),
    )
    assert svc.item_stock("r1", "biryani") == 2  # immediately released on definitive decline
    gw.mode = "ok"
    o_cancel = svc.place_order("u4", "r1", {"biryani": 1}, Location(0.0, 1.0), idempotency_key="req-4")
    gw.refund_ok = False
    rejects(RefundPendingError, lambda: svc.cancel_order(o_cancel.order_id))
    assert svc.get_order(o_cancel.order_id).state is OrderState.REFUND_PENDING
    assert svc.item_stock("r1", "biryani") == 2  # unstarted order still restocked

    # Also verify reconcile_payment(actually_paid=True) settles PAYMENT_UNKNOWN -> CONFIRMED
    gw.mode = "timeout"
    rejects(
        PaymentOutcomeUnknownError,
        lambda: svc.place_order("u5", "r1", {"biryani": 1}, Location(1.0, 2.0), idempotency_key="req-5"),
    )
    unknown_oid2 = [o.order_id for o in events if o.state is OrderState.PAYMENT_UNKNOWN][-1]
    settled_paid = svc.reconcile_payment(unknown_oid2, actually_paid=True, tx_id="tx-reconciled")
    assert settled_paid.state is OrderState.CONFIRMED and settled_paid.payment_tx_id == "tx-reconciled"
    gw.mode = "ok"

    print("=== 4. Concurrency: 25 orders race for 10 units & 10 orders race for 1 courier ===")
    gw2 = FakePaymentGateway([])
    svc2 = FoodDeliveryService(gw2)
    svc2.add_restaurant("r", "Taco", Location(0.0, 0.0), [MenuItemSpec("taco", "Taco", 500, 10)])
    svc2.register_courier("solo", "Solo", Location(0.0, 0.0))

    b1 = threading.Barrier(25)
    confirmed_orders: list[Order] = []
    c_lock = threading.Lock()

    def buy(i: int) -> None:
        b1.wait()
        try:
            o = svc2.place_order(f"u{i}", "r", {"taco": 1}, Location(1.0, 1.0), idempotency_key=f"k-{i}")
            with c_lock:
                confirmed_orders.append(o)
        except OutOfStockError:
            pass

    t1 = [threading.Thread(target=buy, args=(i,)) for i in range(25)]
    for t in t1:
        t.start()
    for t in t1:
        t.join()
    assert len(confirmed_orders) == 10 and svc2.item_stock("r", "taco") == 0

    b2 = threading.Barrier(10)
    assigned_winners: list[Order] = []

    def claim(oid: str) -> None:
        b2.wait()
        try:
            o = svc2.assign_courier(oid)
            with c_lock:
                assigned_winners.append(o)
        except NoCourierAvailableError:
            pass

    t2 = [threading.Thread(target=claim, args=(o.order_id,)) for o in confirmed_orders]
    for t in t2:
        t.start()
    for t in t2:
        t.join()
    assert len(assigned_winners) == 1 and assigned_winners[0].courier_id == "solo"

    print("Food Delivery Platform verified!")
    _check_review_fixes()
