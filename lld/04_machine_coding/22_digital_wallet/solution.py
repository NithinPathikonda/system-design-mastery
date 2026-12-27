"""
Digital Wallet & Double-Entry Ledger - SDE-III Machine Coding Solution

Highlights:
- Integer minor-unit balances and append-only double-entry ledger (sum per currency == 0).
- Canonical sorted per-account lock ordering prevents deadlocks under concurrent A<->B transfers.
- Idempotency keys prevent double deposits, double transfers, and double withdrawals; payload
  mismatch raises IdempotencyConflictError.
- External BankGateway runs strictly outside all locks with hold-then-settle semantics:
  payout timeouts keep funds held in held_minor and raise BankOutcomeUnknownError until
  reconcile_withdrawal() settles the true bank outcome.
- Lifecycle listeners execute lock-free with full error isolation.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class WalletError(Exception):
    """Base error for digital wallet."""


class InvalidInputError(WalletError):
    """Raised on invalid IDs, amounts, or currencies."""


class AccountNotFoundError(WalletError):
    """Raised when an account ID does not exist."""


class AccountExistsError(WalletError):
    """Raised when creating an account ID that already exists."""


class CurrencyMismatchError(WalletError):
    """Raised when transferring between accounts with different currencies."""


class InsufficientFundsError(WalletError):
    """Raised when available balance is below the requested amount."""


class IdempotencyConflictError(WalletError):
    """Raised when an idempotency_key is reused with different parameters."""


class OperationInProgressError(WalletError):
    """Raised when an operation for an idempotency_key is currently in flight."""


class BankDeclinedError(WalletError):
    """Raised when the external bank definitively rejects a deposit or payout."""


class BankOutcomeUnknownError(WalletError):
    """Raised when a bank rail call timed out/errored; funds remain held until reconciled."""


class InvalidStateError(WalletError):
    """Raised when reconciling a transaction not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class TxKind(Enum):
    DEPOSIT = auto()
    TRANSFER = auto()
    WITHDRAWAL = auto()


class IdemStatus(Enum):
    IN_PROGRESS = auto()
    COMPLETED = auto()
    UNKNOWN = auto()


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: str
    currency: str
    available_minor: int
    held_minor: int

    @property
    def total_minor(self) -> int:
        return self.available_minor + self.held_minor


@dataclass(frozen=True)
class LedgerEntry:
    entry_id: int
    tx_id: str
    account_id: str
    currency: str
    delta_minor: int   # signed: negative for debit, positive for credit
    kind: TxKind
    timestamp: float


@dataclass(frozen=True)
class TransactionReceipt:
    tx_id: str
    kind: TxKind
    currency: str
    amount_minor: int
    from_account: str
    to_account: str
    timestamp: float


@dataclass(frozen=True)
class BankResult:
    ok: bool
    bank_tx_id: str | None = None
    reason: str = ""


class BankGateway(Protocol):
    def pull_funds(self, tx_id: str, account_id: str, amount_minor: int, currency: str) -> BankResult: ...
    def payout(self, tx_id: str, account_id: str, amount_minor: int, currency: str, bank_ref: str) -> BankResult: ...


WalletListener = Callable[[TransactionReceipt], None]
ListenerErrorHook = Callable[[WalletListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State
# ---------------------------------------------------------------------------


@dataclass
class _Account:
    account_id: str
    currency: str
    available_minor: int = 0
    held_minor: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            account_id=self.account_id,
            currency=self.currency,
            available_minor=self.available_minor,
            held_minor=self.held_minor,
        )


@dataclass
class _IdemRecord:
    fingerprint: tuple[object, ...]
    status: IdemStatus
    tx_id: str
    receipt: TransactionReceipt | None = None


@dataclass
class _PendingWithdrawal:
    tx_id: str
    account_id: str
    currency: str
    amount_minor: int
    bank_ref: str
    idempotency_key: str | None


def _validate_amount(amount_minor: int) -> None:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        raise InvalidInputError("amount_minor must be a positive integer")


def _validate_idem_key(key: str | None) -> None:
    if key is not None and (not isinstance(key, str) or not key):
        raise InvalidInputError("idempotency_key must be a non-empty string when provided")


# ---------------------------------------------------------------------------
# Digital Wallet Service
# ---------------------------------------------------------------------------


class DigitalWalletService:
    """
    Lock hierarchy (strict, acyclic -> deadlock-free):
      1. _registry_lock (leaf when reading/creating accounts)
      2. _idem_lock (never nested with account locks or ledger lock)
      3. Per-account locks in canonical sorted(account_id) order
      4. _ledger_lock (strict leaf lock, acquired only after account locks if nested)
    """

    def __init__(
        self,
        bank_gateway: BankGateway | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._bank = bank_gateway
        self._clock = clock
        self._on_listener_error = on_listener_error
        self._accounts: dict[str, _Account] = {}
        self._registry_lock = threading.Lock()
        self._idem: dict[str, _IdemRecord] = {}
        self._pending_withdrawals: dict[str, _PendingWithdrawal] = {}
        self._pending_deposits: dict[str, tuple[str, int, str | None]] = {}
        self._idem_lock = threading.Lock()
        self._ledger: list[LedgerEntry] = []
        self._ledger_lock = threading.Lock()
        self._listeners: list[WalletListener] = []
        self._tx_seq = itertools.count(1)
        self._entry_seq = itertools.count(1)

    def create_account(self, account_id: str, currency: str = "USD") -> AccountSnapshot:
        if not account_id or not currency or account_id.startswith("SYSTEM_"):
            raise InvalidInputError("invalid account_id or currency")
        with self._registry_lock:
            if account_id in self._accounts:
                raise AccountExistsError(f"account '{account_id}' already exists")
            acct = _Account(account_id=account_id, currency=currency)
            self._accounts[account_id] = acct
            return acct.snapshot()

    def add_listener(self, listener: WalletListener) -> None:
        with self._registry_lock:
            self._listeners.append(listener)

    def get_account(self, account_id: str) -> AccountSnapshot:
        acct = self._get_account_obj(account_id)
        with acct.lock:
            return acct.snapshot()

    def statement(self, account_id: str) -> list[LedgerEntry]:
        _ = self._get_account_obj(account_id)
        with self._ledger_lock:
            return [e for e in self._ledger if e.account_id == account_id]

    def verify_ledger_invariant(self, currency: str) -> bool:
        """Double-entry invariant: sum of all ledger deltas in a currency must equal 0."""
        with self._ledger_lock:
            return sum(e.delta_minor for e in self._ledger if e.currency == currency) == 0

    def _get_account_obj(self, account_id: str) -> _Account:
        with self._registry_lock:
            acct = self._accounts.get(account_id)
            if acct is None:
                raise AccountNotFoundError(f"account '{account_id}' not found")
            return acct

    def _snapshot_listeners(self) -> list[WalletListener]:
        with self._registry_lock:
            return list(self._listeners)

    def _notify(self, receipt: TransactionReceipt) -> None:
        for listener in self._snapshot_listeners():
            try:
                listener(receipt)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def _reserve_idem(
        self,
        key: str | None,
        fingerprint: tuple[object, ...],
        tx_prefix: str,
    ) -> tuple[str, TransactionReceipt | None]:
        """Return (tx_id, existing_receipt_or_None). Reserves key as IN_PROGRESS if new."""
        if key is None:
            return f"{tx_prefix}-{next(self._tx_seq)}", None
        with self._idem_lock:
            seen = self._idem.get(key)
            if seen is not None:
                if seen.fingerprint != fingerprint:
                    raise IdempotencyConflictError(
                        f"idempotency_key '{key}' reused with different parameters"
                    )
                if seen.status is IdemStatus.COMPLETED and seen.receipt is not None:
                    return seen.tx_id, seen.receipt
                if seen.status is IdemStatus.UNKNOWN:
                    raise BankOutcomeUnknownError(
                        f"transaction '{seen.tx_id}' is UNKNOWN; reconcile before retrying"
                    )
                raise OperationInProgressError(f"transaction '{seen.tx_id}' is already in progress")
            tx_id = f"{tx_prefix}-{next(self._tx_seq)}"
            self._idem[key] = _IdemRecord(fingerprint=fingerprint, status=IdemStatus.IN_PROGRESS, tx_id=tx_id)
            return tx_id, None

    def _complete_idem(self, key: str | None, receipt: TransactionReceipt) -> None:
        if key is None:
            return
        with self._idem_lock:
            rec = self._idem.get(key)
            if rec is not None:
                rec.status = IdemStatus.COMPLETED
                rec.receipt = receipt

    def _release_idem(self, key: str | None, tx_id: str) -> None:
        if key is None:
            return
        with self._idem_lock:
            rec = self._idem.get(key)
            if rec is not None and rec.tx_id == tx_id:
                del self._idem[key]

    def _append_double_entry(
        self,
        tx_id: str,
        debit_account: str,
        credit_account: str,
        currency: str,
        amount_minor: int,
        kind: TxKind,
        ts: float,
    ) -> None:
        with self._ledger_lock:
            self._ledger.append(
                LedgerEntry(next(self._entry_seq), tx_id, debit_account, currency, -amount_minor, kind, ts)
            )
            self._ledger.append(
                LedgerEntry(next(self._entry_seq), tx_id, credit_account, currency, amount_minor, kind, ts)
            )

    def deposit(
        self,
        account_id: str,
        amount_minor: int,
        idempotency_key: str | None = None,
    ) -> TransactionReceipt:
        _validate_amount(amount_minor)
        _validate_idem_key(idempotency_key)
        acct = self._get_account_obj(account_id)
        fp: tuple[object, ...] = ("deposit", account_id, amount_minor)
        tx_id, existing = self._reserve_idem(idempotency_key, fp, "dep")
        if existing is not None:
            return existing

        try:
            if self._bank is not None:
                # External bank pull runs strictly outside all locks
                try:
                    res = self._bank.pull_funds(tx_id, account_id, amount_minor, acct.currency)
                except Exception as exc:
                    with self._idem_lock:
                        # One lock hold for both writes, so a fast reconcile cannot land in between.
                        self._pending_deposits[tx_id] = (account_id, amount_minor, idempotency_key)
                        if idempotency_key is not None and idempotency_key in self._idem:
                            self._idem[idempotency_key].status = IdemStatus.UNKNOWN
                    raise BankOutcomeUnknownError(
                        f"deposit '{tx_id}' bank outcome unknown; do not retry blindly"
                    ) from exc
                if not res.ok:
                    self._release_idem(idempotency_key, tx_id)
                    raise BankDeclinedError(res.reason or "deposit declined by bank")

            ts = self._clock()
            clearing = f"SYSTEM_BANK:{acct.currency}"
            with acct.lock:
                acct.available_minor += amount_minor
                self._append_double_entry(
                    tx_id, clearing, account_id, acct.currency, amount_minor, TxKind.DEPOSIT, ts
                )
            receipt = TransactionReceipt(
                tx_id=tx_id,
                kind=TxKind.DEPOSIT,
                currency=acct.currency,
                amount_minor=amount_minor,
                from_account=clearing,
                to_account=account_id,
                timestamp=ts,
            )
            self._complete_idem(idempotency_key, receipt)
        except (BankOutcomeUnknownError, BankDeclinedError):
            raise
        except Exception:
            self._release_idem(idempotency_key, tx_id)
            raise

        self._notify(receipt)
        return receipt


    def reconcile_deposit(self, tx_id: str, actually_pulled: bool) -> TransactionReceipt | None:
        """Settle a deposit whose bank call timed out, after checking with the bank."""
        with self._idem_lock:
            pending = self._pending_deposits.pop(tx_id, None)
        if pending is None:
            raise InvalidStateError(f"deposit '{tx_id}' is not pending reconciliation")
        account_id, amount_minor, key = pending
        if not actually_pulled:
            self._release_idem(key, tx_id)
            return None
        acct = self._get_account_obj(account_id)
        ts = self._clock()
        clearing = f"SYSTEM_BANK:{acct.currency}"
        with acct.lock:
            acct.available_minor += amount_minor
            self._append_double_entry(
                tx_id, clearing, account_id, acct.currency, amount_minor, TxKind.DEPOSIT, ts
            )
        receipt = TransactionReceipt(
            tx_id=tx_id, kind=TxKind.DEPOSIT, currency=acct.currency, amount_minor=amount_minor,
            from_account=clearing, to_account=account_id, timestamp=ts,
        )
        self._complete_idem(key, receipt)
        self._notify(receipt)
        return receipt

    def transfer(
        self,
        from_account_id: str,
        to_account_id: str,
        amount_minor: int,
        idempotency_key: str | None = None,
    ) -> TransactionReceipt:
        _validate_amount(amount_minor)
        _validate_idem_key(idempotency_key)
        if from_account_id == to_account_id:
            raise InvalidInputError("cannot transfer to the same account")

        src = self._get_account_obj(from_account_id)
        dst = self._get_account_obj(to_account_id)
        if src.currency != dst.currency:
            raise CurrencyMismatchError(f"cannot transfer {src.currency} to {dst.currency}")

        fp: tuple[object, ...] = ("transfer", from_account_id, to_account_id, amount_minor)
        tx_id, existing = self._reserve_idem(idempotency_key, fp, "trf")
        if existing is not None:
            return existing

        # Canonical lock ordering prevents A->B vs B->A deadlocks
        first, second = (src, dst) if src.account_id < dst.account_id else (dst, src)
        try:
            with first.lock:
                with second.lock:
                    if src.available_minor < amount_minor:
                        raise InsufficientFundsError(
                            f"account '{from_account_id}' has {src.available_minor}, needs {amount_minor}"
                        )
                    ts = self._clock()
                    src.available_minor -= amount_minor
                    dst.available_minor += amount_minor
                    self._append_double_entry(
                        tx_id, from_account_id, to_account_id, src.currency, amount_minor, TxKind.TRANSFER, ts
                    )
            receipt = TransactionReceipt(
                tx_id=tx_id,
                kind=TxKind.TRANSFER,
                currency=src.currency,
                amount_minor=amount_minor,
                from_account=from_account_id,
                to_account=to_account_id,
                timestamp=ts,
            )
            self._complete_idem(idempotency_key, receipt)
        except Exception:
            self._release_idem(idempotency_key, tx_id)
            raise

        self._notify(receipt)
        return receipt

    def withdraw_to_bank(
        self,
        account_id: str,
        amount_minor: int,
        bank_ref: str,
        idempotency_key: str | None = None,
    ) -> TransactionReceipt:
        """Hold funds atomically, call bank outside locks, settle or hold UNKNOWN on timeout."""
        _validate_amount(amount_minor)
        _validate_idem_key(idempotency_key)
        if not bank_ref:
            raise InvalidInputError("bank_ref must be non-empty")
        if self._bank is None:
            raise InvalidStateError("no bank gateway configured for withdrawals")

        acct = self._get_account_obj(account_id)
        fp: tuple[object, ...] = ("withdraw", account_id, amount_minor, bank_ref)
        tx_id, existing = self._reserve_idem(idempotency_key, fp, "wdr")
        if existing is not None:
            return existing

        # Phase 1: atomic balance check + hold under acct.lock
        try:
            with acct.lock:
                if acct.available_minor < amount_minor:
                    raise InsufficientFundsError(
                        f"account '{account_id}' has {acct.available_minor}, needs {amount_minor}"
                    )
                acct.available_minor -= amount_minor
                acct.held_minor += amount_minor
        except Exception:
            self._release_idem(idempotency_key, tx_id)
            raise

        # Phase 2: external bank payout strictly outside all locks
        try:
            bank_res = self._bank.payout(tx_id, account_id, amount_minor, acct.currency, bank_ref)
        except Exception as exc:
            # Timeout/ambiguous error: KEEP funds in held_minor until reconciled!
            with self._idem_lock:
                self._pending_withdrawals[tx_id] = _PendingWithdrawal(
                    tx_id, account_id, acct.currency, amount_minor, bank_ref, idempotency_key
                )
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = IdemStatus.UNKNOWN
            raise BankOutcomeUnknownError(
                f"withdrawal '{tx_id}' bank outcome unknown; {amount_minor} remains held"
            ) from exc

        # Phase 3: settle or release hold based on definitive bank response
        if not bank_res.ok:
            with acct.lock:
                acct.held_minor -= amount_minor
                acct.available_minor += amount_minor
            self._release_idem(idempotency_key, tx_id)
            raise BankDeclinedError(bank_res.reason or "bank payout declined")

        ts = self._clock()
        clearing = f"SYSTEM_BANK:{acct.currency}"
        with acct.lock:
            acct.held_minor -= amount_minor
            self._append_double_entry(
                tx_id, account_id, clearing, acct.currency, amount_minor, TxKind.WITHDRAWAL, ts
            )
        receipt = TransactionReceipt(
            tx_id=tx_id,
            kind=TxKind.WITHDRAWAL,
            currency=acct.currency,
            amount_minor=amount_minor,
            from_account=account_id,
            to_account=clearing,
            timestamp=ts,
        )
        self._complete_idem(idempotency_key, receipt)
        self._notify(receipt)
        return receipt

    def reconcile_withdrawal(self, tx_id: str, actually_paid: bool) -> TransactionReceipt | None:
        """Settle a timed-out withdrawal once the bank's actual outcome is confirmed."""
        with self._idem_lock:
            pending = self._pending_withdrawals.pop(tx_id, None)
        if pending is None:
            raise InvalidStateError(f"withdrawal '{tx_id}' is not pending reconciliation")

        acct = self._get_account_obj(pending.account_id)
        if not actually_paid:
            with acct.lock:
                acct.held_minor -= pending.amount_minor
                acct.available_minor += pending.amount_minor
            self._release_idem(pending.idempotency_key, tx_id)
            return None

        ts = self._clock()
        clearing = f"SYSTEM_BANK:{pending.currency}"
        with acct.lock:
            acct.held_minor -= pending.amount_minor
            self._append_double_entry(
                tx_id, pending.account_id, clearing, pending.currency,
                pending.amount_minor, TxKind.WITHDRAWAL, ts,
            )
        receipt = TransactionReceipt(
            tx_id=tx_id,
            kind=TxKind.WITHDRAWAL,
            currency=pending.currency,
            amount_minor=pending.amount_minor,
            from_account=pending.account_id,
            to_account=clearing,
            timestamp=ts,
        )
        self._complete_idem(pending.idempotency_key, receipt)
        self._notify(receipt)
        return receipt


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Bank:
        def pull_funds(self, tx_id: str, account_id: str, amount_minor: int, currency: str) -> BankResult:
            raise TimeoutError("no answer")

        def payout(
            self, tx_id: str, account_id: str, amount_minor: int, currency: str, bank_ref: str
        ) -> BankResult:
            return BankResult(ok=True)

    wallet = DigitalWalletService(Bank())
    wallet.create_account("a")
    try:
        wallet.deposit("a", 5, "k")
    except BankOutcomeUnknownError:
        pass
    (pending_tx,) = wallet._pending_deposits
    wallet.reconcile_deposit(pending_tx, actually_pulled=True)
    assert wallet.deposit("a", 5, "k").tx_id == pending_tx  # retry is now safe
    assert wallet.get_account("a").available_minor == 5
    assert wallet.verify_ledger_invariant("USD")

    # Once a pending deposit is visible, its key must already say UNKNOWN. Otherwise a fast
    # reconcile finishes first and the late update turns a completed deposit back into UNKNOWN.
    class WatchedPending(dict[str, tuple[str, int, str | None]]):
        def pop(self, tx_id: str, default: Any = None) -> Any:
            seen_status.append(raced._idem["fast"].status)
            return super().pop(tx_id, default)

    class FastReconcileLock:
        """Runs reconcile_deposit() right after the lock that published the pending deposit is released."""

        def __init__(self) -> None:
            self._real = threading.Lock()

        def __enter__(self) -> None:
            self._real.acquire()

        def __exit__(self, *_exc: object) -> None:
            self._real.release()
            if raced._pending_deposits and not seen_status:
                (tx_id,) = raced._pending_deposits
                raced.reconcile_deposit(tx_id, actually_pulled=True)

    seen_status: list[IdemStatus] = []
    raced = DigitalWalletService(Bank())
    raced.create_account("a")
    raced._pending_deposits = WatchedPending()
    raced._idem_lock = FastReconcileLock()  # type: ignore[assignment]
    try:
        raced.deposit("a", 5, "fast")
    except BankOutcomeUnknownError:
        pass
    assert seen_status == [IdemStatus.UNKNOWN]
    assert raced._idem["fast"].status is IdemStatus.COMPLETED
    assert raced.deposit("a", 5, "fast").amount_minor == 5
    assert raced.get_account("a").available_minor == 5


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

    class FakeBankGateway:
        def __init__(self, svc_ref: list[DigitalWalletService]) -> None:
            self.payout_mode = "ok"
            self.payouts: list[tuple[str, int]] = []
            self._svc_ref = svc_ref
            self.last_tx_id: str | None = None

        def pull_funds(self, tx_id: str, account_id: str, amount_minor: int, currency: str) -> BankResult:
            del account_id, amount_minor, currency
            if self._svc_ref:
                s = self._svc_ref[0]
                assert not _is_held_here(s._idem_lock) and not _is_held_here(s._ledger_lock)
            self.last_tx_id = tx_id
            return BankResult(ok=True, bank_tx_id=f"bk-{tx_id}")

        def payout(
            self,
            tx_id: str,
            account_id: str,
            amount_minor: int,
            currency: str,
            bank_ref: str,
        ) -> BankResult:
            del account_id, currency, bank_ref
            if self._svc_ref:
                s = self._svc_ref[0]
                assert not _is_held_here(s._idem_lock) and not _is_held_here(s._ledger_lock)
            self.last_tx_id = tx_id
            if self.payout_mode == "timeout":
                raise TimeoutError("bank rail timed out")
            if self.payout_mode == "decline":
                return BankResult(ok=False, reason="invalid IBAN")
            self.payouts.append((tx_id, amount_minor))
            return BankResult(ok=True, bank_tx_id=f"po-{tx_id}")

    svc_ref: list[DigitalWalletService] = []
    bank = FakeBankGateway(svc_ref)
    listener_errors: list[Exception] = []
    receipts: list[TransactionReceipt] = []
    wallet = DigitalWalletService(
        bank_gateway=bank,
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    svc_ref.append(wallet)

    def bad_webhook(_r: TransactionReceipt) -> None:
        assert not _is_held_here(wallet._idem_lock) and not _is_held_here(wallet._ledger_lock)
        raise RuntimeError("webhook delivery failed")

    wallet.add_listener(bad_webhook)
    wallet.add_listener(lambda r: receipts.append(r))

    wallet.create_account("alice", "USD")
    wallet.create_account("bob", "USD")
    wallet.create_account("euro_user", "EUR")

    print("=== 1. Deposit, idempotent transfer, mismatch rejection, and isolated listeners ===")
    wallet.deposit("alice", 10_000, idempotency_key="dep-1")
    wallet.deposit("alice", 10_000, idempotency_key="dep-1")  # duplicate retry -> no double deposit
    assert wallet.get_account("alice").available_minor == 10_000

    t1 = wallet.transfer("alice", "bob", 2_500, idempotency_key="trf-1")
    t2 = wallet.transfer("alice", "bob", 2_500, idempotency_key="trf-1")  # exact retry
    assert t1 == t2
    assert wallet.get_account("alice").available_minor == 7_500
    assert wallet.get_account("bob").available_minor == 2_500
    rejects(IdempotencyConflictError, lambda: wallet.transfer("alice", "bob", 3_000, idempotency_key="trf-1"))
    rejects(CurrencyMismatchError, lambda: wallet.transfer("alice", "euro_user", 100))
    assert wallet.verify_ledger_invariant("USD") is True
    assert len(listener_errors) == 2 and len(receipts) == 2

    print("=== 2. Bank payout timeout holds funds (no double-spend), allows other spend, & reconciles ===")
    bank.payout_mode = "timeout"
    rejects(
        BankOutcomeUnknownError,
        lambda: wallet.withdraw_to_bank("alice", 5_000, "ACCT-99", idempotency_key="wdr-1"),
    )
    timed_out_tx = bank.last_tx_id
    assert timed_out_tx is not None
    # 5,000 is held; 2,500 remains available
    snap_a = wallet.get_account("alice")
    assert snap_a.available_minor == 2_500 and snap_a.held_minor == 5_000
    # Retrying the timed-out idempotency key refuses to double-pay
    rejects(
        BankOutcomeUnknownError,
        lambda: wallet.withdraw_to_bank("alice", 5_000, "ACCT-99", idempotency_key="wdr-1"),
    )
    # Alice cannot double-spend the held 5,000, but CAN transfer from her remaining 2,500
    rejects(InsufficientFundsError, lambda: wallet.transfer("alice", "bob", 3_000))
    wallet.transfer("alice", "bob", 1_000)
    assert wallet.get_account("alice").available_minor == 1_500
    # Reconcile as NOT paid by bank -> releases 5,000 back to available
    assert wallet.reconcile_withdrawal(timed_out_tx, actually_paid=False) is None
    assert wallet.get_account("alice").available_minor == 6_500
    assert wallet.get_account("alice").held_minor == 0
    # Reconcile another timed-out withdrawal as PAID by bank -> settles ledger cleanly
    rejects(
        BankOutcomeUnknownError,
        lambda: wallet.withdraw_to_bank("alice", 2_000, "ACCT-99", idempotency_key="wdr-2"),
    )
    settled = wallet.reconcile_withdrawal(bank.last_tx_id, actually_paid=True)
    assert settled is not None and wallet.get_account("alice").available_minor == 4_500
    assert wallet.get_account("alice").held_minor == 0
    assert wallet.verify_ledger_invariant("USD") is True

    print("=== 3. Concurrency: 40 opposing A<->B transfers (deadlock-free + exact balance conservation) ===")
    w_conc = DigitalWalletService()
    w_conc.create_account("A", "USD")
    w_conc.create_account("B", "USD")
    w_conc.deposit("A", 100_000)
    w_conc.deposit("B", 100_000)
    barrier = threading.Barrier(40)

    def move(i: int) -> None:
        barrier.wait()
        src, dst = ("A", "B") if i % 2 == 0 else ("B", "A")
        for step in range(20):
            w_conc.transfer(src, dst, 100, idempotency_key=f"c-{i}-{step}")

    threads = [threading.Thread(target=move, args=(i,)) for i in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert w_conc.get_account("A").available_minor == 100_000
    assert w_conc.get_account("B").available_minor == 100_000
    assert w_conc.verify_ledger_invariant("USD") is True
    assert sum(e.delta_minor for e in w_conc.statement("A")) == 100_000

    print("Digital Wallet & Double-Entry Ledger verified!")
    _check_review_fixes()
