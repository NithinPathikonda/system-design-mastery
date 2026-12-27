"""
ATM Machine (State Machine & Exact-Change Dispenser) - SDE-III Machine Coding Solution

Highlights:
- Strict ATMState machine (IDLE, CARD_INSERTED, AUTHENTICATED, PROCESSING, OUT_OF_SERVICE)
  with PIN retry lockout and automatic session inactivity timeout.
- Exact-change note planner prefers larger denominations while backtracking cleanly when
  naive greedy Chain of Responsibility fails (e.g., 600 from {500: 1, 200: 3}).
- Atomic state transition + cassette reservation under one lock; BankBackend, HardwareDispenser,
  ReceiptPrinter, and listeners all execute strictly outside the ATM lock.
- Idempotent withdraw/deposit, safe BankOutcomeUnknownError handling on bank timeout (ATM
  returns to AUTHENTICATED without wedging), automatic debit reversal on dispenser jam, and
  fault-isolated receipt printing.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class ATMError(Exception):
    """Base error for ATM machine."""


class InvalidInputError(ATMError):
    """Raised on invalid amounts, denominations, or card/PIN inputs."""


class InvalidStateError(ATMError):
    """Raised when an operation is illegal in the current ATM state."""


class AuthenticationError(ATMError):
    """Raised when PIN verification fails or card is locked/ejected."""


class SessionExpiredError(ATMError):
    """Raised when the customer session timed out due to inactivity."""


class InsufficientATMCashError(ATMError):
    """Raised when the ATM cannot dispense exact change for the requested amount."""


class BankDeclinedError(ATMError):
    """Raised when the bank definitively declines a debit or deposit."""


class BankOutcomeUnknownError(ATMError):
    """Raised when a bank network call timed out; requires reconciliation, blocks blind retry."""


class DispenserHardwareError(ATMError):
    """Raised when physical cash dispensing fails (jam); debit reversal is attempted."""


class IdempotencyConflictError(ATMError):
    """Raised when an idempotency_key is reused with different parameters."""


# ---------------------------------------------------------------------------
# Models & External Protocols
# ---------------------------------------------------------------------------


class ATMState(Enum):
    IDLE = auto()
    CARD_INSERTED = auto()
    AUTHENTICATED = auto()
    PROCESSING = auto()
    OUT_OF_SERVICE = auto()


@dataclass(frozen=True)
class Card:
    card_number: str
    holder_name: str

    def __post_init__(self) -> None:
        if not self.card_number or not self.holder_name:
            raise InvalidInputError("card_number and holder_name must be non-empty")


@dataclass(frozen=True)
class BankResponse:
    ok: bool
    bank_tx_id: str | None = None
    balance_minor: int | None = None
    reason: str = ""


@dataclass(frozen=True)
class WithdrawalReceipt:
    tx_id: str
    card_number: str
    amount: int
    notes_dispensed: Mapping[int, int]
    bank_tx_id: str
    remaining_balance: int | None


@dataclass(frozen=True)
class DepositReceipt:
    tx_id: str
    card_number: str
    amount: int
    notes_accepted: Mapping[int, int]
    bank_tx_id: str
    new_balance: int | None


class BankBackend(Protocol):
    def verify_pin(self, card_number: str, pin: str) -> bool: ...
    def get_balance(self, card_number: str) -> int: ...
    def debit(self, tx_id: str, card_number: str, amount: int) -> BankResponse: ...
    def credit(self, tx_id: str, card_number: str, amount: int) -> BankResponse: ...
    def reverse_debit(self, bank_tx_id: str, amount: int) -> bool: ...


class HardwareDispenser(Protocol):
    def dispense(self, notes: Mapping[int, int]) -> None: ...


ReceiptPrinter = Callable[[WithdrawalReceipt | DepositReceipt], None]
PrinterErrorHook = Callable[[Exception], None]


# ---------------------------------------------------------------------------
# Exact-Change Note Planner
# ---------------------------------------------------------------------------


def plan_exact_change(cassettes: Mapping[int, int], amount: int) -> dict[int, int] | None:
    """
    Find a note combination summing to `amount` using available `cassettes`.
    Prefers larger denominations first (minimizing note count) and backtracks
    when greedy fails (e.g., 600 from {500: 1, 200: 3} -> {200: 3}).
    """
    if amount <= 0:
        return None
    denoms = sorted((d for d, cnt in cassettes.items() if d > 0 and cnt > 0), reverse=True)
    if not denoms:
        return None

    # Suffix maximum sums allow fast pruning when remaining cassettes cannot reach target
    suffix_max = [0] * (len(denoms) + 1)
    for i in range(len(denoms) - 1, -1, -1):
        suffix_max[i] = suffix_max[i + 1] + denoms[i] * cassettes[denoms[i]]
    if amount > suffix_max[0]:
        return None

    memo_fail: set[tuple[int, int]] = set()
    chosen: dict[int, int] = {}

    def backtrack(idx: int, remaining: int) -> bool:
        if remaining == 0:
            return True
        if idx == len(denoms) or remaining > suffix_max[idx]:
            return False
        key = (idx, remaining)
        if key in memo_fail:
            return False

        denom = denoms[idx]
        max_take = min(cassettes[denom], remaining // denom)
        for take in range(max_take, -1, -1):
            if take > 0:
                chosen[denom] = take
            elif denom in chosen:
                del chosen[denom]
            if backtrack(idx + 1, remaining - take * denom):
                return True
        chosen.pop(denom, None)
        memo_fail.add(key)
        return False

    return dict(chosen) if backtrack(0, amount) else None


# ---------------------------------------------------------------------------
# Internal Idempotency Record
# ---------------------------------------------------------------------------


@dataclass
class _IdemRecord:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    tx_id: str
    receipt: WithdrawalReceipt | DepositReceipt | None = None


# ---------------------------------------------------------------------------
# ATM Machine Controller
# ---------------------------------------------------------------------------


class ATMMachine:
    def __init__(
        self,
        bank: BankBackend,
        dispenser: HardwareDispenser,
        initial_cassettes: Mapping[int, int],
        max_pin_attempts: int = 3,
        session_timeout_s: float = 120.0,
        printer: ReceiptPrinter | None = None,
        on_printer_error: PrinterErrorHook | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(max_pin_attempts, bool) or max_pin_attempts <= 0:
            raise InvalidInputError("max_pin_attempts must be > 0")
        if isinstance(session_timeout_s, bool) or session_timeout_s <= 0:
            raise InvalidInputError("session_timeout_s must be > 0")
        for d, c in initial_cassettes.items():
            if isinstance(d, bool) or isinstance(c, bool) or d <= 0 or c < 0:
                raise InvalidInputError(f"invalid cassette entry {d!r}: {c!r}")

        self._bank = bank
        self._dispenser = dispenser
        self._cassettes: dict[int, int] = dict(initial_cassettes)
        self._deposit_bin: dict[int, int] = {}
        self._max_pin_attempts = max_pin_attempts
        self._session_timeout_s = session_timeout_s
        self._printer = printer
        self._on_printer_error = on_printer_error
        self._clock = clock

        self._state = ATMState.IDLE
        self._card: Card | None = None
        self._failed_pins = 0
        self._last_activity: float | None = None
        self._idem: dict[str, _IdemRecord] = {}
        self._pending_reversals: list[tuple[str, str, int]] = []  # (tx_id, bank_tx_id, amount)
        self._unknown_debits: dict[str, tuple[int, str | None]] = {}
        self._unknown_credits: dict[str, tuple[str, int, str | None, dict[int, int]]] = {}
        self._refunds_owed: list[tuple[str, int]] = []  # cash taken, bank refused credit
        self._pin_failures: dict[str, int] = {}
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    @property
    def state(self) -> ATMState:
        with self._lock:
            self._expire_session_if_needed_locked()
            return self._state

    def cash_inventory(self) -> dict[int, int]:
        with self._lock:
            return dict(self._cassettes)

    def total_cash(self) -> int:
        with self._lock:
            return sum(d * c for d, c in self._cassettes.items())

    def pending_reversals(self) -> list[tuple[str, str, int]]:
        with self._lock:
            return list(self._pending_reversals)

    def _reset_session_locked(self) -> None:
        self._card = None
        self._failed_pins = 0
        self._last_activity = None
        if self._state is not ATMState.OUT_OF_SERVICE:
            self._state = ATMState.IDLE

    def _expire_session_if_needed_locked(self) -> bool:
        if (
            self._state in (ATMState.CARD_INSERTED, ATMState.AUTHENTICATED)
            and self._last_activity is not None
            and (self._clock() - self._last_activity) >= self._session_timeout_s
        ):
            self._reset_session_locked()
            return True
        return False

    def _print_receipt(self, receipt: WithdrawalReceipt | DepositReceipt) -> None:
        if self._printer is None:
            return
        try:
            self._printer(receipt)
        except Exception as exc:
            if self._on_printer_error is not None:
                try:
                    self._on_printer_error(exc)
                except Exception:
                    pass

    def insert_card(self, card: Card) -> None:
        with self._lock:
            self._expire_session_if_needed_locked()
            if self._state is not ATMState.IDLE:
                raise InvalidStateError(f"cannot insert card in state {self._state.name}")
            if self._pin_failures.get(card.card_number, 0) >= self._max_pin_attempts:
                raise AuthenticationError("card is blocked after too many wrong PINs")
            self._card = card
            self._failed_pins = self._pin_failures.get(card.card_number, 0)
            self._last_activity = self._clock()
            self._state = ATMState.CARD_INSERTED

    def eject_card(self) -> Card | None:
        with self._lock:
            if self._state is ATMState.PROCESSING:
                raise InvalidStateError("cannot eject card while transaction is processing")
            card = self._card
            self._reset_session_locked()
            return card

    def reset_after_maintenance(self, refill_cassettes: Mapping[int, int] | None = None) -> None:
        with self._lock:
            if self._state is ATMState.PROCESSING:
                raise InvalidStateError("cannot reset while processing")
            if refill_cassettes is not None:
                for d, c in refill_cassettes.items():
                    if isinstance(d, bool) or isinstance(c, bool) or d <= 0 or c < 0:
                        raise InvalidInputError(f"invalid cassette entry {d!r}: {c!r}")
                self._cassettes = dict(refill_cassettes)
            self._state = ATMState.IDLE
            self._card = None
            self._failed_pins = 0
            self._last_activity = None


    def unblock_card(self, card_number: str) -> None:
        """Called once the bank has unblocked the card. Ejecting it does not."""
        with self._lock:
            self._pin_failures.pop(card_number, None)

    def authenticate(self, pin: str) -> None:
        if not isinstance(pin, str) or not pin:
            raise InvalidInputError("pin must be a non-empty string")
        with self._lock:
            if self._expire_session_if_needed_locked():
                raise SessionExpiredError("session expired; card ejected")
            if self._state is not ATMState.CARD_INSERTED or self._card is None:
                raise InvalidStateError(f"cannot authenticate in state {self._state.name}")
            card_num = self._card.card_number
            self._state = ATMState.PROCESSING

        # Verify PIN against bank strictly outside self._lock
        try:
            ok = self._bank.verify_pin(card_num, pin)
        except Exception as exc:
            with self._lock:
                # Bank timeout during PIN check must NOT wedge the ATM in PROCESSING
                self._state = ATMState.CARD_INSERTED
                self._last_activity = self._clock()
            raise BankOutcomeUnknownError(f"PIN verification failed/timed out: {exc}") from exc

        with self._lock:
            self._last_activity = self._clock()
            if ok:
                self._failed_pins = 0
                self._pin_failures.pop(card_num, None)
                self._state = ATMState.AUTHENTICATED
                return
            self._failed_pins += 1
            self._pin_failures[card_num] = self._failed_pins
            if self._failed_pins >= self._max_pin_attempts:
                self._reset_session_locked()
                raise AuthenticationError("max PIN attempts exceeded; card ejected")
            self._state = ATMState.CARD_INSERTED
            raise AuthenticationError(
                f"invalid PIN ({self._failed_pins}/{self._max_pin_attempts} attempts)"
            )

    def check_balance(self) -> int:
        with self._lock:
            if self._expire_session_if_needed_locked():
                raise SessionExpiredError("session expired; card ejected")
            if self._state is not ATMState.AUTHENTICATED or self._card is None:
                raise InvalidStateError(f"cannot check balance in state {self._state.name}")
            card_num = self._card.card_number
            self._state = ATMState.PROCESSING

        try:
            bal = self._bank.get_balance(card_num)
        finally:
            with self._lock:
                if self._state is ATMState.PROCESSING:
                    self._state = ATMState.AUTHENTICATED
                    self._last_activity = self._clock()
        return bal


    def unknown_debits(self) -> list[str]:
        with self._lock:
            return list(self._unknown_debits)

    def reconcile_debit(self, tx_id: str, bank_tx_id: str | None) -> None:
        """No cash left the machine, so any debit the bank did make must be reversed.

        Pass the bank's transaction id if it debited the account, or None if it did not.
        """
        with self._lock:
            pending = self._unknown_debits.pop(tx_id, None)
        if pending is None:
            raise InvalidStateError(f"debit '{tx_id}' is not pending reconciliation")
        amount, key = pending
        reversed_ok = True
        if bank_tx_id is not None:
            try:
                reversed_ok = bool(self._bank.reverse_debit(bank_tx_id, amount))
            except Exception:
                reversed_ok = False
        with self._lock:
            if not reversed_ok:
                self._pending_reversals.append((tx_id, str(bank_tx_id), amount))
            elif key is not None:
                self._idem.pop(key, None)

    def unknown_credits(self) -> list[str]:
        with self._lock:
            return list(self._unknown_credits)

    def refunds_owed(self) -> list[tuple[str, int]]:
        with self._lock:
            return list(self._refunds_owed)

    def retry_credit(self, tx_id: str) -> DepositReceipt:
        """The cash is in the deposit bin. The bank must treat tx_id as idempotent."""
        with self._lock:
            pending = self._unknown_credits.pop(tx_id, None)
        if pending is None:
            raise InvalidStateError(f"credit '{tx_id}' is not pending reconciliation")
        card_num, amount, key, notes = pending
        try:
            result = self._bank.credit(tx_id, card_num, amount)
            if result.ok and not result.bank_tx_id:
                raise BankOutcomeUnknownError(f"credit '{tx_id}' still unresolved")
        except Exception:
            with self._lock:
                self._unknown_credits[tx_id] = pending
            raise
        if not result.ok:
            with self._lock:
                self._refunds_owed.append((tx_id, amount))  # key stays blocked
            raise BankDeclinedError(result.reason or "bank refused the credit")
        assert result.bank_tx_id is not None
        receipt = DepositReceipt(
            tx_id=tx_id, card_number=card_num, amount=amount, notes_accepted=dict(notes),
            bank_tx_id=result.bank_tx_id, new_balance=result.balance_minor,
        )
        with self._lock:
            if key is not None and key in self._idem:
                # Keep the key: the caller's retry must get this receipt, not credit again.
                self._idem[key].status = "COMPLETED"
                self._idem[key].receipt = receipt
        return receipt

    def retry_reversal(self, tx_id: str) -> bool:
        """Try again to reverse a debit for which no cash came out."""
        with self._lock:
            entry = next((e for e in self._pending_reversals if e[0] == tx_id), None)
            if entry is None:
                raise InvalidStateError(f"'{tx_id}' has no pending reversal")
            self._pending_reversals.remove(entry)
        try:
            reversed_ok = bool(self._bank.reverse_debit(entry[1], entry[2]))
        except Exception:
            reversed_ok = False
        with self._lock:
            if not reversed_ok:
                self._pending_reversals.append(entry)
            else:
                for key in [k for k, r in self._idem.items() if r.tx_id == tx_id]:
                    del self._idem[key]
        return reversed_ok

    def withdraw(self, amount: int, idempotency_key: str | None = None) -> WithdrawalReceipt:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise InvalidInputError("amount must be a positive integer")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        # Phase 1: atomic session check, idempotency check, note plan & cassette reservation
        with self._lock:
            if self._expire_session_if_needed_locked():
                raise SessionExpiredError("session expired; card ejected")
            if self._state is not ATMState.AUTHENTICATED or self._card is None:
                raise InvalidStateError(f"cannot withdraw in state {self._state.name}")
            card_num = self._card.card_number
            fp: tuple[object, ...] = ("withdraw", card_num, amount)

            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different details"
                        )
                    if seen.status == "COMPLETED" and isinstance(seen.receipt, WithdrawalReceipt):
                        self._last_activity = self._clock()
                        return seen.receipt
                    raise BankOutcomeUnknownError(
                        f"withdrawal '{seen.tx_id}' is {seen.status}; reconcile before retrying"
                    )

            plan = plan_exact_change(self._cassettes, amount)
            if plan is None:
                raise InsufficientATMCashError(f"ATM cannot dispense exact change for {amount}")

            # Reserve planned notes and enter PROCESSING atomically
            for denom, cnt in plan.items():
                self._cassettes[denom] -= cnt
            self._state = ATMState.PROCESSING
            tx_id = f"atm-w-{next(self._seq)}"
            if idempotency_key is not None:
                self._idem[idempotency_key] = _IdemRecord(fp, "IN_PROGRESS", tx_id)

        # Phase 2: debit customer account at bank strictly outside self._lock
        try:
            bank_res = self._bank.debit(tx_id, card_num, amount)
        except Exception as exc:
            # Ambiguous bank timeout: no physical bills left the dispenser!
            # Restore cassette counts & return ATM to AUTHENTICATED, but lock idempotency UNKNOWN.
            with self._lock:
                for denom, cnt in plan.items():
                    self._cassettes[denom] += cnt
                self._unknown_debits[tx_id] = (amount, idempotency_key)
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankOutcomeUnknownError(
                f"bank debit outcome unknown for '{tx_id}'; no cash dispensed, reconcile before retry"
            ) from exc

        if not bank_res.ok:
            with self._lock:
                for denom, cnt in plan.items():
                    self._cassettes[denom] += cnt
                if idempotency_key is not None and idempotency_key in self._idem:
                    del self._idem[idempotency_key]
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankDeclinedError(bank_res.reason or "bank declined withdrawal")

        if not bank_res.bank_tx_id:
            with self._lock:
                for denom, cnt in plan.items():
                    self._cassettes[denom] += cnt
                self._unknown_debits[tx_id] = (amount, idempotency_key)
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankOutcomeUnknownError(f"malformed bank debit response for '{tx_id}'")

        # Phase 3: physically dispense reserved notes strictly outside self._lock
        try:
            self._dispenser.dispense(dict(plan))
        except Exception as exc:
            # Hardware jam! Attempt compensating debit reversal outside lock.
            reversed_ok = False
            try:
                reversed_ok = bool(self._bank.reverse_debit(bank_res.bank_tx_id, amount))
            except Exception:
                reversed_ok = False

            with self._lock:
                # Physical state of jammed bills requires technician inspection -> OUT_OF_SERVICE
                if not reversed_ok:
                    self._pending_reversals.append((tx_id, bank_res.bank_tx_id, amount))
                if idempotency_key is not None and idempotency_key in self._idem:
                    if reversed_ok:
                        del self._idem[idempotency_key]
                    else:
                        self._idem[idempotency_key].status = "UNKNOWN"
                self._state = ATMState.OUT_OF_SERVICE
                self._card = None
                self._last_activity = None
            raise DispenserHardwareError(
                f"dispenser jammed for '{tx_id}' (reversal={'ok' if reversed_ok else 'PENDING'})"
            ) from exc

        receipt = WithdrawalReceipt(
            tx_id=tx_id,
            card_number=card_num,
            amount=amount,
            notes_dispensed=dict(plan),
            bank_tx_id=bank_res.bank_tx_id,
            remaining_balance=bank_res.balance_minor,
        )
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._idem:
                self._idem[idempotency_key].status = "COMPLETED"
                self._idem[idempotency_key].receipt = receipt
            self._state = ATMState.AUTHENTICATED
            self._last_activity = self._clock()

        # Receipt printer runs outside lock and is fully fault-isolated
        self._print_receipt(receipt)
        return receipt

    def deposit_cash(
        self,
        notes: Mapping[int, int],
        idempotency_key: str | None = None,
    ) -> DepositReceipt:
        if not notes:
            raise InvalidInputError("deposit notes must be non-empty")
        for d, c in notes.items():
            if isinstance(d, bool) or isinstance(c, bool) or d <= 0 or c <= 0:
                raise InvalidInputError(f"invalid deposit note entry {d!r}: {c!r}")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        amount = sum(d * c for d, c in notes.items())
        sorted_notes = tuple(sorted(notes.items()))

        with self._lock:
            if self._expire_session_if_needed_locked():
                raise SessionExpiredError("session expired; card ejected")
            if self._state is not ATMState.AUTHENTICATED or self._card is None:
                raise InvalidStateError(f"cannot deposit in state {self._state.name}")
            card_num = self._card.card_number
            fp: tuple[object, ...] = ("deposit", card_num, sorted_notes)

            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different details"
                        )
                    if seen.status == "COMPLETED" and isinstance(seen.receipt, DepositReceipt):
                        self._last_activity = self._clock()
                        return seen.receipt
                    raise BankOutcomeUnknownError(
                        f"deposit '{seen.tx_id}' is {seen.status}; reconcile before retrying"
                    )

            self._state = ATMState.PROCESSING
            tx_id = f"atm-d-{next(self._seq)}"
            if idempotency_key is not None:
                self._idem[idempotency_key] = _IdemRecord(fp, "IN_PROGRESS", tx_id)

        try:
            bank_res = self._bank.credit(tx_id, card_num, amount)
        except Exception as exc:
            with self._lock:
                for d, c in notes.items():
                    self._deposit_bin[d] = self._deposit_bin.get(d, 0) + c
                self._unknown_credits[tx_id] = (card_num, amount, idempotency_key, dict(notes))
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankOutcomeUnknownError(
                f"bank credit outcome unknown for '{tx_id}'; cash held in deposit bin for reconciliation"
            ) from exc

        if not bank_res.ok:
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._idem:
                    del self._idem[idempotency_key]
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankDeclinedError(bank_res.reason or "bank declined deposit")

        if not bank_res.bank_tx_id:
            with self._lock:
                for d, c in notes.items():
                    self._deposit_bin[d] = self._deposit_bin.get(d, 0) + c
                self._unknown_credits[tx_id] = (card_num, amount, idempotency_key, dict(notes))
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
                self._state = ATMState.AUTHENTICATED
                self._last_activity = self._clock()
            raise BankOutcomeUnknownError(f"malformed bank credit response for '{tx_id}'")

        receipt = DepositReceipt(
            tx_id=tx_id,
            card_number=card_num,
            amount=amount,
            notes_accepted=dict(notes),
            bank_tx_id=bank_res.bank_tx_id,
            new_balance=bank_res.balance_minor,
        )
        with self._lock:
            for d, c in notes.items():
                self._deposit_bin[d] = self._deposit_bin.get(d, 0) + c
            if idempotency_key is not None and idempotency_key in self._idem:
                self._idem[idempotency_key].status = "COMPLETED"
                self._idem[idempotency_key].receipt = receipt
            self._state = ATMState.AUTHENTICATED
            self._last_activity = self._clock()

        self._print_receipt(receipt)
        return receipt


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Bank:
        def __init__(self) -> None:
            self.reversed: list[str] = []

        def verify_pin(self, card_number: str, pin: str) -> bool:
            return pin == "1"

        def get_balance(self, card_number: str) -> int:
            return 0

        def debit(self, tx_id: str, card_number: str, amount: int) -> BankResponse:
            raise TimeoutError("no answer")

        def credit(self, tx_id: str, card_number: str, amount: int) -> BankResponse:
            return BankResponse(ok=True, bank_tx_id="b1")

        def reverse_debit(self, bank_tx_id: str, amount: int) -> bool:
            self.reversed.append(bank_tx_id)
            return True

    class Dispenser:
        def dispense(self, notes: Mapping[int, int]) -> None:
            raise AssertionError("must not dispense on an unknown debit")

    bank = Bank()
    atm = ATMMachine(bank, Dispenser(), {100: 5})
    card = Card("4", "n")
    atm.insert_card(card)
    atm.authenticate("1")
    try:
        atm.withdraw(100)
    except BankOutcomeUnknownError:
        pass
    (pending_tx,) = atm.unknown_debits()
    atm.reconcile_debit(pending_tx, "bank-7")
    assert bank.reversed == ["bank-7"] and not atm.unknown_debits()
    atm.eject_card()

    wrong = 0
    for _ in range(5):
        try:
            atm.insert_card(card)
            atm.authenticate("9")
        except AuthenticationError:
            wrong += 1
        atm.eject_card()
    assert wrong == 5
    try:
        atm.insert_card(card)
        raise AssertionError("card must stay blocked")
    except AuthenticationError:
        pass

    class CreditBank(Bank):
        def __init__(self) -> None:
            super().__init__()
            self.credits: list[str] = []
            self.down = True
            self.reverse_up = False

        def credit(self, tx_id: str, card_number: str, amount: int) -> BankResponse:
            if self.down:
                raise TimeoutError("no answer")
            self.credits.append(tx_id)
            return BankResponse(ok=True, bank_tx_id="c1")

        def reverse_debit(self, bank_tx_id: str, amount: int) -> bool:
            return self.reverse_up

    bank2 = CreditBank()
    atm2 = ATMMachine(bank2, Dispenser(), {100: 5})
    atm2.insert_card(Card("5", "m"))
    atm2.authenticate("1")
    try:
        atm2.deposit_cash({500: 1}, idempotency_key="dep")
    except BankOutcomeUnknownError:
        pass
    bank2.down = False
    (credit_tx,) = atm2.unknown_credits()
    atm2.retry_credit(credit_tx)
    assert atm2.deposit_cash({500: 1}, idempotency_key="dep").tx_id == credit_tx
    assert bank2.credits == [credit_tx]

    try:
        atm2.withdraw(100, idempotency_key="wd")
    except BankOutcomeUnknownError:
        pass
    (debit_tx,) = atm2.unknown_debits()
    atm2.reconcile_debit(debit_tx, "bank-9")  # reversal fails
    bank2.reverse_up = True
    assert atm2.retry_reversal(debit_tx) and not atm2.pending_reversals()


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

    class FakeBank:
        def __init__(self, atm_ref: list[ATMMachine]) -> None:
            self.pins = {"4111": "1234", "5222": "0000"}
            self.balances = {"4111": 5_000, "5222": 2_000}
            self.debit_mode = "ok"
            self.reverse_ok = True
            self.debits: list[tuple[str, int]] = []
            self.reversals: list[tuple[str, int]] = []
            self._atm_ref = atm_ref
            self._seq = itertools.count(1)

        def _assert_unlocked(self) -> None:
            if self._atm_ref:
                assert not _is_held_here(self._atm_ref[0]._lock), "bank backend must run outside ATM lock"

        def verify_pin(self, card_number: str, pin: str) -> bool:
            self._assert_unlocked()
            return self.pins.get(card_number) == pin

        def get_balance(self, card_number: str) -> int:
            self._assert_unlocked()
            return self.balances[card_number]

        def debit(self, tx_id: str, card_number: str, amount: int) -> BankResponse:
            self._assert_unlocked()
            if self.debit_mode == "timeout":
                raise TimeoutError("ISO-8583 switch timed out")
            if self.balances[card_number] < amount:
                return BankResponse(ok=False, reason="insufficient funds")
            self.balances[card_number] -= amount
            self.debits.append((tx_id, amount))
            return BankResponse(ok=True, bank_tx_id=f"bk-{next(self._seq)}", balance_minor=self.balances[card_number])

        def credit(self, tx_id: str, card_number: str, amount: int) -> BankResponse:
            self._assert_unlocked()
            self.balances[card_number] += amount
            return BankResponse(ok=True, bank_tx_id=f"bk-{next(self._seq)}", balance_minor=self.balances[card_number])

        def reverse_debit(self, bank_tx_id: str, amount: int) -> bool:
            self._assert_unlocked()
            if not self.reverse_ok:
                raise TimeoutError("reversal endpoint timed out")
            self.reversals.append((bank_tx_id, amount))
            self.balances["4111"] += amount
            return True

    class FakeDispenser:
        def __init__(self, atm_ref: list[ATMMachine]) -> None:
            self.should_jam = False
            self.dispensed: list[dict[int, int]] = []
            self._atm_ref = atm_ref

        def dispense(self, notes: Mapping[int, int]) -> None:
            if self._atm_ref:
                assert not _is_held_here(self._atm_ref[0]._lock), "hardware dispenser must run outside lock"
            if self.should_jam:
                raise RuntimeError("bill picker jammed")
            self.dispensed.append(dict(notes))

    now = [0.0]
    atm_ref: list[ATMMachine] = []
    bank = FakeBank(atm_ref)
    dispenser = FakeDispenser(atm_ref)
    printer_errors: list[Exception] = []

    def broken_printer(_rec: WithdrawalReceipt | DepositReceipt) -> None:
        assert not _is_held_here(atm._lock), "printer must run outside lock"
        raise RuntimeError("out of receipt paper")

    atm = ATMMachine(
        bank=bank,
        dispenser=dispenser,
        initial_cassettes={500: 1, 200: 3, 100: 0},  # total 1,100; non-greedy trap for 600!
        max_pin_attempts=3,
        session_timeout_s=60.0,
        printer=broken_printer,
        on_printer_error=lambda e: printer_errors.append(e),
        clock=lambda: now[0],
    )
    atm_ref.append(atm)
    card1 = Card("4111", "Asha")
    card2 = Card("5222", "Ravi")

    print("=== 1. Non-greedy exact change (600 from {500:1, 200:3}), idempotency, & printer isolation ===")
    atm.insert_card(card1)
    atm.authenticate("1234")
    r1 = atm.withdraw(600, idempotency_key="w-1")
    assert r1.notes_dispensed == {200: 3}
    assert atm.cash_inventory() == {500: 1, 200: 0, 100: 0}
    assert bank.balances["4111"] == 4_400
    assert len(printer_errors) == 1  # out-of-paper printer did not fail withdrawal!

    # Retrying exact same idempotency_key returns original receipt without double-dispensing/debiting
    assert atm.withdraw(600, idempotency_key="w-1") == r1
    assert len(bank.debits) == 1 and len(dispenser.dispensed) == 1
    rejects(IdempotencyConflictError, lambda: atm.withdraw(500, idempotency_key="w-1"))

    print("=== 2. Bank timeout does NOT dispense cash, blocks blind retry, & does NOT wedge ATM ===")
    bank.debit_mode = "timeout"
    rejects(BankOutcomeUnknownError, lambda: atm.withdraw(500, idempotency_key="w-timeout"))
    assert atm.state is ATMState.AUTHENTICATED  # ATM is NOT stuck in PROCESSING
    assert atm.cash_inventory() == {500: 1, 200: 0, 100: 0}  # un-dispensed 500 note restored
    assert len(dispenser.dispensed) == 1  # zero cash dispensed on timeout
    # Blind retry with same key is blocked
    rejects(BankOutcomeUnknownError, lambda: atm.withdraw(500, idempotency_key="w-timeout"))
    # Subsequent valid transaction works cleanly once bank recovers
    bank.debit_mode = "ok"
    r2 = atm.withdraw(500, idempotency_key="w-fresh")
    assert r2.notes_dispensed == {500: 1} and atm.total_cash() == 0

    print("=== 3. Session timeout auto-ejects card & wrong PIN lockout returns to IDLE ===")
    now[0] += 60.0
    rejects(SessionExpiredError, lambda: atm.check_balance())
    assert atm.state is ATMState.IDLE

    atm.insert_card(card2)
    rejects(AuthenticationError, lambda: atm.authenticate("9999"))
    rejects(AuthenticationError, lambda: atm.authenticate("8888"))
    rejects(AuthenticationError, lambda: atm.authenticate("7777"))  # 3rd failure ejects card
    assert atm.state is ATMState.IDLE
    rejects(AuthenticationError, lambda: atm.insert_card(card2))  # still blocked
    atm.unblock_card(card2.card_number)

    print("=== 4. Hardware dispenser jam triggers debit reversal & OUT_OF_SERVICE, then resets cleanly ===")
    atm.reset_after_maintenance({500: 2})
    atm.insert_card(card1)
    atm.authenticate("1234")
    bal_before = bank.balances["4111"]
    dispenser.should_jam = True
    rejects(DispenserHardwareError, lambda: atm.withdraw(500, idempotency_key="w-jam"))
    assert atm.state is ATMState.OUT_OF_SERVICE
    assert bank.balances["4111"] == bal_before  # automatic debit reversal succeeded
    assert len(bank.reversals) == 1
    rejects(InvalidStateError, lambda: atm.insert_card(card2))
    # Technician clears jam and refills -> ATM works again, including idempotent deposit
    dispenser.should_jam = False
    atm.reset_after_maintenance({500: 2})
    atm.insert_card(card2)
    atm.authenticate("0000")
    assert atm.withdraw(500, idempotency_key="w-after-reset").notes_dispensed == {500: 1}
    d1 = atm.deposit_cash({500: 1, 200: 2}, idempotency_key="d-1")
    assert atm.deposit_cash({500: 1, 200: 2}, idempotency_key="d-1") == d1
    assert atm.check_balance() == 2_400

    # Dispenser jam when reversal ALSO times out records pending_reversals
    atm.eject_card()
    atm.reset_after_maintenance({500: 2})
    atm.insert_card(card1)
    atm.authenticate("1234")
    dispenser.should_jam = True
    bank.reverse_ok = False
    rejects(DispenserHardwareError, lambda: atm.withdraw(500, idempotency_key="w-jam-2"))
    assert len(atm.pending_reversals()) == 1
    dispenser.should_jam = False
    bank.reverse_ok = True

    print("=== 5. Concurrent withdraw attempts on same session: only one enters PROCESSING ===")
    atm.reset_after_maintenance({500: 5})
    atm.insert_card(card1)
    atm.authenticate("1234")
    orig_debit = bank.debit

    def slow_debit(tx_id: str, card_number: str, amount: int) -> BankResponse:
        # Stay in PROCESSING until all others were refused: a later withdrawal would be allowed.
        others_refused.wait(timeout=5.0)
        return orig_debit(tx_id, card_number, amount)

    bank.debit = slow_debit  # type: ignore[method-assign]
    barrier = threading.Barrier(10)
    ok_count = [0]
    refused = [0]
    others_refused = threading.Event()
    c_lock = threading.Lock()

    def race(i: int) -> None:
        barrier.wait()
        try:
            atm.withdraw(500, idempotency_key=f"conc-{i}")
            with c_lock:
                ok_count[0] += 1
        except InvalidStateError:
            with c_lock:
                refused[0] += 1
                if refused[0] == 9:
                    others_refused.set()

    threads = [threading.Thread(target=race, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert ok_count[0] == 1 and atm.state is ATMState.AUTHENTICATED

    print("ATM Machine verified!")
    _check_review_fixes()
