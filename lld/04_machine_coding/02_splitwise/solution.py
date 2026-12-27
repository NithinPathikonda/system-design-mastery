"""
Splitwise / Expense Sharing - SDE-III Machine Coding Solution

Strategy: each split rule turns a total into exact shares that always add up to it.
Balances: stored per pair of people, so everyone can see who owes whom.
Simplify: a greedy pass over net balances needs at most n - 1 payments for n people.
          Finding the true minimum is NP-hard, so greedy is the usual choice.
Money is in integer minor units (cents, paise): no rounding drift.
"""

from __future__ import annotations

import heapq
import threading
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Protocol


class SplitError(Exception):
    """Base error for expense sharing."""


class UnknownUserError(SplitError):
    pass


class InvalidSplitError(SplitError):
    pass


class DuplicateError(SplitError):
    pass


class OverpaymentError(SplitError):
    pass


def _check_total(total: int) -> None:
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
        raise InvalidSplitError("the total must be a positive whole number of minor units")


def _share_out(total: int, weights: Mapping[str, Decimal]) -> dict[str, int]:
    """Largest remainder method: round down, then give leftover units to the biggest fractions."""
    _check_total(total)
    # Fractions are exact. Decimal division would round very large totals.
    whole = sum(map(Fraction, weights.values()), Fraction(0))
    exact = {user: total * Fraction(weight) / whole for user, weight in weights.items()}
    shares = {user: int(amount) for user, amount in exact.items()}
    left = total - sum(shares.values())
    for user in sorted(exact, key=lambda u: (shares[u] - exact[u], u))[:left]:
        shares[user] += 1
    return shares


class SplitStrategy(Protocol):
    def shares(self, total: int) -> Mapping[str, int]: ...


class EqualSplit:
    def __init__(self, users: Sequence[str]) -> None:
        if not users or len(set(users)) != len(users):
            raise InvalidSplitError("users must be present and unique")
        self._users = tuple(users)

    def shares(self, total: int) -> Mapping[str, int]:
        return _share_out(total, {user: Decimal(1) for user in self._users})


class ExactSplit:
    def __init__(self, amounts: Mapping[str, int]) -> None:
        if not amounts or any(amount < 0 for amount in amounts.values()):
            raise InvalidSplitError("amounts must be present and not negative")
        self._amounts = dict(amounts)

    def shares(self, total: int) -> Mapping[str, int]:
        if sum(self._amounts.values()) != total:
            raise InvalidSplitError(f"amounts add up to {sum(self._amounts.values())}, not {total}")
        return dict(self._amounts)  # a copy, so callers cannot change this split


class PercentSplit:
    def __init__(self, percents: Mapping[str, Decimal]) -> None:
        if any(not p.is_finite() or p < 0 for p in percents.values()) or sum(percents.values(), Decimal(0)) != 100:
            raise InvalidSplitError("percentages must not be negative and must add up to 100")
        self._percents = dict(percents)

    def shares(self, total: int) -> Mapping[str, int]:
        return _share_out(total, self._percents)


@dataclass(frozen=True)
class Payment:
    payer: str
    receiver: str
    amount: int


class ExpenseBook:
    def __init__(self) -> None:
        self._users: set[str] = set()
        self._owes: defaultdict[tuple[str, str], int] = defaultdict(int)  # (debtor, creditor) -> amount
        self._expenses: set[str] = set()
        self._settlements: set[str] = set()
        self._lock = threading.Lock()

    def add_user(self, user: str) -> None:
        with self._lock:
            if user in self._users:
                raise DuplicateError(f"user {user}")
            self._users.add(user)

    def add_expense(self, expense_id: str, paid_by: str, total: int, split: SplitStrategy) -> None:
        """`expense_id` comes from the client, so a retried request cannot be counted twice."""
        _check_total(total)
        shares = dict(split.shares(total))
        if any(not isinstance(share, int) or share < 0 for share in shares.values()):
            raise InvalidSplitError("every share must be a whole number and not negative")
        if sum(shares.values()) != total:
            raise InvalidSplitError("the split does not add up to the total")
        with self._lock:
            self._require_known({paid_by} | shares.keys())
            if expense_id in self._expenses:
                raise DuplicateError(f"expense {expense_id}")
            self._expenses.add(expense_id)  # everything is checked: nothing below can fail
            for user, share in shares.items():
                self._add_debt(user, paid_by, share)

    def settle(self, settlement_id: str, payer: str, receiver: str, amount: int) -> None:
        """`settlement_id` comes from the client, so a retry cannot pay the debt twice."""
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise InvalidSplitError("the amount must be a whole number of minor units")
        with self._lock:
            self._require_known({payer, receiver})
            if settlement_id in self._settlements:
                raise DuplicateError(f"settlement {settlement_id}")
            owed = self._owes.get((payer, receiver), 0)
            if not 0 < amount <= owed:
                raise OverpaymentError(f"{payer} owes {receiver} {owed}, not {amount}")
            self._settlements.add(settlement_id)
            self._add_debt(receiver, payer, amount)

    def debts(self) -> list[Payment]:
        with self._lock:
            return [Payment(d, c, amount) for (d, c), amount in sorted(self._owes.items())]

    def simplify(self) -> list[Payment]:
        """A suggestion only: it changes no balance."""
        net: defaultdict[str, int] = defaultdict(int)
        for debt in self.debts():
            net[debt.payer] -= debt.amount
            net[debt.receiver] += debt.amount
        debtors = [(amount, user) for user, amount in net.items() if amount < 0]
        creditors = [(-amount, user) for user, amount in net.items() if amount > 0]
        heapq.heapify(debtors)
        heapq.heapify(creditors)
        payments = []
        while debtors:  # match the largest debtor with the largest creditor
            owed, debtor = heapq.heappop(debtors)
            due, creditor = heapq.heappop(creditors)
            amount = min(-owed, -due)
            payments.append(Payment(debtor, creditor, amount))
            if owed + amount:
                heapq.heappush(debtors, (owed + amount, debtor))
            if due + amount:
                heapq.heappush(creditors, (due + amount, creditor))
        return payments

    def _require_known(self, users: set[str]) -> None:
        unknown = users - self._users
        if unknown:
            raise UnknownUserError(f"{sorted(unknown)}")

    def _add_debt(self, debtor: str, creditor: str, amount: int) -> None:
        """Keeps at most one direction per pair: opposite debts cancel out."""
        if debtor == creditor or amount == 0:
            return
        balance = self._owes.pop((debtor, creditor), 0) - self._owes.pop((creditor, debtor), 0) + amount
        if balance > 0:
            self._owes[debtor, creditor] = balance
        elif balance < 0:
            self._owes[creditor, debtor] = -balance


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== Shares always add up to the total ===")
    assert EqualSplit(["a", "b", "c"]).shares(10_000) == {"a": 3334, "b": 3333, "c": 3333}
    thirds = PercentSplit({"a": Decimal("33.33"), "b": Decimal("33.33"), "c": Decimal("33.34")})
    for total in range(1, 500):
        assert sum(thirds.shares(total).values()) == total
        assert sum(EqualSplit(list("abcdefg")).shares(total).values()) == total
    rejects(InvalidSplitError, lambda: PercentSplit({"a": Decimal(50), "b": Decimal(49)}))
    rejects(InvalidSplitError, lambda: ExactSplit({"a": 5, "b": 4}).shares(10))
    rejects(InvalidSplitError, lambda: ExactSplit({"a": 15, "b": -5}))

    huge = 2 * 10**28
    assert sum(EqualSplit(["a", "b", "c"]).shares(huge).values()) == huge
    rejects(InvalidSplitError, lambda: EqualSplit(["a", "b", "c"]).shares(-1))
    rejects(InvalidSplitError, lambda: PercentSplit({"a": Decimal("NaN")}))
    fixed = ExactSplit({"a": 5, "b": 5})
    fixed.shares(10)["a"] = 99  # type: ignore[index]  # changes a copy only
    assert fixed.shares(10) == {"a": 5, "b": 5}

    print("=== Opposite debts cancel; a retry is not counted twice ===")
    book = ExpenseBook()
    for name in ("ann", "bob", "cat"):
        book.add_user(name)
    book.add_expense("e1", "ann", 30_000, EqualSplit(["ann", "bob", "cat"]))
    book.add_expense("e2", "bob", 4_000, ExactSplit({"ann": 4_000}))
    assert book.debts() == [Payment("bob", "ann", 6_000), Payment("cat", "ann", 10_000)]
    rejects(DuplicateError, lambda: book.add_expense("e2", "bob", 4_000, ExactSplit({"ann": 4_000})))

    print("=== A rejected expense changes nothing ===")
    before = book.debts()
    rejects(UnknownUserError, lambda: book.add_expense("e3", "ann", 100, EqualSplit(["bob", "zed"])))
    class NegativeSplit:
        def shares(self, total: int) -> Mapping[str, int]:
            return {"bob": total + 500, "cat": -500}

    rejects(InvalidSplitError, lambda: book.add_expense("e3", "ann", 100, NegativeSplit()))
    half: Any = 10.5
    rejects(InvalidSplitError, lambda: book.add_expense("e3", "ann", half, EqualSplit(["bob"])))
    rejects(UnknownUserError, lambda: book.settle("s0", "ghost", "ann", 10))
    assert book.debts() == before
    book.add_expense("e3", "bob", 15_000, ExactSplit({"cat": 15_000}))  # the id was not used up

    print("=== Simplify: three debts become two payments ===")
    assert len(book.debts()) == 3
    assert book.simplify() == [Payment("cat", "ann", 16_000), Payment("cat", "bob", 9_000)]

    print("=== Settling up ===")
    rejects(OverpaymentError, lambda: book.settle("s1", "bob", "ann", 6_001))
    book.settle("s1", "bob", "ann", 2_000)
    rejects(DuplicateError, lambda: book.settle("s1", "bob", "ann", 2_000))  # a retry
    assert Payment("bob", "ann", 4_000) in book.debts()
    book.settle("s2", "bob", "ann", 4_000)
    assert Payment("bob", "ann", 6_000) not in book.debts() and len(book.debts()) == 2

    print("=== 200 parallel expenses: nothing is lost ===")
    shared = ExpenseBook()
    for name in ("ann", "bob"):
        shared.add_user(name)
    threads = [threading.Thread(target=shared.add_expense, args=(f"x{n}", "ann", 10, EqualSplit(["ann", "bob"])))
               for n in range(200)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert shared.debts() == [Payment("bob", "ann", 1_000)]
    print("Splitwise verified!")
