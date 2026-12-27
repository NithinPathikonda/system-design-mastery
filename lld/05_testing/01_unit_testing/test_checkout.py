"""
Tests for checkout.py.  Run:  python3 lld/05_testing/01_unit_testing/test_checkout.py
Each test has three parts: arrange, act, assert. Each name states one rule.
"""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import threading
from typing import Callable, Dict, List, Optional
import unittest

from checkout import (CheckoutService, InvalidOrderError, OrderConflictError, OrderNotFoundError,
                      OrderStatus, OutOfStockError, PaymentDeclinedError, PaymentTimeoutError)

WAIT_S = 5


class FakeGateway:
    """A fake: a small working stand-in that we control. No network, no sleeping."""

    def __init__(self, error: Optional[Exception] = None,
                 on_charge: Optional[Callable[[], None]] = None) -> None:
        self.error = error
        self.on_charge = on_charge
        self.on_find: Optional[Callable[[], object]] = None
        self.results: Dict[str, bool] = {}
        self.charged: List[str] = []
        self._lock = threading.Lock()

    def charge(self, order_id: str, cents: int) -> None:
        with self._lock:
            self.charged.append(order_id)
        if self.on_charge is not None:
            self.on_charge()
        if self.error is not None:
            raise self.error

    def find_result(self, order_id: str) -> Optional[bool]:
        if self.on_find is not None:
            self.on_find()
        return self.results.get(order_id)


class PlaceOrderTests(unittest.TestCase):
    def test_paid_order_takes_stock(self) -> None:
        service = CheckoutService(FakeGateway(), {"pen": 5})
        order = service.place_order("o1", "pen", 2, 300)
        self.assertIs(order.status, OrderStatus.PAID)
        self.assertEqual(service.stock_of("pen"), 3)

    def test_last_unit_can_be_bought_but_not_one_more(self) -> None:
        gateway = FakeGateway()
        service = CheckoutService(gateway, {"pen": 2})
        service.place_order("o1", "pen", 2, 300)
        with self.assertRaises(OutOfStockError):
            service.place_order("o2", "pen", 1, 150)
        self.assertEqual(gateway.charged, ["o1"], "must not charge when there is no stock")

    def test_invalid_input_is_rejected_before_anything_changes(self) -> None:
        gateway = FakeGateway()
        service = CheckoutService(gateway, {"pen": 5})
        for order_id, sku, quantity, cents in (("", "pen", 1, 100), ("o1", "", 1, 100),
                                               ("o1", "pen", 0, 100), ("o1", "pen", -1, 100),
                                               ("o1", "pen", 1, 0), ("  ", "pen", 1, 100), ("o1", "pen", True, 100),
                                               ("o1", "pen", float("nan"), 100), ("o1", "pen", 1, 9.5)):
            with self.subTest(order_id=order_id, sku=sku, quantity=quantity, cents=cents):
                with self.assertRaises(InvalidOrderError):
                    service.place_order(order_id, sku, quantity, cents)
        self.assertEqual((service.stock_of("pen"), gateway.charged), (5, []))

    def test_stock_must_be_whole_numbers(self) -> None:
        for units in (-1, True, float("nan")):
            with self.subTest(units=units), self.assertRaises(InvalidOrderError):
                CheckoutService(FakeGateway(), {"pen": units})

    def test_declined_payment_returns_stock(self) -> None:
        service = CheckoutService(FakeGateway(error=PaymentDeclinedError()), {"pen": 5})
        order = service.place_order("o1", "pen", 2, 300)
        self.assertIs(order.status, OrderStatus.DECLINED)
        self.assertEqual(service.stock_of("pen"), 5)


class RepeatedRequestTests(unittest.TestCase):
    def test_same_request_twice_charges_once(self) -> None:
        gateway = FakeGateway()
        service = CheckoutService(gateway, {"pen": 5})
        first = service.place_order("o1", "pen", 2, 300)
        second = service.place_order("o1", "pen", 2, 300)
        self.assertEqual(first, second)
        self.assertEqual(gateway.charged, ["o1"])
        self.assertEqual(service.stock_of("pen"), 3)

    def test_same_id_for_a_different_order_is_an_error(self) -> None:
        service = CheckoutService(FakeGateway(), {"pen": 5})
        service.place_order("o1", "pen", 2, 300)
        with self.assertRaises(OrderConflictError):
            service.place_order("o1", "pen", 3, 300)


class UnknownOutcomeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gateway = FakeGateway(error=PaymentTimeoutError())
        self.service = CheckoutService(self.gateway, {"pen": 5})
        self.order = self.service.place_order("o1", "pen", 2, 300)

    def test_timeout_keeps_order_pending_and_stock_reserved(self) -> None:
        self.assertIs(self.order.status, OrderStatus.PENDING)
        self.assertEqual(self.service.stock_of("pen"), 3)

    def test_reconcile_uses_the_real_result(self) -> None:
        for charged, status, stock in ((True, OrderStatus.PAID, 3), (False, OrderStatus.DECLINED, 5)):
            with self.subTest(charged=charged):
                self.setUp()
                self.gateway.results["o1"] = charged
                self.assertIs(self.service.reconcile("o1").status, status)
                self.service.reconcile("o1")  # a second run must change nothing
                self.assertEqual(self.service.stock_of("pen"), stock)

    def test_reconcile_waits_when_the_provider_does_not_know_yet(self) -> None:
        self.assertIs(self.service.reconcile("o1").status, OrderStatus.PENDING)
        self.assertEqual(self.service.stock_of("pen"), 3)

    def test_reconcile_of_unknown_order_is_an_error(self) -> None:
        with self.assertRaises(OrderNotFoundError):
            self.service.reconcile("missing")


class ConcurrencyTests(unittest.TestCase):
    def test_five_units_and_twenty_buyers_gives_exactly_five_sales(self) -> None:
        gateway = FakeGateway()
        service = CheckoutService(gateway, {"pen": 5})
        start = threading.Barrier(20)

        def buy(number: int) -> bool:
            start.wait(WAIT_S)
            try:
                return service.place_order(f"o{number}", "pen", 1, 100).status is OrderStatus.PAID
            except OutOfStockError:
                return False

        with ThreadPoolExecutor(20) as pool:
            sold = sum(pool.map(buy, range(20)))
        self.assertEqual((sold, service.stock_of("pen"), len(gateway.charged)), (5, 0, 5))

    def test_other_callers_are_not_blocked_while_a_payment_is_slow(self) -> None:
        paying, release = threading.Event(), threading.Event()

        def slow_bank() -> None:
            paying.set()
            release.wait(WAIT_S)

        service = CheckoutService(FakeGateway(on_charge=slow_bank), {"pen": 5})
        with ThreadPoolExecutor(2) as pool:
            payment = pool.submit(service.place_order, "o1", "pen", 1, 100)
            try:
                self.assertTrue(paying.wait(WAIT_S))
                read = pool.submit(service.stock_of, "pen")
                self.assertEqual(read.result(timeout=1), 4)
            finally:
                release.set()
            self.assertIs(payment.result(WAIT_S).status, OrderStatus.PAID)

    def test_two_reconcile_runs_at_once_return_stock_once(self) -> None:
        gateway = FakeGateway(error=PaymentTimeoutError())
        service = CheckoutService(gateway, {"pen": 5})
        service.place_order("o1", "pen", 2, 300)
        gateway.results["o1"] = False
        both_asked = threading.Barrier(2)  # neither run continues until both have read PENDING
        gateway.on_find = lambda: both_asked.wait(WAIT_S)
        with ThreadPoolExecutor(2) as pool:
            orders = list(pool.map(service.reconcile, ["o1", "o1"]))
        self.assertEqual([o.status for o in orders], [OrderStatus.DECLINED] * 2)
        self.assertEqual(service.stock_of("pen"), 5)


if __name__ == "__main__":
    unittest.main()
