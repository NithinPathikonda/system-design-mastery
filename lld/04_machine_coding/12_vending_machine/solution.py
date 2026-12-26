"""
Vending Machine - SDE-III Machine Coding Solution

State pattern: each state decides what is allowed, so there is no if/elif on status.
Change       : greedy is correct here even with limited coins, because every
               denomination divides the next one (1 | 5 | 10 | 20). For a set like
               (1, 3, 4) greedy fails and you would need dynamic programming.
"""

from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
import threading
from typing import Dict, Mapping, Optional

DENOMINATIONS = (20, 10, 5, 1)
Coins = Mapping[int, int]  # denomination -> count


class VendingError(Exception):
    """Base error for the machine."""


class InvalidActionError(VendingError):
    pass


class InvalidCoinError(VendingError):
    pass


class UnknownProductError(VendingError):
    pass


class SoldOutError(VendingError):
    pass


class InsufficientFundsError(VendingError):
    pass


class ExactChangeOnlyError(VendingError):
    pass


@dataclass(frozen=True)
class Product:
    code: str
    name: str
    price: int


@dataclass(frozen=True)
class Purchase:
    product: Product
    change: Coins


def make_change(amount: int, available: Coins) -> Optional[Dict[int, int]]:
    """Fewest coins, or None when the machine cannot pay this amount."""
    change: Dict[int, int] = {}
    for coin in DENOMINATIONS:
        count = min(amount // coin, available.get(coin, 0))
        if count:
            change[coin] = count
            amount -= coin * count
    return change if amount == 0 else None


class State:
    """By default every action is refused; each state opens only what it allows."""

    name = "?"

    def insert(self, machine: VendingMachine, coin: int) -> State:
        raise InvalidActionError(f"cannot insert money while {self.name}")

    def select(self, machine: VendingMachine, code: str) -> Purchase:
        raise InvalidActionError(f"cannot select while {self.name}")

    def cancel(self, machine: VendingMachine) -> Coins:
        raise InvalidActionError(f"nothing to cancel while {self.name}")


class IdleState(State):
    name = "idle"

    def insert(self, machine: VendingMachine, coin: int) -> State:
        machine._accept(coin)
        return HAS_MONEY

    def select(self, machine: VendingMachine, code: str) -> Purchase:
        raise InsufficientFundsError("insert money first")


class HasMoneyState(State):
    name = "has money"

    def insert(self, machine: VendingMachine, coin: int) -> State:
        machine._accept(coin)
        return self

    def select(self, machine: VendingMachine, code: str) -> Purchase:
        # Check everything before changing anything. On an error the money stays in,
        # so the customer can add more, pick something else, or cancel.
        product = machine._require_stock(code)
        balance = machine.balance
        if balance < product.price:
            raise InsufficientFundsError(f"{product.price - balance} more needed")
        change = make_change(balance - product.price, machine._bank + machine._inserted)
        if change is None:
            raise ExactChangeOnlyError("the machine cannot give the right change")
        machine._state = DISPENSING
        return machine._dispense(product, change)

    def cancel(self, machine: VendingMachine) -> Coins:
        return machine._refund()


class DispensingState(State):
    name = "dispensing"


class SoldOutState(State):
    name = "sold out"


IDLE, HAS_MONEY, DISPENSING, SOLD_OUT = IdleState(), HasMoneyState(), DispensingState(), SoldOutState()


class VendingMachine:
    def __init__(self, bank: Optional[Coins] = None) -> None:
        self._products: Dict[str, Product] = {}
        self._stock: Counter[str] = Counter()
        self._bank: Counter[int] = Counter(bank or {})
        self._inserted: Counter[int] = Counter()
        self._state: State = SOLD_OUT
        self._lock = threading.RLock()

    # Customer actions
    def insert(self, coin: int) -> int:
        with self._lock:
            self._state = self._state.insert(self, coin)
            return self.balance

    def select(self, code: str) -> Purchase:
        with self._lock:
            return self._state.select(self, code)

    def cancel(self) -> Coins:
        with self._lock:
            return self._state.cancel(self)

    # Operator action
    def restock(self, product: Product, quantity: int) -> None:
        if quantity <= 0 or product.price <= 0:
            raise VendingError("quantity and price must be positive")
        with self._lock:
            self._products[product.code] = product
            self._stock[product.code] += quantity
            if self._state is SOLD_OUT:
                self._state = IDLE

    @property
    def state(self) -> str:
        return self._state.name

    @property
    def balance(self) -> int:
        return sum(coin * count for coin, count in self._inserted.items())

    @property
    def cash_total(self) -> int:
        return sum(coin * count for coin, count in (self._bank + self._inserted).items())

    # Used by the states, always with the lock held
    def _accept(self, coin: int) -> None:
        if coin not in DENOMINATIONS:
            raise InvalidCoinError(f"{coin} is not accepted")
        self._inserted[coin] += 1

    def _require_stock(self, code: str) -> Product:
        if code not in self._products:
            raise UnknownProductError(code)
        if self._stock[code] == 0:
            raise SoldOutError(code)
        return self._products[code]

    def _dispense(self, product: Product, change: Dict[int, int]) -> Purchase:
        self._bank += self._inserted
        self._bank -= Counter(change)
        self._inserted.clear()
        self._stock[product.code] -= 1
        self._reset()
        return Purchase(product, change)

    def _refund(self) -> Coins:
        coins = dict(self._inserted)  # give back the same coins, so a refund never fails
        self._inserted.clear()
        self._reset()
        return coins

    def _reset(self) -> None:
        self._state = IDLE if any(self._stock.values()) else SOLD_OUT


if __name__ == "__main__":
    from itertools import product as combos

    def rejects(error: type, action) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    COLA, CHIPS = Product("A1", "Cola", 12), Product("B1", "Chips", 25)

    print("=== Buy with change ===")
    vm = VendingMachine({1: 10, 5: 2, 10: 1})
    assert vm.state == "sold out"
    vm.restock(COLA, 2)
    vm.restock(CHIPS, 1)
    cash = vm.cash_total
    rejects(InsufficientFundsError, lambda: vm.select("A1"))
    vm.insert(20)
    bought = vm.select("A1")
    assert bought.product is COLA and bought.change == {5: 1, 1: 3}
    assert vm.state == "idle" and vm.cash_total == cash + 12

    print("=== Errors keep the money; cancel returns the same coins ===")
    vm.insert(10)
    rejects(InsufficientFundsError, lambda: vm.select("B1"))
    rejects(UnknownProductError, lambda: vm.select("Z9"))
    rejects(InvalidCoinError, lambda: vm.insert(3))
    vm.insert(1)
    assert vm.balance == 11 and vm.cancel() == {10: 1, 1: 1}
    rejects(InvalidActionError, vm.cancel)

    print("=== No change available: the sale is refused, nothing is lost ===")
    poor = VendingMachine()
    poor.restock(COLA, 1)
    poor.insert(20)
    rejects(ExactChangeOnlyError, lambda: poor.select("A1"))
    assert poor.balance == 20 and poor.cancel() == {20: 1}
    for coin in (10, 1, 1):  # exact money works
        poor.insert(coin)
    assert poor.select("A1").change == {}
    assert poor.state == "sold out"
    rejects(InvalidActionError, lambda: poor.insert(10))
    poor.restock(COLA, 1)
    assert poor.state == "idle"

    print("=== Greedy change equals brute force for every small coin stock ===")
    for stock in combos(range(3), repeat=4):
        available = dict(zip(DENOMINATIONS, stock))
        best: Dict[int, int] = {}
        for used in combos(*(range(n + 1) for n in stock)):
            total = sum(c * n for c, n in zip(DENOMINATIONS, used))
            best[total] = min(best.get(total, 99), sum(used))
        for amount in range(75):
            change = make_change(amount, available)
            assert (sum(change.values()) if change is not None else None) == best.get(amount)
    print("Vending machine verified!")
