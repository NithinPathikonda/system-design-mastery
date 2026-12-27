"""
Checkout service: small on purpose, so that the tests are the lesson.
Read it with test_checkout.py. Standard library only.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import threading
from typing import Dict, Optional, Protocol


class CheckoutError(Exception):
    """Base class for errors the caller can handle."""


class InvalidOrderError(CheckoutError):
    pass


class OutOfStockError(CheckoutError):
    pass


class OrderConflictError(CheckoutError):
    """The same order id was used for a different order."""


class OrderNotFoundError(CheckoutError):
    pass


class PaymentDeclinedError(Exception):
    """The provider said no. No money moved."""


class PaymentTimeoutError(Exception):
    """No answer. Money may or may not have moved."""


def _is_count(value: object, minimum: int) -> bool:
    """A whole number. bool is a kind of int in Python, and nan passes every `<` check, so test the type."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


class OrderStatus(Enum):
    PENDING = "PENDING"
    PAID = "PAID"
    DECLINED = "DECLINED"


class PaymentGateway(Protocol):
    def charge(self, order_id: str, cents: int) -> None:
        """Raises PaymentDeclinedError or PaymentTimeoutError. Same order_id never charges twice."""
        ...

    def find_result(self, order_id: str) -> Optional[bool]:
        """True: charged. False: finally declined. None: not known yet."""
        ...


@dataclass(frozen=True)
class Order:
    order_id: str
    sku: str
    quantity: int
    cents: int
    status: OrderStatus = OrderStatus.PENDING

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.sku.strip():
            raise InvalidOrderError("order_id and sku are required")
        if not _is_count(self.quantity, 1) or not _is_count(self.cents, 1):
            raise InvalidOrderError("quantity and cents must be positive whole numbers")


class CheckoutService:
    def __init__(self, gateway: PaymentGateway, stock: Dict[str, int]) -> None:
        if not all(_is_count(units, 0) for units in stock.values()):
            raise InvalidOrderError("stock must be whole numbers, zero or more")
        self._gateway = gateway
        self._stock = dict(stock)
        self._orders: Dict[str, Order] = {}
        self._lock = threading.Lock()

    def stock_of(self, sku: str) -> int:
        with self._lock:
            return self._stock.get(sku, 0)

    def place_order(self, order_id: str, sku: str, quantity: int, cents: int) -> Order:
        wanted = Order(order_id, sku, quantity, cents)
        with self._lock:
            existing = self._orders.get(order_id)
            if existing is not None:
                if (existing.sku, existing.quantity, existing.cents) != (sku, quantity, cents):
                    raise OrderConflictError(f"{order_id} was already used for a different order")
                return existing  # a repeated request: never reserve or charge again
            if self._stock.get(sku, 0) < quantity:
                raise OutOfStockError(f"not enough {sku}")
            self._stock[sku] -= quantity
            self._orders[order_id] = wanted

        try:
            self._gateway.charge(order_id, cents)  # the lock is not held during this slow call
        except PaymentDeclinedError:
            return self._finish(order_id, OrderStatus.DECLINED)
        except PaymentTimeoutError:
            return self._current(order_id)  # unknown is not failure: keep the stock, reconcile later
        return self._finish(order_id, OrderStatus.PAID)

    def reconcile(self, order_id: str) -> Order:
        order = self._current(order_id)
        if order.status is not OrderStatus.PENDING:
            return order
        charged = self._gateway.find_result(order_id)
        if charged is None:
            return self._current(order_id)
        return self._finish(order_id, OrderStatus.PAID if charged else OrderStatus.DECLINED)

    def _current(self, order_id: str) -> Order:
        with self._lock:
            if order_id not in self._orders:
                raise OrderNotFoundError(order_id)
            return self._orders[order_id]

    def _finish(self, order_id: str, status: OrderStatus) -> Order:
        with self._lock:
            order = self._orders[order_id]
            if order.status is not OrderStatus.PENDING:
                return order  # another thread finished it first
            if status is OrderStatus.DECLINED:
                self._stock[order.sku] += order.quantity
            order = Order(order.order_id, order.sku, order.quantity, order.cents, status)
            self._orders[order_id] = order
            return order


if __name__ == "__main__":
    print("The checks for this file are in test_checkout.py")
