"""
State Pattern (Behavioral) - SDE-III Implementation
Scenario: Finite State Machine (FSM) for E-Commerce Order Lifecycle.

Lifecycle: Created -> Paid -> Shipped -> Delivered (or Cancelled from Created/Paid).
Each state encapsulates its legal actions and raises InvalidStateTransitionError
on illegal moves. State objects are stateless flyweights; Order serializes
transitions with a lock so concurrent ship/cancel calls cannot both succeed.
"""

from __future__ import annotations
from abc import ABC
from dataclasses import dataclass
import threading
from typing import Callable, List, Optional, Tuple


class OrderStateError(Exception):
    """Base error for order lifecycle operations."""


class InvalidOrderIdError(OrderStateError):
    """Raised when an order is created with a blank ID."""


class InvalidStateTransitionError(OrderStateError):
    """Raised when an action is not permitted in the order's current state."""


@dataclass(frozen=True)
class TransitionRecord:
    order_id: str
    action: str
    from_state: str
    to_state: str


class OrderState(ABC):
    """Base state: denies every action by default unless overridden."""

    name: str = "UNKNOWN"

    def _deny(self, order: Order, action: str) -> None:
        raise InvalidStateTransitionError(
            f"cannot '{action}' order '{order.order_id}' while in state '{self.name}'"
        )

    def pay(self, order: Order) -> OrderState:
        self._deny(order, "pay")
        return self  # unreachable

    def ship(self, order: Order) -> OrderState:
        self._deny(order, "ship")
        return self

    def deliver(self, order: Order) -> OrderState:
        self._deny(order, "deliver")
        return self

    def cancel(self, order: Order) -> OrderState:
        self._deny(order, "cancel")
        return self


class CreatedState(OrderState):
    name = "CREATED"

    def pay(self, order: Order) -> OrderState:
        return PAID

    def cancel(self, order: Order) -> OrderState:
        return CANCELLED


class PaidState(OrderState):
    name = "PAID"

    def ship(self, order: Order) -> OrderState:
        return SHIPPED

    def cancel(self, order: Order) -> OrderState:
        return CANCELLED


class ShippedState(OrderState):
    name = "SHIPPED"

    def deliver(self, order: Order) -> OrderState:
        return DELIVERED


class DeliveredState(OrderState):
    name = "DELIVERED"


class CancelledState(OrderState):
    name = "CANCELLED"


# Stateless flyweight instances reused across all Order contexts.
CREATED = CreatedState()
PAID = PaidState()
SHIPPED = ShippedState()
DELIVERED = DeliveredState()
CANCELLED = CancelledState()


TransitionHook = Callable[[TransitionRecord], None]


class Order:
    """
    Context holding the current OrderState.

    Transitions are atomic under `_lock`. Optional `on_transition` callbacks run
    outside `_lock` so external listeners cannot deadlock the order state machine.
    """

    def __init__(self, order_id: str, on_transition: Optional[TransitionHook] = None) -> None:
        if not order_id.strip():
            raise InvalidOrderIdError("order_id must be non-empty")
        self.order_id = order_id
        self._state: OrderState = CREATED
        self._history: List[TransitionRecord] = []
        self._on_transition = on_transition
        self._lock = threading.Lock()

    @property
    def state_name(self) -> str:
        with self._lock:
            return self._state.name

    @property
    def history(self) -> Tuple[TransitionRecord, ...]:
        with self._lock:
            return tuple(self._history)

    def _apply(self, action: str, method_name: str) -> TransitionRecord:
        with self._lock:
            before = self._state
            next_state: OrderState = getattr(before, method_name)(self)
            self._state = next_state
            record = TransitionRecord(self.order_id, action, before.name, next_state.name)
            self._history.append(record)
        # Notify hook outside the lock so callbacks cannot deadlock or re-enter under lock.
        if self._on_transition is not None:
            self._on_transition(record)
        return record

    def pay(self) -> TransitionRecord:
        return self._apply("pay", "pay")

    def ship(self) -> TransitionRecord:
        return self._apply("ship", "ship")

    def deliver(self) -> TransitionRecord:
        return self._apply("deliver", "deliver")

    def cancel(self) -> TransitionRecord:
        return self._apply("cancel", "cancel")


if __name__ == "__main__":
    # 1. Happy path: CREATED -> PAID -> SHIPPED -> DELIVERED
    events: List[TransitionRecord] = []
    order = Order("ORD-501", on_transition=events.append)
    assert order.state_name == "CREATED"

    # Illegal: cannot ship or deliver an unpaid order
    for illegal in (order.ship, order.deliver):
        try:
            illegal()
            raise AssertionError("illegal transition from CREATED must fail")
        except InvalidStateTransitionError:
            pass
    assert order.state_name == "CREATED"

    order.pay()
    assert order.state_name == "PAID"
    order.ship()
    assert order.state_name == "SHIPPED"

    # Illegal: cannot cancel after shipment
    try:
        order.cancel()
        raise AssertionError("cancelling a SHIPPED order must fail")
    except InvalidStateTransitionError:
        pass

    order.deliver()
    assert order.state_name == "DELIVERED"
    assert [r.to_state for r in events] == ["PAID", "SHIPPED", "DELIVERED"]
    assert len(order.history) == 3

    # 2. Edge case: terminal states reject every action
    for terminal_action in (order.pay, order.ship, order.deliver, order.cancel):
        try:
            terminal_action()
            raise AssertionError("DELIVERED is terminal")
        except InvalidStateTransitionError:
            pass

    cancelled = Order("ORD-502")
    cancelled.pay()
    cancelled.cancel()
    assert cancelled.state_name == "CANCELLED"
    for terminal_action in (cancelled.pay, cancelled.ship, cancelled.deliver, cancelled.cancel):
        try:
            terminal_action()
            raise AssertionError("CANCELLED is terminal")
        except InvalidStateTransitionError:
            pass

    # 3. Edge case: concurrent ship() vs cancel() on a PAID order — exactly one wins
    for i in range(25):
        raced = Order(f"RACE-{i}")
        raced.pay()
        barrier = threading.Barrier(2)
        outcomes: List[str] = []
        out_lock = threading.Lock()

        def try_op(op_name: str, fn: Callable[[], TransitionRecord]) -> None:
            barrier.wait()
            try:
                fn()
                with out_lock:
                    outcomes.append(op_name)
            except InvalidStateTransitionError:
                pass

        t_ship = threading.Thread(target=try_op, args=("ship", raced.ship))
        t_cancel = threading.Thread(target=try_op, args=("cancel", raced.cancel))
        t_ship.start()
        t_cancel.start()
        t_ship.join()
        t_cancel.join()
        assert len(outcomes) == 1, f"both or neither succeeded: {outcomes}"
        assert raced.state_name == ("SHIPPED" if outcomes[0] == "ship" else "CANCELLED")

    # 4. Edge case: blank order_id rejected & raising transition hook does not deadlock
    try:
        Order("   ")
        raise AssertionError("blank order_id must fail")
    except InvalidOrderIdError:
        pass

    def bad_hook(_rec: TransitionRecord) -> None:
        raise RuntimeError("audit sink offline")

    hooked = Order("ORD-503", on_transition=bad_hook)
    try:
        hooked.pay()
        raise AssertionError("hook exception must propagate")
    except RuntimeError:
        pass
    assert hooked.state_name == "PAID"  # state transitioned cleanly, lock released

    print("State pattern verified!")
