"""OOP drills: a small bank.

1. Money       - a value object: equal by content, never changes.
2. BankAccount - an entity: has an identity and protects its own rules.
3. Notifier    - an interface that is injected, so it can be swapped.
4. LowerKeys   - why inheriting from a class you do not control is risky.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import FrozenInstanceError, dataclass
from typing import Protocol


class BankError(Exception):
    """Base for every error a caller may want to catch."""


class InvalidAmountError(BankError):
    pass


class CurrencyMismatchError(BankError):
    pass


class InsufficientFundsError(BankError):
    pass


# --- 1. Value object ---------------------------------------------------------


@dataclass(frozen=True)
class Money:
    """Whole cents, because 0.1 + 0.2 != 0.3 with floats."""

    cents: int
    currency: str

    def __post_init__(self) -> None:
        # bool is a kind of int in Python, so True would pass as 1 cent
        if not isinstance(self.cents, int) or isinstance(self.cents, bool) or self.cents < 0:
            raise InvalidAmountError("cents must be a whole number, zero or more")
        # isupper() alone accepts "US$", because it ignores characters that have no case
        code = self.currency
        if not (isinstance(code, str) and len(code) == 3 and code.isascii() and code.isalpha() and code.isupper()):
            raise InvalidAmountError("currency must be a code such as USD")

    def __add__(self, other: Money) -> Money:
        self._same_currency(other)
        return Money(self.cents + other.cents, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._same_currency(other)
        if other.cents > self.cents:
            raise InsufficientFundsError(f"{self} is less than {other}")
        return Money(self.cents - other.cents, self.currency)

    def __str__(self) -> str:
        return f"{self.cents // 100}.{self.cents % 100:02d} {self.currency}"

    def _same_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(f"{self.currency} and {other.currency}")


# --- 2. Entity ---------------------------------------------------------------


class BankAccount:
    """Equal by id, not by balance. The balance changes only through its methods."""

    def __init__(self, account_id: str, owner: str, balance: Money) -> None:
        self._id = account_id
        self._owner = owner
        self._balance = balance

    @property
    def id(self) -> str:
        return self._id

    @property
    def owner(self) -> str:
        return self._owner

    @property
    def balance(self) -> Money:
        return self._balance

    def deposit(self, amount: Money) -> None:
        self._require_positive(amount)
        self._balance = self._balance + amount

    def withdraw(self, amount: Money) -> None:
        self._require_positive(amount)
        self._balance = self._balance - amount

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BankAccount):
            return NotImplemented
        return self._id == other._id

    def __hash__(self) -> int:
        return hash(self._id)  # must use the same field as __eq__, and one that never changes

    def __repr__(self) -> str:
        return f"BankAccount({self._id!r}, {self._owner!r}, {self._balance})"

    @staticmethod
    def _require_positive(amount: Money) -> None:
        if amount.cents == 0:
            raise InvalidAmountError("amount must be more than zero")


# --- 3. Interface and injection ----------------------------------------------


class Notifier(Protocol):
    """Any class with this method fits. It does not need to inherit from Notifier."""

    def send(self, recipient: str, message: str) -> None: ...


class InMemoryNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, recipient: str, message: str) -> None:
        self.sent.append((recipient, message))


class TransferService:
    """Single-threaded on purpose. The concurrency pages add locks to this same idea."""

    def __init__(self, notifier: Notifier, on_error: Callable[[Exception], None] | None = None) -> None:
        self._notifier = notifier
        self._on_error = on_error

    def transfer(self, source: BankAccount, target: BankAccount, amount: Money) -> None:
        if source == target:
            raise InvalidAmountError("source and target must differ")
        # Check the target BEFORE taking money. Otherwise a failed deposit would lose it.
        if target.balance.currency != amount.currency:
            raise CurrencyMismatchError(f"target account uses {target.balance.currency}")
        source.withdraw(amount)
        target.deposit(amount)
        self._notify(source.owner, f"sent {amount}")
        self._notify(target.owner, f"received {amount}")

    def _notify(self, recipient: str, message: str) -> None:
        try:
            self._notifier.send(recipient, message)
        except Exception as error:  # the money has moved: a failed email must not look like a failed transfer
            if self._on_error is not None:
                try:
                    self._on_error(error)
                except Exception:  # a broken error handler must not undo that either
                    pass


# --- 4. Inheritance or composition -------------------------------------------


class LowerKeysByInheritance(dict[str, int]):
    """Looks right, but dict.update() does not call our __setitem__."""

    def __setitem__(self, key: str, value: int) -> None:
        super().__setitem__(key.lower(), value)


class LowerKeys:
    """Composition: only our own methods can reach the data."""

    def __init__(self) -> None:
        self._data: dict[str, int] = {}

    def set(self, key: str, value: int) -> None:
        self._data[key.lower()] = value

    def update(self, items: dict[str, int]) -> None:
        for key, value in items.items():
            self.set(key, value)

    def get(self, key: str) -> int | None:
        return self._data.get(key.lower())


class Exporter(ABC):
    """ABC: shared code lives here, and an incomplete child cannot be created."""

    def export(self, rows: list[str]) -> str:
        return "\n".join(self.line(row) for row in rows)

    @abstractmethod
    def line(self, row: str) -> str: ...


class BulletExporter(Exporter):
    def line(self, row: str) -> str:
        return f"- {row}"


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    # Value object: equal by content, cannot change, checks itself
    assert Money(100, "USD") == Money(100, "USD") and len({Money(1, "USD"), Money(1, "USD")}) == 1
    assert str(Money(10_050, "USD") + Money(5_025, "USD")) == "150.75 USD"
    rejects(FrozenInstanceError, lambda: setattr(Money(1, "USD"), "cents", 5))
    for bad in (-1, 1.5, True, float("nan")):
        rejects(InvalidAmountError, lambda: Money(bad, "USD"))  # type: ignore[arg-type]
    for code in ("usd", "US$", "A B", "USDX", None):
        rejects(InvalidAmountError, lambda: Money(1, code))  # type: ignore[arg-type]

    # Entity: same id means same account, even when the balance differs
    alice = BankAccount("a1", "Alice", Money(50_000, "USD"))
    bob = BankAccount("b1", "Bob", Money(10_000, "USD"))
    assert alice == BankAccount("a1", "Alice", Money(0, "USD")) and alice != bob
    rejects(AttributeError, lambda: setattr(alice, "balance", Money(1, "USD")))
    accounts = {alice}
    alice.deposit(Money(1, "USD"))
    assert alice in accounts, "the hash must not change when the balance changes"
    alice.withdraw(Money(1, "USD"))

    # Transfer: everything or nothing
    notifier = InMemoryNotifier()
    service = TransferService(notifier)
    service.transfer(alice, bob, Money(15_000, "USD"))
    assert (alice.balance.cents, bob.balance.cents) == (35_000, 25_000)
    assert notifier.sent == [("Alice", "sent 150.00 USD"), ("Bob", "received 150.00 USD")]
    euro = BankAccount("e1", "Eva", Money(0, "EUR"))
    rejects(CurrencyMismatchError, lambda: service.transfer(alice, euro, Money(100, "USD")))
    rejects(InsufficientFundsError, lambda: service.transfer(alice, bob, Money(35_001, "USD")))
    rejects(InvalidAmountError, lambda: service.transfer(alice, bob, Money(0, "USD")))
    rejects(InvalidAmountError, lambda: service.transfer(alice, alice, Money(1, "USD")))
    assert (alice.balance.cents, bob.balance.cents, euro.balance.cents) == (35_000, 25_000, 0)
    assert len(notifier.sent) == 2, "a refused transfer sends nothing"

    # Swap the notifier: a broken one cannot undo or hide a finished transfer
    class BrokenNotifier:
        def send(self, recipient: str, message: str) -> None:
            raise ConnectionError("email is down")

    errors: list[Exception] = []
    TransferService(BrokenNotifier(), errors.append).transfer(bob, alice, Money(5_000, "USD"))
    assert (alice.balance.cents, bob.balance.cents) == (40_000, 20_000) and len(errors) == 2

    def broken_handler(error: Exception) -> None:
        raise RuntimeError("the logger is down too")

    TransferService(BrokenNotifier(), broken_handler).transfer(alice, bob, Money(5_000, "USD"))
    assert (alice.balance.cents, bob.balance.cents) == (35_000, 25_000)

    # Inheriting from dict leaves a hole. Composition does not
    leaky = LowerKeysByInheritance()
    leaky["A"] = 1
    leaky.update({"B": 2})
    assert dict(leaky) == {"a": 1, "B": 2}
    solid = LowerKeys()
    solid.update({"B": 2})
    assert solid.get("b") == solid.get("B") == 2

    # ABC
    assert BulletExporter().export(["x", "y"]) == "- x\n- y"
    rejects(TypeError, lambda: Exporter())  # type: ignore[abstract]

    print("All OOP drills passed!")
