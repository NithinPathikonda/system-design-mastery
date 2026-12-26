"""
Strategy Pattern (Behavioral) - SDE-III Implementation
Scenario: Dynamic Pricing Engine for E-commerce / Ride Sharing.

Encapsulates interchangeable pricing algorithms behind a Protocol so callers
can select or swap pricing logic at runtime without modifying the engine.
"""

from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import threading
from typing import Optional, Protocol


TWO_DP = Decimal("0.01")


class PricingError(Exception):
    """Base domain error for pricing calculations."""


class InvalidOrderError(PricingError):
    """Raised when an OrderContext has invalid numeric fields."""


class InvalidStrategyConfigError(PricingError):
    """Raised when a strategy is configured with invalid parameters."""


class InvalidPriceError(PricingError):
    """Raised when a strategy produces a negative price."""


@dataclass(frozen=True)
class OrderContext:
    base_price: Decimal
    is_vip: bool
    distance_km: float
    is_peak_hours: bool

    def __post_init__(self) -> None:
        if self.base_price < Decimal("0"):
            raise InvalidOrderError(f"base_price must be >= 0, got {self.base_price}")
        if self.distance_km < 0:
            raise InvalidOrderError(f"distance_km must be >= 0, got {self.distance_km}")


class PricingStrategy(Protocol):
    def calculate_price(self, context: OrderContext) -> Decimal:
        ...


class RegularPricingStrategy:
    """Standard baseline pricing."""

    def calculate_price(self, context: OrderContext) -> Decimal:
        return context.base_price.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class SurgePricingStrategy:
    """Applies a surge multiplier during peak hours; base price off-peak."""

    def __init__(self, multiplier: Decimal = Decimal("1.50")) -> None:
        if multiplier < Decimal("1.00"):
            raise InvalidStrategyConfigError(
                f"surge multiplier must be >= 1.00, got {multiplier}"
            )
        self._multiplier = multiplier

    def calculate_price(self, context: OrderContext) -> Decimal:
        factor = self._multiplier if context.is_peak_hours else Decimal("1.00")
        return (context.base_price * factor).quantize(TWO_DP, rounding=ROUND_HALF_UP)


class VIPDiscountStrategy:
    """Applies a percentage discount only when the customer is a VIP."""

    def __init__(self, discount_rate: Decimal = Decimal("0.20")) -> None:
        if not (Decimal("0") <= discount_rate <= Decimal("1")):
            raise InvalidStrategyConfigError(
                f"discount_rate must be in [0, 1], got {discount_rate}"
            )
        self._discount_rate = discount_rate

    def calculate_price(self, context: OrderContext) -> Decimal:
        if not context.is_vip:
            return context.base_price.quantize(TWO_DP, rounding=ROUND_HALF_UP)
        factor = Decimal("1") - self._discount_rate
        return (context.base_price * factor).quantize(TWO_DP, rounding=ROUND_HALF_UP)


class PricingEngine:
    """
    Context object delegating price calculation to a PricingStrategy.

    Reads the strategy reference once under a lock and executes outside the
    lock so concurrent set_strategy calls cannot cause torn state or block I/O.
    In high-concurrency web servers, prefer passing `strategy_override` per
    request rather than mutating a shared engine instance.
    """

    def __init__(self, strategy: PricingStrategy) -> None:
        self._strategy = strategy
        self._lock = threading.Lock()

    def set_strategy(self, strategy: PricingStrategy) -> None:
        """Dynamically swap the default strategy at runtime."""
        with self._lock:
            self._strategy = strategy

    def compute_total(
        self,
        context: OrderContext,
        strategy_override: Optional[PricingStrategy] = None,
    ) -> tuple[str, Decimal]:
        if strategy_override is not None:
            strategy = strategy_override
        else:
            with self._lock:
                strategy = self._strategy

        # Execute strategy outside the lock.
        final_price = strategy.calculate_price(context)
        if final_price < Decimal("0"):
            raise InvalidPriceError(
                f"{strategy.__class__.__name__} returned negative price: {final_price}"
            )
        return strategy.__class__.__name__, final_price


if __name__ == "__main__":
    peak_vip = OrderContext(
        base_price=Decimal("100.00"), is_vip=True, distance_km=12.5, is_peak_hours=True
    )
    offpeak_regular = OrderContext(
        base_price=Decimal("100.00"), is_vip=False, distance_km=5.0, is_peak_hours=False
    )

    # 1. Runtime swapping across concrete strategies
    engine = PricingEngine(RegularPricingStrategy())
    name, price = engine.compute_total(peak_vip)
    assert (name, price) == ("RegularPricingStrategy", Decimal("100.00"))

    engine.set_strategy(SurgePricingStrategy(multiplier=Decimal("1.75")))
    name, price = engine.compute_total(peak_vip)
    assert (name, price) == ("SurgePricingStrategy", Decimal("175.00"))
    # Off-peak order must not be surged even when SurgePricingStrategy is active
    _, offpeak_price = engine.compute_total(offpeak_regular)
    assert offpeak_price == Decimal("100.00")

    engine.set_strategy(VIPDiscountStrategy(discount_rate=Decimal("0.20")))
    name, price = engine.compute_total(peak_vip)
    assert (name, price) == ("VIPDiscountStrategy", Decimal("80.00"))

    # 2. Edge case: non-VIP must not receive VIP discount
    _, non_vip_price = engine.compute_total(offpeak_regular)
    assert non_vip_price == Decimal("100.00")

    # 3. Edge case: invalid order inputs and invalid strategy configs fail fast
    try:
        OrderContext(base_price=Decimal("-1.00"), is_vip=False, distance_km=1.0, is_peak_hours=False)
        raise AssertionError("negative base_price should fail")
    except InvalidOrderError:
        pass

    try:
        SurgePricingStrategy(multiplier=Decimal("0.80"))
        raise AssertionError("surge multiplier < 1.00 should fail")
    except InvalidStrategyConfigError:
        pass

    try:
        VIPDiscountStrategy(discount_rate=Decimal("1.50"))
        raise AssertionError("discount_rate > 1 should fail")
    except InvalidStrategyConfigError:
        pass

    # 4. Edge case: buggy strategy returning negative price or raising exception
    class BrokenNegativeStrategy:
        def calculate_price(self, context: OrderContext) -> Decimal:
            return Decimal("-5.00")

    class RaisingStrategy:
        def calculate_price(self, context: OrderContext) -> Decimal:
            raise RuntimeError("upstream pricing rule crashed")

    try:
        engine.compute_total(peak_vip, strategy_override=BrokenNegativeStrategy())
        raise AssertionError("negative strategy output should be rejected")
    except InvalidPriceError:
        pass

    try:
        engine.compute_total(peak_vip, strategy_override=RaisingStrategy())
        raise AssertionError("strategy exception should propagate")
    except RuntimeError:
        pass
    # Engine's default strategy remains intact after a failing override
    assert engine.compute_total(peak_vip) == ("VIPDiscountStrategy", Decimal("80.00"))

    # 5. Edge case: per-request override isolates concurrent callers sharing one engine
    results: dict[str, Decimal] = {}
    res_lock = threading.Lock()

    def run_caller(label: str, strat: PricingStrategy) -> None:
        _, total = engine.compute_total(peak_vip, strategy_override=strat)
        with res_lock:
            results[label] = total

    t1 = threading.Thread(target=run_caller, args=("surge", SurgePricingStrategy(Decimal("2.00"))))
    t2 = threading.Thread(target=run_caller, args=("vip", VIPDiscountStrategy(Decimal("0.25"))))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert results == {"surge": Decimal("200.00"), "vip": Decimal("75.00")}

    print("Strategy pattern verified!")
