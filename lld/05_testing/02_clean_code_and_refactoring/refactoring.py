"""Refactoring one messy function in safe steps.

`price_order_before` works, but is hard to read and to extend. `price_order` does exactly the same,
except for one bug that the comparison found and that we fix on purpose.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from itertools import product

# --- Before ------------------------------------------------------------------


def price_order_before(d: dict, t: str, f: bool = False) -> int:  # type: ignore[type-arg]
    r = 0
    for i in d["items"]:
        if i["q"] > 0:
            if t == "gold":
                r = r + i["q"] * i["p"] - i["q"] * i["p"] * 10 // 100
            else:
                if t == "staff":
                    r = r + i["q"] * i["p"] - i["q"] * i["p"] * 30 // 100
                else:
                    r = r + i["q"] * i["p"]
    if f:
        return r
    else:
        if r > 5000:
            return r
        else:
            return r + 499  # also charges an empty order


# --- After -------------------------------------------------------------------

FREE_DELIVERY_ABOVE_CENTS = 5_000
DELIVERY_CENTS = 499


class CustomerType(Enum):
    REGULAR = "regular"
    GOLD = "gold"
    STAFF = "staff"


class Delivery(Enum):
    SHIP = "ship"
    PICK_UP = "pick_up"


DISCOUNT_PERCENT = {CustomerType.REGULAR: 0, CustomerType.GOLD: 10, CustomerType.STAFF: 30}


@dataclass(frozen=True)
class Line:
    quantity: int
    unit_cents: int

    def __post_init__(self) -> None:
        for value in (self.quantity, self.unit_cents):
            if not isinstance(value, int) or isinstance(value, bool):  # NaN would pass every < check
                raise ValueError("quantity and price must be whole numbers")
        if self.quantity <= 0 or self.unit_cents < 0:
            raise ValueError("quantity must be positive and price not negative")

    def total(self, customer: CustomerType) -> int:
        full = self.quantity * self.unit_cents
        return full - full * DISCOUNT_PERCENT[customer] // 100


def delivery_fee(goods_cents: int, delivery: Delivery) -> int:
    if delivery is Delivery.PICK_UP or goods_cents > FREE_DELIVERY_ABOVE_CENTS:
        return 0
    return DELIVERY_CENTS


def price_order(lines: list[Line], customer: CustomerType, delivery: Delivery) -> int:
    if not lines:
        return 0  # the bug fix: an empty order costs nothing
    goods = sum(line.total(customer) for line in lines)
    return goods + delivery_fee(goods, delivery)


if __name__ == "__main__":
    # Step 1 of any refactoring: hold the old behaviour still. Compare old and new on many inputs,
    # including both sides of every limit (5,000 is not free, 5,001 is) and amounts that round.
    some_lines = [Line(1, 0), Line(1, 1), Line(3, 333), Line(1, 5_000), Line(1, 5_001), Line(2, 2_501)]
    compared = 0
    for size in (1, 2):
        for lines in product(some_lines, repeat=size):
            old_input = {"items": [{"q": line.quantity, "p": line.unit_cents} for line in lines]}
            for customer, delivery in product(CustomerType, Delivery):
                old = price_order_before(old_input, customer.value, delivery is Delivery.PICK_UP)
                assert price_order(list(lines), customer, delivery) == old, (lines, customer, delivery)
                compared += 1
    assert compared == (6 + 36) * 3 * 2

    # The one difference is intended, small, and has its own check
    assert price_order_before({"items": []}, "gold") == 499
    assert price_order([], CustomerType.GOLD, Delivery.SHIP) == 0

    # A typing mistake used to mean "no discount" in silence. Now it fails at once
    assert price_order_before({"items": [{"q": 1, "p": 100}]}, "glod", True) == 100

    def rejects(action: Callable[[], object]) -> None:
        try:
            action()
        except ValueError:
            return
        raise AssertionError("expected ValueError")

    rejects(lambda: CustomerType("glod"))
    rejects(lambda: Line(0, 100))
    rejects(lambda: Line(True, 100))
    rejects(lambda: Line(float("nan"), 100))  # type: ignore[arg-type]
    rejects(lambda: Line(1, 9.5))  # type: ignore[arg-type]
    assert set(DISCOUNT_PERCENT) == set(CustomerType), "every customer type needs a discount"

    print(f"Refactoring verified on {compared} inputs!")
