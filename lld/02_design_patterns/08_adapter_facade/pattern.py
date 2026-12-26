"""
Adapter & Facade Patterns (Structural) - SDE-III Implementation

1. Adapter: Converts an incompatible third-party legacy payment SDK (interface,
   currency representation, and vendor-specific exceptions) into our clean
   internal PaymentGateway Protocol using integer minor units (cents).
2. Facade: Exposes a single checkout API (`place_order`) over Inventory,
   Payment, and Shipping subsystems—including rollback/compensation if a later
   step fails so stock and funds are never silently leaked.
"""

from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import threading
from typing import Tuple, Dict, Optional, Protocol


class CommerceError(Exception):
    """Base error for checkout and payment operations."""


class InvalidCheckoutInputError(CommerceError):
    """Raised when order inputs are invalid."""


class PaymentGatewayError(CommerceError):
    """Domain error wrapping vendor-specific payment SDK failures."""


class CheckoutError(CommerceError):
    """Raised when checkout fails (after compensating prior steps)."""


# ==============================================================================
# 1. ADAPTER PATTERN
# ==============================================================================

class PaymentOutcomeUnknownError(CheckoutError):
    """The charge may or may not have happened. Reconcile before doing anything."""


@dataclass(frozen=True)
class PaymentResult:
    ok: bool
    tx_id: Optional[str] = None
    reason: str = ""


class TargetPaymentGateway(Protocol):
    """Internal standardized payment interface using integer cents."""

    def charge(self, user_id: str, amount_cents: int, idempotency_key: str) -> PaymentResult: ...
    def refund(self, tx_id: str) -> bool: ...


class LegacyVendorSdkError(Exception):
    """Third-party SDK-specific exception that must not leak into domain code."""


class LegacyPaymentVendorSdk:
    """Incompatible third-party legacy SDK using formatted dollar strings and custom errors."""

    def __init__(self, *, fail_mode: Optional[str] = None) -> None:
        self.fail_mode = fail_mode  # None, "decline", "network_error", "malformed"
        self.charges: Dict[str, str] = {}
        self.refunds: list[str] = []
        self._seq = 0
        self._lock = threading.Lock()

    def make_transaction(
        self, customer_token: str, amount_str: str, currency_code: str, ref_id: str
    ) -> dict[str, str]:
        if self.fail_mode == "network_error":
            raise LegacyVendorSdkError("vendor socket reset")
        if self.fail_mode == "decline":
            return {"status": "DECLINED", "error": "insufficient_funds"}
        if self.fail_mode == "malformed":
            return {"status": "SUCCESS"}  # missing tx_id
        with self._lock:
            self._seq += 1
            tx_id = f"legacy_tx_{self._seq}"
            self.charges[tx_id] = f"{customer_token}:{amount_str}:{currency_code}:{ref_id}"
        return {"status": "SUCCESS", "tx_id": tx_id}

    def reverse_transaction(self, tx_id: str) -> dict[str, str]:
        with self._lock:
            if tx_id not in self.charges:
                raise LegacyVendorSdkError(f"unknown tx_id {tx_id}")
            self.refunds.append(tx_id)
        return {"status": "REFUNDED"}


class LegacyPaymentAdapter:
    """
    Adapter bridging TargetPaymentGateway to LegacyPaymentVendorSdk.
    Translates integer cents via Decimal (no binary float drift) and converts
    LegacyVendorSdkError into our internal PaymentGatewayError.
    """

    def __init__(self, vendor_sdk: LegacyPaymentVendorSdk, currency: str = "USD") -> None:
        self._sdk = vendor_sdk
        self._currency = currency

    def charge(self, user_id: str, amount_cents: int, idempotency_key: str) -> PaymentResult:
        if isinstance(amount_cents, bool) or amount_cents <= 0:
            raise InvalidCheckoutInputError(f"amount_cents must be > 0, got {amount_cents!r}")
        amount_str = f"{(Decimal(amount_cents) / Decimal(100)):.2f}"
        try:
            response = self._sdk.make_transaction(
                customer_token=f"tok_{user_id}",
                amount_str=amount_str,
                currency_code=self._currency,
                ref_id=idempotency_key,
            )
        except LegacyVendorSdkError as exc:
            raise PaymentGatewayError(f"payment provider error: {exc}") from exc

        if response.get("status") == "SUCCESS":
            tx_id = response.get("tx_id")
            if not tx_id:
                raise PaymentGatewayError("vendor reported SUCCESS without tx_id")
            return PaymentResult(ok=True, tx_id=tx_id)
        return PaymentResult(ok=False, reason=response.get("error", "declined"))

    def refund(self, tx_id: str) -> bool:
        try:
            response = self._sdk.reverse_transaction(tx_id)
        except LegacyVendorSdkError as exc:
            raise PaymentGatewayError(f"refund failed for {tx_id}: {exc}") from exc
        return response.get("status") == "REFUNDED"


# ==============================================================================
# 2. FACADE PATTERN
# ==============================================================================

class InventoryService:
    def __init__(self, stock: Dict[str, int]) -> None:
        self._stock = dict(stock)
        self._lock = threading.Lock()

    def available(self, item_id: str) -> int:
        with self._lock:
            return self._stock.get(item_id, 0)

    def reserve_stock(self, item_id: str, quantity: int) -> bool:
        with self._lock:
            if self._stock.get(item_id, 0) < quantity:
                return False
            self._stock[item_id] -= quantity
            return True

    def release_stock(self, item_id: str, quantity: int) -> None:
        with self._lock:
            self._stock[item_id] = self._stock.get(item_id, 0) + quantity


class ShippingService:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.scheduled: list[tuple[str, str]] = []

    def schedule_pickup(self, item_id: str, destination: str) -> str:
        if self.should_fail:
            raise RuntimeError("courier API unreachable")
        self.scheduled.append((item_id, destination))
        return f"TRACK-{len(self.scheduled)}"


@dataclass(frozen=True)
class OrderReceipt:
    order_id: str
    tx_id: str
    tracking_id: str
    total_cents: int


class ECommerceOrderFacade:
    """
    Facade exposing a clean `place_order` entry point over Inventory, Payment,
    and Shipping—compensating earlier steps if a later subsystem fails.
    """

    def __init__(
        self,
        payment_gateway: TargetPaymentGateway,
        inventory: InventoryService,
        shipping: ShippingService,
    ) -> None:
        self._payment = payment_gateway
        self._inventory = inventory
        self._shipping = shipping
        # order_id -> (details, receipt). receipt is None while running or unknown.
        self._orders: Dict[str, Tuple[tuple, Optional[OrderReceipt]]] = {}
        self._orders_lock = threading.Lock()

    def place_order(
        self,
        order_id: str,
        user_id: str,
        item_id: str,
        quantity: int,
        price_cents: int,
        address: str,
    ) -> OrderReceipt:
        if not order_id.strip() or not user_id.strip() or not item_id.strip() or not address.strip():
            raise InvalidCheckoutInputError("order_id, user_id, item_id, and address must be non-empty")
        if isinstance(quantity, bool) or quantity <= 0:
            raise InvalidCheckoutInputError("quantity must be > 0")
        if isinstance(price_cents, bool) or price_cents <= 0:
            raise InvalidCheckoutInputError("price_cents must be > 0")

        details = (user_id, item_id, quantity, price_cents, address)
        with self._orders_lock:
            seen = self._orders.get(order_id)
            if seen is not None:
                if seen[0] != details:
                    raise CheckoutError(f"order_id '{order_id}' reused with different details")
                if seen[1] is None:
                    raise CheckoutError(f"order '{order_id}' is in progress or awaiting reconciliation")
                return seen[1]  # a retry: same answer, no second charge
            self._orders[order_id] = (details, None)
        try:
            receipt = self._checkout(order_id, user_id, item_id, quantity, price_cents, address)
        except PaymentOutcomeUnknownError:
            raise  # keep the entry: charging again could double charge
        except Exception:
            with self._orders_lock:
                del self._orders[order_id]
            raise
        with self._orders_lock:
            self._orders[order_id] = (details, receipt)
        return receipt

    def _checkout(
        self,
        order_id: str,
        user_id: str,
        item_id: str,
        quantity: int,
        price_cents: int,
        address: str,
    ) -> OrderReceipt:
        total_cents = price_cents * quantity
        if not self._inventory.reserve_stock(item_id, quantity):
            raise CheckoutError(f"insufficient inventory for '{item_id}'")

        tx_id: Optional[str] = None
        try:
            payment = self._payment.charge(user_id, total_cents, idempotency_key=order_id)
            if not payment.ok or payment.tx_id is None:
                self._inventory.release_stock(item_id, quantity)
                raise CheckoutError(f"payment declined: {payment.reason}")
            tx_id = payment.tx_id
        except CheckoutError:
            raise
        except Exception as exc:
            # Timeout or garbled reply: do NOT restock or retry blindly.
            raise PaymentOutcomeUnknownError(
                f"payment outcome unknown, stock stays reserved: {exc}"
            ) from exc

        try:
            tracking_id = self._shipping.schedule_pickup(item_id, address)
        except Exception as exc:
            # Compensate both payment and inventory when shipping fails.
            self._inventory.release_stock(item_id, quantity)  # nothing shipped
            try:
                refunded = self._payment.refund(tx_id)
            except Exception:
                refunded = False
            if not refunded:
                raise PaymentOutcomeUnknownError(
                    f"shipping failed and refund of {tx_id} is still pending"
                ) from exc
            raise CheckoutError(f"shipping error (refunded & restocked): {exc}") from exc

        return OrderReceipt(order_id=order_id, tx_id=tx_id, tracking_id=tracking_id, total_cents=total_cents)


if __name__ == "__main__":
    # 1. Happy path: Adapter translates cents -> formatted USD string; Facade coordinates checkout
    sdk = LegacyPaymentVendorSdk()
    gateway = LegacyPaymentAdapter(sdk)
    inventory = InventoryService({"MacBookPro16": 2})
    shipping = ShippingService()
    facade = ECommerceOrderFacade(gateway, inventory, shipping)

    receipt = facade.place_order("ord-1", "usr_888", "MacBookPro16", 1, 249900, "100 Silicon Way, CA")
    assert receipt == OrderReceipt("ord-1", "legacy_tx_1", "TRACK-1", 249900)
    assert inventory.available("MacBookPro16") == 1
    assert "2499.00:USD:ord-1" in sdk.charges["legacy_tx_1"]

    # 2. Edge case: payment decline releases reserved inventory (no stock leak)
    sdk.fail_mode = "decline"
    try:
        facade.place_order("ord-2", "usr_888", "MacBookPro16", 1, 249900, "100 Silicon Way, CA")
        raise AssertionError("declined payment must raise CheckoutError")
    except CheckoutError as err:
        assert "declined" in str(err)
    assert inventory.available("MacBookPro16") == 1

    # 3. Edge case: vendor SDK exception is translated to PaymentGatewayError & stock is released
    sdk.fail_mode = "network_error"
    try:
        gateway.charge("usr_888", 100, "k1")
        raise AssertionError("vendor error must be wrapped in PaymentGatewayError")
    except PaymentGatewayError:
        pass
    try:
        facade.place_order("ord-3", "usr_888", "MacBookPro16", 1, 249900, "100 Silicon Way, CA")
        raise AssertionError("network failure must raise CheckoutError")
    except PaymentOutcomeUnknownError:
        pass
    assert inventory.available("MacBookPro16") == 0  # held until reconciled
    inventory.release_stock("MacBookPro16", 1)  # reconciliation: no charge found

    # 4. Edge case: malformed vendor payload (SUCCESS without tx_id) is rejected, never silently accepted
    sdk.fail_mode = "malformed"
    try:
        gateway.charge("usr_888", 100, "k2")
        raise AssertionError("malformed vendor SUCCESS without tx_id must fail")
    except PaymentGatewayError:
        pass

    # 5. Edge case: shipping failure after charge refunds payment AND releases stock
    sdk.fail_mode = None
    shipping.should_fail = True
    try:
        facade.place_order("ord-4", "usr_888", "MacBookPro16", 1, 249900, "100 Silicon Way, CA")
        raise AssertionError("shipping failure must raise CheckoutError")
    except CheckoutError:
        pass
    assert inventory.available("MacBookPro16") == 1
    assert sdk.refunds == ["legacy_tx_2"]

    # 6. Edge case: invalid inputs rejected before touching any subsystem
    for bad in (
        lambda: facade.place_order("ord-5", "u", "MacBookPro16", 0, 100, "addr"),
        lambda: facade.place_order("ord-5", "u", "MacBookPro16", True, 100, "addr"),
        lambda: facade.place_order("ord-5", "u", "MacBookPro16", 1, -50, "addr"),
        lambda: facade.place_order("ord-5", "u", "MacBookPro16", 1, 100, "   "),
    ):
        try:
            bad()
            raise AssertionError("invalid checkout input must fail")
        except InvalidCheckoutInputError:
            pass
    assert inventory.available("MacBookPro16") == 1

    # Regression: retrying an order must not charge twice; a stuck refund still restocks
    retry_sdk = LegacyPaymentVendorSdk()
    stock = InventoryService({"x": 5})
    shop = ECommerceOrderFacade(LegacyPaymentAdapter(retry_sdk), stock, ShippingService())
    first = shop.place_order("o1", "u", "x", 1, 100, "addr")
    assert shop.place_order("o1", "u", "x", 1, 100, "addr") == first
    assert len(retry_sdk.charges) == 1 and stock.available("x") == 4

    def no_refund(_tx_id: str) -> dict:
        raise LegacyVendorSdkError("refund endpoint down")

    retry_sdk.reverse_transaction = no_refund  # type: ignore[method-assign]
    stuck = ECommerceOrderFacade(LegacyPaymentAdapter(retry_sdk), stock, ShippingService(should_fail=True))
    try:
        stuck.place_order("o2", "u", "x", 1, 100, "addr")
        raise AssertionError("must report the pending refund")
    except PaymentOutcomeUnknownError:
        pass
    assert stock.available("x") == 4

    print("Adapter & Facade patterns verified!")
