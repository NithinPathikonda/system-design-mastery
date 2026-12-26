"""
Open/Closed Principle (OCP) - SDE-III Refactored

Software entities should be open for extension, but closed for modification.
New payment methods (such as CryptoPayment) plug into PaymentService via the
PaymentStrategy Protocol without editing PaymentService or existing methods.
"""

from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import threading
from typing import Dict, Protocol


class PaymentError(Exception):
    """Base domain error for payment processing."""


class InvalidPaymentRequestError(PaymentError):
    """Raised when order_id, amount, or currency is invalid."""


class InvalidPaymentMethodError(PaymentError):
    """Raised when a payment instrument is misconfigured."""


class DuplicateOrderPaymentError(PaymentError):
    """Raised when attempting to pay an order that was already paid."""


@dataclass(frozen=True)
class PaymentRequest:
    order_id: str
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not self.order_id.strip():
            raise InvalidPaymentRequestError("order_id must be non-empty")
        if self.amount <= Decimal("0"):
            raise InvalidPaymentRequestError(f"amount must be > 0, got {self.amount}")
        if len(self.currency) != 3 or not self.currency.isalpha() or not self.currency.isupper():
            raise InvalidPaymentRequestError(
                f"currency must be a 3-letter uppercase ISO code, got {self.currency!r}"
            )


@dataclass(frozen=True)
class PaymentReceipt:
    order_id: str
    method: str
    reference: str
    amount: Decimal
    currency: str


class PaymentStrategy(Protocol):
    """Extension point: every new payment method implements this contract."""

    def pay(self, request: PaymentRequest) -> PaymentReceipt: ...


class CreditCardPayment:
    def __init__(self, card_number_last4: str) -> None:
        if len(card_number_last4) != 4 or not card_number_last4.isdigit():
            raise InvalidPaymentMethodError("card_number_last4 must be 4 digits")
        self._last4 = card_number_last4

    def pay(self, request: PaymentRequest) -> PaymentReceipt:
        return PaymentReceipt(
            order_id=request.order_id,
            method="CREDIT_CARD",
            reference=f"card_{self._last4}_{request.order_id}",
            amount=request.amount,
            currency=request.currency,
        )


class UPIPayment:
    def __init__(self, vpa: str) -> None:
        if "@" not in vpa or vpa.startswith("@") or vpa.endswith("@"):
            raise InvalidPaymentMethodError(f"invalid UPI VPA: {vpa!r}")
        self._vpa = vpa

    def pay(self, request: PaymentRequest) -> PaymentReceipt:
        if request.currency != "INR":
            raise InvalidPaymentRequestError(f"UPI supports INR only, got {request.currency}")
        return PaymentReceipt(
            order_id=request.order_id,
            method="UPI",
            reference=f"upi_{self._vpa}_{request.order_id}",
            amount=request.amount,
            currency=request.currency,
        )


class CryptoPayment:
    """Extension added with zero modifications to PaymentService or existing methods."""

    def __init__(self, wallet_address: str) -> None:
        if not wallet_address.startswith("0x") or len(wallet_address) < 8:
            raise InvalidPaymentMethodError(f"invalid wallet address: {wallet_address!r}")
        self._wallet = wallet_address

    def pay(self, request: PaymentRequest) -> PaymentReceipt:
        return PaymentReceipt(
            order_id=request.order_id,
            method="CRYPTO",
            reference=f"tx_{self._wallet[:6]}_{request.order_id}",
            amount=request.amount,
            currency=request.currency,
        )


class PaymentService:
    """
    Closed for modification: orchestrates payment execution for any PaymentStrategy,
    guarding against double-charging the same order without holding locks during I/O.
    """

    def __init__(self) -> None:
        self._completed: Dict[str, PaymentReceipt] = {}
        self._in_flight: set[str] = set()
        self._lock = threading.Lock()

    def execute(self, request: PaymentRequest, strategy: PaymentStrategy) -> PaymentReceipt:
        with self._lock:
            if request.order_id in self._completed or request.order_id in self._in_flight:
                raise DuplicateOrderPaymentError(
                    f"order '{request.order_id}' is already paid or in progress"
                )
            self._in_flight.add(request.order_id)

        try:
            # External payment strategy runs outside the lock.
            receipt = strategy.pay(request)
        except BaseException:
            with self._lock:
                self._in_flight.discard(request.order_id)
            raise

        with self._lock:
            self._in_flight.discard(request.order_id)
            self._completed[request.order_id] = receipt
        return receipt


if __name__ == "__main__":
    service = PaymentService()

    # 1. Existing and newly extended payment strategies work without changing PaymentService
    r_card = service.execute(PaymentRequest("ORD-101", Decimal("250.00"), "USD"), CreditCardPayment("4242"))
    r_upi = service.execute(PaymentRequest("ORD-102", Decimal("1500.00"), "INR"), UPIPayment("user@okhdfc"))
    r_crypto = service.execute(PaymentRequest("ORD-103", Decimal("99.50"), "USD"), CryptoPayment("0x71C99B42"))
    assert r_card.method == "CREDIT_CARD" and r_upi.method == "UPI" and r_crypto.method == "CRYPTO"

    # 2. Edge case: duplicate payment for an already-paid order is rejected
    try:
        service.execute(PaymentRequest("ORD-101", Decimal("250.00"), "USD"), CreditCardPayment("4242"))
        raise AssertionError("double-charging ORD-101 must fail")
    except DuplicateOrderPaymentError:
        pass

    # 3. Edge case: failed strategy releases in-flight guard so order can be retried with another method
    class FailingGateway:
        def pay(self, request: PaymentRequest) -> PaymentReceipt:
            raise ConnectionError("gateway timeout")

    retry_req = PaymentRequest("ORD-104", Decimal("40.00"), "USD")
    try:
        service.execute(retry_req, FailingGateway())
        raise AssertionError("gateway error should propagate")
    except ConnectionError:
        pass
    recovered = service.execute(retry_req, CreditCardPayment("4242"))
    assert recovered.order_id == "ORD-104" and recovered.method == "CREDIT_CARD"

    # 4. Edge case: invalid requests and misconfigured payment methods fail fast
    for bad in (
        lambda: PaymentRequest("ORD-105", Decimal("0"), "USD"),
        lambda: PaymentRequest("ORD-105", Decimal("-5"), "USD"),
        lambda: PaymentRequest("ORD-105", Decimal("10"), "usd"),
        lambda: CreditCardPayment("42a2"),
        lambda: UPIPayment("missing-at"),
        lambda: CryptoPayment("short"),
        lambda: service.execute(PaymentRequest("ORD-106", Decimal("10"), "USD"), UPIPayment("a@b")),
    ):
        try:
            bad()
            raise AssertionError("invalid payment input must raise PaymentError")
        except PaymentError:
            pass

    print("Open/Closed Principle verified!")
