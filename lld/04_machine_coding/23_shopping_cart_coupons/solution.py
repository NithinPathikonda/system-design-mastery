"""
Shopping Cart & Coupon Engine - SDE-III Machine Coding Solution

Highlights:
- Integer minor-unit pricing throughout (zero floating-point currency math).
- Composable CouponRule engine (FlatOff, Percentage with cap, BuyXGetY, NthItemPercent)
  applied in deterministic priority order (ITEM -> CATEGORY -> CART) and floored at 0.
- Custom CouponRule evaluation runs strictly outside the service lock on immutable snapshots.
- Atomic coupon expiry, global budget, and per-user usage enforcement at checkout().
- Idempotent checkout with PaymentOutcomeUnknownError handling on gateway timeouts and
  reconcile_checkout(), plus lock-free, fault-isolated checkout listeners.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class CartError(Exception):
    """Base error for shopping cart and coupon engine."""


class InvalidInputError(CartError):
    """Raised on invalid SKU, price, quantity, or coupon configuration."""


class ProductNotFoundError(CartError):
    """Raised when a product SKU is not in the catalog."""


class CouponNotFoundError(CartError):
    """Raised when a coupon code is unknown."""


class CouponExpiredError(CartError):
    """Raised when applying or redeeming an expired coupon."""


class CouponExhaustedError(CartError):
    """Raised when a coupon's global or per-user usage limit is reached."""


class CouponStackingError(CartError):
    """Raised when combining incompatible non-stackable coupons."""


class CouponInapplicableError(CartError):
    """Raised when a coupon's minimum subtotal or applicability conditions are not met."""


class EmptyCartError(CartError):
    """Raised when checking out an empty cart."""


class IdempotencyConflictError(CartError):
    """Raised when an idempotency_key is reused with different cart contents/coupons."""


class PaymentDeclinedError(CartError):
    """Raised when payment is definitively declined."""


class PaymentOutcomeUnknownError(CartError):
    """Raised when payment timed out/errored; coupon reservations stay held until reconciled."""


class InvalidStateError(CartError):
    """Raised when reconciling an order that is not pending reconciliation."""


# ---------------------------------------------------------------------------
# Models & Coupon Rule Protocol
# ---------------------------------------------------------------------------


class CouponTier(IntEnum):
    ITEM = 1
    CATEGORY = 2
    CART = 3


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    price_minor: int

    def __post_init__(self) -> None:
        if not self.sku or not self.name or not self.category:
            raise InvalidInputError("sku, name, and category must be non-empty")
        if isinstance(self.price_minor, bool) or self.price_minor <= 0:
            raise InvalidInputError("price_minor must be a positive integer")


@dataclass(frozen=True)
class CartLine:
    product: Product
    quantity: int

    @property
    def line_total_minor(self) -> int:
        return self.product.price_minor * self.quantity


@dataclass(frozen=True)
class PricingContext:
    user_id: str
    lines: tuple[CartLine, ...]
    original_subtotal_minor: int
    running_total_minor: int


class CouponRule(Protocol):
    @property
    def tier(self) -> CouponTier: ...

    def compute_discount_minor(self, ctx: PricingContext) -> int: ...


@dataclass(frozen=True)
class FlatOffRule:
    amount_minor: int
    min_subtotal_minor: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.amount_minor, bool) or self.amount_minor <= 0:
            raise InvalidInputError("amount_minor must be > 0")
        if isinstance(self.min_subtotal_minor, bool) or self.min_subtotal_minor < 0:
            raise InvalidInputError("min_subtotal_minor must be >= 0")

    @property
    def tier(self) -> CouponTier:
        return CouponTier.CART

    def compute_discount_minor(self, ctx: PricingContext) -> int:
        if ctx.original_subtotal_minor < self.min_subtotal_minor:
            raise CouponInapplicableError(
                f"subtotal {ctx.original_subtotal_minor} is below minimum {self.min_subtotal_minor}"
            )
        return min(self.amount_minor, ctx.running_total_minor)


@dataclass(frozen=True)
class PercentageRule:
    percent: int  # 1..100
    category: str | None = None
    max_discount_minor: int | None = None
    min_subtotal_minor: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.percent, bool) or not (1 <= self.percent <= 100):
            raise InvalidInputError("percent must be an integer between 1 and 100")
        if self.max_discount_minor is not None and (
            isinstance(self.max_discount_minor, bool) or self.max_discount_minor <= 0
        ):
            raise InvalidInputError("max_discount_minor must be > 0")

    @property
    def tier(self) -> CouponTier:
        return CouponTier.CATEGORY if self.category is not None else CouponTier.CART

    def compute_discount_minor(self, ctx: PricingContext) -> int:
        if ctx.original_subtotal_minor < self.min_subtotal_minor:
            raise CouponInapplicableError(
                f"subtotal {ctx.original_subtotal_minor} is below minimum {self.min_subtotal_minor}"
            )
        if self.category is None:
            eligible = ctx.running_total_minor
        else:
            eligible = sum(
                line.line_total_minor
                for line in ctx.lines
                if line.product.category == self.category
            )
            if eligible == 0:
                raise CouponInapplicableError(f"no items in category '{self.category}'")
        raw = (eligible * self.percent) // 100
        if self.max_discount_minor is not None:
            raw = min(raw, self.max_discount_minor)
        return min(raw, ctx.running_total_minor)


@dataclass(frozen=True)
class BuyXGetYRule:
    sku: str
    buy_qty: int
    free_qty: int

    def __post_init__(self) -> None:
        if not self.sku or self.buy_qty <= 0 or self.free_qty <= 0:
            raise InvalidInputError("sku, buy_qty, and free_qty must be valid positive values")

    @property
    def tier(self) -> CouponTier:
        return CouponTier.ITEM

    def compute_discount_minor(self, ctx: PricingContext) -> int:
        for line in ctx.lines:
            if line.product.sku == self.sku:
                group = self.buy_qty + self.free_qty
                full_groups = line.quantity // group
                remainder = line.quantity % group
                free_units = full_groups * self.free_qty + max(0, remainder - self.buy_qty)
                if free_units == 0:
                    raise CouponInapplicableError(
                        f"need > {self.buy_qty} of '{self.sku}' to qualify"
                    )
                return min(free_units * line.product.price_minor, ctx.running_total_minor)
        raise CouponInapplicableError(f"SKU '{self.sku}' not in cart")


@dataclass(frozen=True)
class NthItemPercentRule:
    """Apply `percent` off every n-th cheapest unit in `category` (e.g. 50% off every 2nd)."""
    category: str
    n: int
    percent: int

    def __post_init__(self) -> None:
        if not self.category or self.n < 2 or not (1 <= self.percent <= 100):
            raise InvalidInputError("invalid NthItemPercentRule parameters")

    @property
    def tier(self) -> CouponTier:
        return CouponTier.CATEGORY

    def compute_discount_minor(self, ctx: PricingContext) -> int:
        unit_prices: list[int] = []
        for line in ctx.lines:
            if line.product.category == self.category:
                unit_prices.extend([line.product.price_minor] * line.quantity)
        if len(unit_prices) < self.n:
            raise CouponInapplicableError(
                f"need at least {self.n} items in category '{self.category}'"
            )
        unit_prices.sort()
        discounted_units = len(unit_prices) // self.n
        raw = sum((p * self.percent) // 100 for p in unit_prices[:discounted_units])
        return min(raw, ctx.running_total_minor)


@dataclass(frozen=True)
class CouponSpec:
    code: str
    rule: CouponRule
    stackable: bool = True
    expires_at: float | None = None
    max_total_uses: int | None = None
    max_uses_per_user: int | None = None

    def __post_init__(self) -> None:
        if not self.code:
            raise InvalidInputError("coupon code must be non-empty")
        if self.max_total_uses is not None and self.max_total_uses <= 0:
            raise InvalidInputError("max_total_uses must be > 0")
        if self.max_uses_per_user is not None and self.max_uses_per_user <= 0:
            raise InvalidInputError("max_uses_per_user must be > 0")


@dataclass(frozen=True)
class AppliedDiscount:
    code: str
    discount_minor: int


@dataclass(frozen=True)
class PriceBreakdown:
    lines: tuple[CartLine, ...]
    subtotal_minor: int
    discounts: tuple[AppliedDiscount, ...]
    total_discount_minor: int
    final_total_minor: int


@dataclass(frozen=True)
class OrderReceipt:
    order_id: str
    user_id: str
    breakdown: PriceBreakdown
    payment_tx_id: str | None


@dataclass(frozen=True)
class ChargeResult:
    ok: bool
    tx_id: str | None = None
    reason: str = ""


class PaymentGateway(Protocol):
    def charge(self, order_id: str, user_id: str, amount_minor: int) -> ChargeResult: ...


CheckoutListener = Callable[[OrderReceipt], None]
ListenerErrorHook = Callable[[CheckoutListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State
# ---------------------------------------------------------------------------


@dataclass
class _CouponState:
    spec: CouponSpec
    total_uses: int = 0
    uses_by_user: dict[str, int] = field(default_factory=dict)


@dataclass
class _UserCart:
    items: dict[str, int] = field(default_factory=dict)  # sku -> qty
    coupons: set[str] = field(default_factory=set)
    version: int = 0


@dataclass
class _PendingCheckout:
    order_id: str
    user_id: str
    breakdown: PriceBreakdown
    reserved_coupons: tuple[str, ...]
    idempotency_key: str | None
    items: dict[str, int]
    coupons: set[str]


@dataclass
class _IdemEntry:
    user_id: str
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    order_id: str
    receipt: OrderReceipt | None = None


# ---------------------------------------------------------------------------
# Shopping Cart & Coupon Service
# ---------------------------------------------------------------------------


class ShoppingCartService:
    def __init__(
        self,
        payment_gateway: PaymentGateway,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._payment = payment_gateway
        self._clock = clock
        self._on_listener_error = on_listener_error
        self._catalog: dict[str, Product] = {}
        self._coupons: dict[str, _CouponState] = {}
        self._carts: dict[str, _UserCart] = {}
        self._idem: dict[str, _IdemEntry] = {}
        self._pending: dict[str, _PendingCheckout] = {}
        self._listeners: list[CheckoutListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_product(self, product: Product) -> None:
        with self._lock:
            self._catalog[product.sku] = product

    def register_coupon(self, spec: CouponSpec) -> None:
        with self._lock:
            if spec.code in self._coupons:
                raise InvalidInputError(f"coupon '{spec.code}' already exists")
            self._coupons[spec.code] = _CouponState(spec=spec)

    def add_listener(self, listener: CheckoutListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def coupon_uses(self, code: str) -> int:
        with self._lock:
            st = self._coupons.get(code)
            if st is None:
                raise CouponNotFoundError(f"coupon '{code}' not found")
            return st.total_uses

    def _get_cart_locked(self, user_id: str) -> _UserCart:
        if not user_id:
            raise InvalidInputError("user_id must be non-empty")
        return self._carts.setdefault(user_id, _UserCart())

    def add_item(self, user_id: str, sku: str, quantity: int = 1) -> None:
        if isinstance(quantity, bool) or quantity <= 0:
            raise InvalidInputError("quantity must be a positive integer")
        with self._lock:
            if sku not in self._catalog:
                raise ProductNotFoundError(f"SKU '{sku}' not found")
            cart = self._get_cart_locked(user_id)
            cart.items[sku] = cart.items.get(sku, 0) + quantity
            cart.version += 1

    def update_quantity(self, user_id: str, sku: str, quantity: int) -> None:
        if isinstance(quantity, bool) or quantity < 0:
            raise InvalidInputError("quantity must be >= 0")
        with self._lock:
            if sku not in self._catalog:
                raise ProductNotFoundError(f"SKU '{sku}' not found")
            cart = self._get_cart_locked(user_id)
            if quantity == 0:
                cart.items.pop(sku, None)
            else:
                cart.items[sku] = quantity
            cart.version += 1

    def remove_item(self, user_id: str, sku: str) -> None:
        self.update_quantity(user_id, sku, 0)

    def apply_coupon(self, user_id: str, code: str) -> None:
        with self._lock:
            st = self._coupons.get(code)
            if st is None:
                raise CouponNotFoundError(f"coupon '{code}' not found")
            self._check_coupon_eligible_locked(st, user_id)
            cart = self._get_cart_locked(user_id)
            if code in cart.coupons:
                return
            if not st.spec.stackable and cart.coupons:
                raise CouponStackingError(f"coupon '{code}' cannot be stacked with existing coupons")
            for existing_code in cart.coupons:
                if not self._coupons[existing_code].spec.stackable:
                    raise CouponStackingError(
                        f"existing coupon '{existing_code}' is non-stackable"
                    )
            cart.coupons.add(code)
            cart.version += 1

    def remove_coupon(self, user_id: str, code: str) -> None:
        with self._lock:
            cart = self._get_cart_locked(user_id)
            if code in cart.coupons:
                cart.coupons.remove(code)
                cart.version += 1

    def _check_coupon_eligible_locked(self, st: _CouponState, user_id: str) -> None:
        if st.spec.expires_at is not None and self._clock() >= st.spec.expires_at:
            raise CouponExpiredError(f"coupon '{st.spec.code}' has expired")
        if st.spec.max_total_uses is not None and st.total_uses >= st.spec.max_total_uses:
            raise CouponExhaustedError(f"coupon '{st.spec.code}' reached max total uses")
        if st.spec.max_uses_per_user is not None:
            if st.uses_by_user.get(user_id, 0) >= st.spec.max_uses_per_user:
                raise CouponExhaustedError(f"user '{user_id}' exhausted coupon '{st.spec.code}'")

    def _snapshot_for_pricing_locked(
        self, user_id: str
    ) -> tuple[tuple[CartLine, ...], tuple[CouponSpec, ...], int]:
        cart = self._get_cart_locked(user_id)
        lines = tuple(
            CartLine(self._catalog[sku], qty)
            for sku, qty in sorted(cart.items.items())
        )
        specs = tuple(
            sorted(
                (self._coupons[c].spec for c in cart.coupons),
                key=lambda s: (int(s.rule.tier), s.code),
            )
        )
        return lines, specs, cart.version

    @staticmethod
    def _evaluate_pricing(
        user_id: str,
        lines: tuple[CartLine, ...],
        specs: tuple[CouponSpec, ...],
    ) -> PriceBreakdown:
        """Pure pricing calculation; runs strictly outside self._lock."""
        subtotal = sum(line.line_total_minor for line in lines)
        running = subtotal
        applied: list[AppliedDiscount] = []
        for spec in specs:
            ctx = PricingContext(
                user_id=user_id,
                lines=lines,
                original_subtotal_minor=subtotal,
                running_total_minor=running,
            )
            disc = spec.rule.compute_discount_minor(ctx)
            if isinstance(disc, bool) or disc < 0:
                raise InvalidInputError(f"coupon '{spec.code}' returned negative discount {disc}")
            disc = min(disc, running)
            running -= disc
            applied.append(AppliedDiscount(spec.code, disc))
        total_disc = subtotal - running
        return PriceBreakdown(
            lines=lines,
            subtotal_minor=subtotal,
            discounts=tuple(applied),
            total_discount_minor=total_disc,
            final_total_minor=running,
        )

    def quote(self, user_id: str) -> PriceBreakdown:
        """Snapshot cart and coupons under lock, evaluate rules lock-free."""
        with self._lock:
            lines, specs, _ = self._snapshot_for_pricing_locked(user_id)
            for spec in specs:
                self._check_coupon_eligible_locked(self._coupons[spec.code], user_id)
        return self._evaluate_pricing(user_id, lines, specs)

    def _notify(self, receipt: OrderReceipt, listeners: list[CheckoutListener]) -> None:
        for listener in listeners:
            try:
                listener(receipt)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def _release_coupons_locked(self, codes: tuple[str, ...], user_id: str) -> None:
        for code in codes:
            st = self._coupons[code]
            st.total_uses = max(0, st.total_uses - 1)
            prev = st.uses_by_user.get(user_id, 0)
            if prev <= 1:
                st.uses_by_user.pop(user_id, None)
            else:
                st.uses_by_user[user_id] = prev - 1


    def _restore_cart_locked(self, user_id: str, items: dict[str, int], coupons: set[str]) -> None:
        """Payment did not happen: put the order's items back, keeping newer additions."""
        cart = self._get_cart_locked(user_id)
        for sku, quantity in items.items():
            cart.items[sku] = cart.items.get(sku, 0) + quantity
        for code in coupons:
            stackable = self._coupons[code].spec.stackable
            others = all(self._coupons[c].spec.stackable for c in cart.coupons)
            if not cart.coupons or (stackable and others):
                cart.coupons.add(code)
        cart.version += 1

    def _check_idem_locked(
        self,
        idempotency_key: str,
        user_id: str,
        lines: tuple[CartLine, ...],
        fingerprint: tuple[object, ...],
    ) -> OrderReceipt | None:
        seen = self._idem.get(idempotency_key)
        if seen is None:
            return None
        if seen.user_id != user_id:
            raise IdempotencyConflictError(
                f"idempotency_key '{idempotency_key}' belongs to a different user"
            )
        if seen.status != "COMPLETED" and not lines:
            raise PaymentOutcomeUnknownError(
                f"checkout '{seen.order_id}' is {seen.status}; reconcile before retrying"
            )
        if seen.status == "COMPLETED" and seen.receipt is not None:
            # After a successful checkout the cart is cleared; an empty-cart retry from the
            # same user with the same key is a genuine network retry and returns the receipt.
            if not lines or seen.fingerprint == fingerprint:
                return seen.receipt
            raise IdempotencyConflictError(
                f"idempotency_key '{idempotency_key}' reused with different cart contents"
            )
        if seen.fingerprint != fingerprint:
            raise IdempotencyConflictError(
                f"idempotency_key '{idempotency_key}' reused with different cart contents"
            )
        raise PaymentOutcomeUnknownError(
            f"checkout '{seen.order_id}' is {seen.status}; reconcile before retrying"
        )

    def checkout(self, user_id: str, idempotency_key: str | None = None) -> OrderReceipt:
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        # Loop so user-supplied CouponRules run lock-free and version changes are caught cleanly.
        while True:
            with self._lock:
                lines, specs, snap_version = self._snapshot_for_pricing_locked(user_id)
                fingerprint: tuple[object, ...] = (
                    user_id,
                    tuple((line.product.sku, line.quantity) for line in lines),
                    tuple(s.code for s in specs),
                )
                if idempotency_key is not None:
                    existing = self._check_idem_locked(idempotency_key, user_id, lines, fingerprint)
                    if existing is not None:
                        return existing
                if not lines:
                    raise EmptyCartError("cannot checkout an empty cart")

            # Evaluate coupon rules strictly outside self._lock
            breakdown = self._evaluate_pricing(user_id, lines, specs)

            # Re-acquire lock: verify cart version, validate & atomically reserve coupon budgets
            with self._lock:
                if idempotency_key is not None:
                    existing = self._check_idem_locked(idempotency_key, user_id, lines, fingerprint)
                    if existing is not None:
                        return existing
                cart = self._get_cart_locked(user_id)
                if cart.version != snap_version:
                    continue  # cart mutated while pricing; recompute cleanly

                # Validate ALL coupons before reserving any (all-or-nothing)
                for spec in specs:
                    self._check_coupon_eligible_locked(self._coupons[spec.code], user_id)
                for spec in specs:
                    st = self._coupons[spec.code]
                    st.total_uses += 1
                    st.uses_by_user[user_id] = st.uses_by_user.get(user_id, 0) + 1

                order_id = f"chk-{next(self._seq)}"
                # The order now owns these items, so they cannot be bought twice.
                taken_items = dict(cart.items)
                taken_coupons = set(cart.coupons)
                cart.items.clear()
                cart.coupons.clear()
                cart.version += 1
                reserved_codes = tuple(s.code for s in specs)
                if idempotency_key is not None:
                    self._idem[idempotency_key] = _IdemEntry(
                        user_id, fingerprint, "IN_PROGRESS", order_id
                    )
                break

        # Charge payment gateway strictly outside self._lock (skip gateway if final total == 0)
        tx_id: str | None = None
        if breakdown.final_total_minor > 0:
            try:
                pay_res = self._payment.charge(order_id, user_id, breakdown.final_total_minor)
            except Exception as exc:
                # Ambiguous timeout/error: keep coupons reserved & mark idempotency UNKNOWN,
                # while keeping the user's cart unlocked for future orders.
                with self._lock:
                    self._pending[order_id] = _PendingCheckout(order_id, user_id, breakdown, reserved_codes, idempotency_key, taken_items, taken_coupons)
                    if idempotency_key is not None and idempotency_key in self._idem:
                        self._idem[idempotency_key].status = "UNKNOWN"
                raise PaymentOutcomeUnknownError(
                    f"checkout '{order_id}' payment outcome unknown; coupons remain reserved"
                ) from exc

            if not pay_res.ok:
                with self._lock:
                    self._release_coupons_locked(reserved_codes, user_id)
                    self._restore_cart_locked(user_id, taken_items, taken_coupons)
                    if idempotency_key is not None and idempotency_key in self._idem:
                        del self._idem[idempotency_key]
                raise PaymentDeclinedError(pay_res.reason or "payment declined")

            if not pay_res.tx_id:
                with self._lock:
                    self._pending[order_id] = _PendingCheckout(order_id, user_id, breakdown, reserved_codes, idempotency_key, taken_items, taken_coupons)
                    if idempotency_key is not None and idempotency_key in self._idem:
                        self._idem[idempotency_key].status = "UNKNOWN"
                raise PaymentOutcomeUnknownError(
                    f"malformed payment response (missing tx_id) for checkout '{order_id}'"
                )
            tx_id = pay_res.tx_id

        receipt = OrderReceipt(order_id, user_id, breakdown, tx_id)
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._idem:
                self._idem[idempotency_key].status = "COMPLETED"
                self._idem[idempotency_key].receipt = receipt
            listeners = list(self._listeners)

        self._notify(receipt, listeners)
        return receipt

    def reconcile_checkout(
        self,
        order_id: str,
        actually_paid: bool,
        tx_id: str | None = None,
    ) -> OrderReceipt | None:
        with self._lock:
            pending = self._pending.pop(order_id, None)
            if pending is None:
                raise InvalidStateError(f"checkout '{order_id}' is not pending reconciliation")
            if not actually_paid:
                self._release_coupons_locked(pending.reserved_coupons, pending.user_id)
                self._restore_cart_locked(pending.user_id, pending.items, pending.coupons)
                if pending.idempotency_key is not None and pending.idempotency_key in self._idem:
                    del self._idem[pending.idempotency_key]
                return None
            if not tx_id:
                self._pending[order_id] = pending  # put back before raising
                raise InvalidInputError("tx_id required when actually_paid=True")
            receipt = OrderReceipt(order_id, pending.user_id, pending.breakdown, tx_id)
            if pending.idempotency_key is not None and pending.idempotency_key in self._idem:
                self._idem[pending.idempotency_key].status = "COMPLETED"
                self._idem[pending.idempotency_key].receipt = receipt
            listeners = list(self._listeners)

        self._notify(receipt, listeners)
        return receipt


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Gateway:
        def __init__(self) -> None:
            self.calls = 0
            self.during: Callable[[], None] | None = None

        def charge(self, order_id: str, user_id: str, amount_minor: int) -> ChargeResult:
            self.calls += 1
            if self.during is not None:
                self.during()
            return ChargeResult(ok=True, tx_id=f"t{self.calls}")

    gateway = Gateway()
    cart = ShoppingCartService(gateway)
    cart.add_product(Product("a", "A", "x", 100))
    cart.add_item("u", "a")

    def while_paying() -> None:
        gateway.during = None
        try:
            cart.checkout("u")
            raise AssertionError("same items must not be charged twice")
        except EmptyCartError:
            pass
        cart.add_item("u", "a")

    gateway.during = while_paying
    cart.checkout("u")
    assert gateway.calls == 1
    assert cart.quote("u").subtotal_minor == 100  # only the item added later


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

    class FakeGateway:
        def __init__(self, svc_ref: list[ShoppingCartService]) -> None:
            self.mode = "ok"
            self.charges: list[tuple[str, int]] = []
            self.last_order_id: str | None = None
            self._svc_ref = svc_ref
            self._seq = itertools.count(1)

        def charge(self, order_id: str, user_id: str, amount_minor: int) -> ChargeResult:
            del user_id
            if self._svc_ref:
                assert not _is_held_here(self._svc_ref[0]._lock), "payment gateway must run outside lock"
            self.last_order_id = order_id
            if self.mode == "timeout":
                raise TimeoutError("gateway timed out")
            if self.mode == "decline":
                return ChargeResult(ok=False, reason="declined")
            self.charges.append((order_id, amount_minor))
            return ChargeResult(ok=True, tx_id=f"pay-{next(self._seq)}")

    now = [0.0]
    svc_ref: list[ShoppingCartService] = []
    gw = FakeGateway(svc_ref)
    listener_errors: list[Exception] = []
    receipts: list[OrderReceipt] = []
    svc = ShoppingCartService(
        gw,
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    svc_ref.append(svc)

    def broken_analytics(_r: OrderReceipt) -> None:
        assert not _is_held_here(svc._lock), "listener must run outside lock"
        raise RuntimeError("analytics pipeline down")

    svc.add_listener(broken_analytics)
    svc.add_listener(lambda r: receipts.append(r))

    svc.add_product(Product("phone", "Phone", "electronics", 50_000))
    svc.add_product(Product("cable", "USB-C Cable", "electronics", 1_000))
    svc.add_product(Product("book", "DDIA", "books", 4_000))

    svc.register_coupon(CouponSpec("B2G1", BuyXGetYRule("cable", buy_qty=2, free_qty=1), stackable=True))
    svc.register_coupon(
        CouponSpec("ELEC10", PercentageRule(10, category="electronics", max_discount_minor=6_000), stackable=True)
    )
    svc.register_coupon(CouponSpec("FLAT500", FlatOffRule(500, min_subtotal_minor=10_000), stackable=True))
    svc.register_coupon(CouponSpec("VIP50", PercentageRule(50), stackable=False, expires_at=100.0))
    svc.register_coupon(CouponSpec("FLASH5", FlatOffRule(1_000), max_total_uses=5, max_uses_per_user=1))

    print("=== 1. Deterministic stacking order (ITEM -> CATEGORY -> CART) & exclusive rule ===")
    svc.add_item("u1", "phone", 1)   # 50,000
    svc.add_item("u1", "cable", 3)   # 3,000 -> B2G1 takes 1,000 off
    # Apply in reverse order; result must still follow ITEM -> CATEGORY -> CART
    svc.apply_coupon("u1", "FLAT500")
    svc.apply_coupon("u1", "ELEC10")
    svc.apply_coupon("u1", "B2G1")
    rejects(CouponStackingError, lambda: svc.apply_coupon("u1", "VIP50"))

    q = svc.quote("u1")
    # Subtotal = 53,000; B2G1 = 1,000 (running 52,000); ELEC10 = 10% of 53,000 = 5,300 (running 46,700);
    # FLAT500 = 500 (final 46,200)
    assert q.subtotal_minor == 53_000
    assert [d.code for d in q.discounts] == ["B2G1", "ELEC10", "FLAT500"]
    assert q.final_total_minor == 46_200

    print("=== 2. Idempotent checkout (immediate retry on cleared cart), listener isolation, & mismatch ===")
    rec1 = svc.checkout("u1", idempotency_key="chk-u1")
    assert rec1.breakdown.final_total_minor == 46_200
    assert len(gw.charges) == 1 and len(listener_errors) == 1 and len(receipts) == 1
    # Immediate network retry after cart was cleared returns original receipt without charging again
    assert svc.checkout("u1", idempotency_key="chk-u1") == rec1
    assert len(gw.charges) == 1
    assert svc.coupon_uses("B2G1") == 1
    # Another user reusing u1's key or u1 reusing key with a different cart is rejected
    rejects(IdempotencyConflictError, lambda: svc.checkout("u2", idempotency_key="chk-u1"))
    svc.add_item("u1", "book", 1)
    rejects(IdempotencyConflictError, lambda: svc.checkout("u1", idempotency_key="chk-u1"))

    # Verify NthItemPercentRule (50% off every 2nd cheapest book)
    svc.register_coupon(CouponSpec("BOOK2ND50", NthItemPercentRule("books", n=2, percent=50)))
    svc.add_item("u1", "book", 2)  # total 3 books @ 4,000 -> 1 book gets 50% off (2,000)
    svc.apply_coupon("u1", "BOOK2ND50")
    assert svc.quote("u1").final_total_minor == 10_000

    print("=== 3. Expiry at checkout & payment timeout holds coupon until reconciled ===")
    svc.add_item("u2", "book", 1)
    svc.apply_coupon("u2", "VIP50")
    now[0] = 100.0  # VIP50 expires before checkout
    rejects(CouponExpiredError, lambda: svc.checkout("u2"))
    svc.remove_coupon("u2", "VIP50")

    svc.apply_coupon("u2", "FLASH5")
    gw.mode = "timeout"
    rejects(PaymentOutcomeUnknownError, lambda: svc.checkout("u2", idempotency_key="chk-u2"))
    timed_out_id = gw.last_order_id
    assert timed_out_id is not None
    assert svc.coupon_uses("FLASH5") == 1  # held while payment is UNKNOWN
    rejects(PaymentOutcomeUnknownError, lambda: svc.checkout("u2", idempotency_key="chk-u2"))
    # Reconcile as NOT paid -> releases held FLASH5 redemption cleanly
    assert svc.reconcile_checkout(timed_out_id, actually_paid=False) is None
    assert svc.coupon_uses("FLASH5") == 0
    gw.mode = "ok"

    print("=== 4. Custom CouponRule runs strictly outside lock; rule failure leaves cart healthy ===")
    class CheckingRule:
        @property
        def tier(self) -> CouponTier:
            return CouponTier.CART

        def compute_discount_minor(self, ctx: PricingContext) -> int:
            assert not _is_held_here(svc._lock), "custom CouponRule must run outside service lock"
            return min(200, ctx.running_total_minor)

    svc.register_coupon(CouponSpec("CUSTOM200", CheckingRule()))
    svc.remove_coupon("u2", "FLASH5")
    svc.apply_coupon("u2", "CUSTOM200")
    assert svc.quote("u2").final_total_minor == 3_800

    print("=== 5. Concurrency: 25 users race on FLASH5 (max_total_uses=5); exactly 5 succeed ===")
    for i in range(25):
        uid = f"racer-{i}"
        svc.add_item(uid, "book", 1)
        svc.apply_coupon(uid, "FLASH5")

    barrier = threading.Barrier(25)
    winners: list[OrderReceipt] = []
    w_lock = threading.Lock()

    def race_checkout(i: int) -> None:
        barrier.wait()
        try:
            r = svc.checkout(f"racer-{i}", idempotency_key=f"race-{i}")
            with w_lock:
                winners.append(r)
        except CouponExhaustedError:
            pass

    threads = [threading.Thread(target=race_checkout, args=(i,)) for i in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 5 and svc.coupon_uses("FLASH5") == 5

    print("Shopping Cart & Coupon Engine verified!")
    _check_review_fixes()
