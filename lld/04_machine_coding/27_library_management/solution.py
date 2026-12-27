"""
Library Management System - SDE-III Machine Coding Solution

Highlights:
- Separates catalog metadata (Book by ISBN) from physical inventory (BookCopy by barcode).
- Atomic checkout, return, renewal, and FIFO reservation waitlist with lazy pickup-hold expiry
  (no background sweeper thread needed).
- Pluggable FineStrategy (integer minor units) and external FinePaymentGateway executed strictly
  outside the library lock, with idempotency keys and unknown-payment reconciliation.
- Fault-isolated notification listeners notified outside locks when reserved books become ready
  or loans change state.
"""

from __future__ import annotations

import itertools
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class LibraryError(Exception):
    """Base error for the library management system."""


class InvalidInputError(LibraryError):
    """Raised on empty strings, booleans, NaN, or invalid numeric inputs."""


class NotFoundError(LibraryError):
    """Raised when a book, copy, member, or loan does not exist."""


class DuplicateError(LibraryError):
    """Raised on duplicate ISBN, barcode, member ID, or active reservation."""


class CopyUnavailableError(LibraryError):
    """Raised when no copy is available for checkout (or copy is held for someone else)."""


class BorrowLimitExceededError(LibraryError):
    """Raised when a member reaches max active loans or exceeds unpaid fine limit."""


class RenewalDeniedError(LibraryError):
    """Raised when a loan is overdue, hit max renewals, or has a waiting reservation."""


class InvalidStateError(LibraryError):
    """Raised on an illegal copy, loan, or payment state transition."""


class IdempotencyConflictError(LibraryError):
    """Raised when an idempotency_key is reused with different parameters."""


class PaymentDeclinedError(LibraryError):
    """Raised when the fine payment gateway declines a payment."""


class PaymentOutcomeUnknownError(LibraryError):
    """Raised when fine payment timed out; reconcile `payment_id` before retrying."""

    def __init__(self, payment_id: str, detail: str) -> None:
        super().__init__(f"fine payment '{payment_id}' {detail}")
        self.payment_id = payment_id


# ---------------------------------------------------------------------------
# Enums & Immutable Models
# ---------------------------------------------------------------------------


class CopyStatus(Enum):
    AVAILABLE = auto()
    LOANED = auto()
    RESERVED = auto()
    LOST = auto()


class EventKind(Enum):
    CHECKED_OUT = auto()
    RETURNED = auto()
    RESERVATION_READY = auto()
    FINE_PAID = auto()


@dataclass(frozen=True)
class Book:
    isbn: str
    title: str
    author: str
    subject: str

    def __post_init__(self) -> None:
        for field_name, val in (
            ("isbn", self.isbn),
            ("title", self.title),
            ("author", self.author),
            ("subject", self.subject),
        ):
            if not isinstance(val, str) or not val.strip():
                raise InvalidInputError(f"{field_name} must be a non-empty string")


@dataclass(frozen=True)
class BookCopySnapshot:
    barcode: str
    isbn: str
    status: CopyStatus
    reserved_for: str | None = None
    hold_expires_at: float | None = None


@dataclass(frozen=True)
class MemberSnapshot:
    member_id: str
    name: str
    max_books: int
    active_loans: int
    unpaid_fine_minor: int
    active: bool


@dataclass(frozen=True)
class Loan:
    loan_id: str
    barcode: str
    isbn: str
    member_id: str
    checked_out_at: float
    due_at: float
    returned_at: float | None = None
    fine_minor: int = 0
    renewals: int = 0


@dataclass(frozen=True)
class LibraryEvent:
    kind: EventKind
    member_id: str
    detail: str


@dataclass(frozen=True)
class PaymentResult:
    ok: bool
    tx_id: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Protocols & Strategies
# ---------------------------------------------------------------------------


class FineStrategy(Protocol):
    def calculate_minor(self, due_at: float, returned_at: float) -> int: ...


class DailyFineStrategy:
    """Charges integer minor units per started overdue day, with an optional cap."""

    def __init__(self, per_day_minor: int = 100, max_fine_minor: int | None = None) -> None:
        if isinstance(per_day_minor, bool) or not isinstance(per_day_minor, int) or per_day_minor < 0:
            raise InvalidInputError("per_day_minor must be an integer >= 0")
        if max_fine_minor is not None and (
            isinstance(max_fine_minor, bool) or not isinstance(max_fine_minor, int) or max_fine_minor < 0
        ):
            raise InvalidInputError("max_fine_minor must be an integer >= 0")
        self._per_day = per_day_minor
        self._cap = max_fine_minor

    def calculate_minor(self, due_at: float, returned_at: float) -> int:
        overdue_s = returned_at - due_at
        if overdue_s <= 0:
            return 0
        days = math.ceil(overdue_s / 86_400.0)
        fine = days * self._per_day
        return min(fine, self._cap) if self._cap is not None else fine


class FinePaymentGateway(Protocol):
    def charge(self, payment_id: str, member_id: str, amount_minor: int) -> PaymentResult: ...


LibraryListener = Callable[[LibraryEvent], None]
ListenerErrorHook = Callable[[LibraryListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State
# ---------------------------------------------------------------------------


@dataclass
class _CopyRecord:
    barcode: str
    isbn: str
    status: CopyStatus = CopyStatus.AVAILABLE
    current_loan_id: str | None = None
    reserved_for: str | None = None
    hold_expires_at: float | None = None

    def snapshot(self) -> BookCopySnapshot:
        return BookCopySnapshot(
            barcode=self.barcode,
            isbn=self.isbn,
            status=self.status,
            reserved_for=self.reserved_for,
            hold_expires_at=self.hold_expires_at,
        )


@dataclass
class _MemberRecord:
    member_id: str
    name: str
    max_books: int
    active: bool = True
    active_loan_ids: set[str] | None = None
    unpaid_fine_minor: int = 0
    paying_minor: int = 0  # sent to the gateway, result not settled yet

    def __post_init__(self) -> None:
        if self.active_loan_ids is None:
            self.active_loan_ids = set()

    def snapshot(self) -> MemberSnapshot:
        assert self.active_loan_ids is not None
        return MemberSnapshot(
            member_id=self.member_id,
            name=self.name,
            max_books=self.max_books,
            active_loans=len(self.active_loan_ids),
            unpaid_fine_minor=self.unpaid_fine_minor,
            active=self.active,
        )


@dataclass
class _LoanRecord:
    loan_id: str
    barcode: str
    isbn: str
    member_id: str
    checked_out_at: float
    due_at: float
    returned_at: float | None = None
    fine_minor: int = 0
    renewals: int = 0

    def snapshot(self) -> Loan:
        return Loan(
            loan_id=self.loan_id,
            barcode=self.barcode,
            isbn=self.isbn,
            member_id=self.member_id,
            checked_out_at=self.checked_out_at,
            due_at=self.due_at,
            returned_at=self.returned_at,
            fine_minor=self.fine_minor,
            renewals=self.renewals,
        )


@dataclass
class _FinePaymentRecord:
    payment_id: str
    member_id: str
    amount_minor: int
    idempotency_key: str | None
    status: str  # IN_PROGRESS | COMPLETED | UNKNOWN


# ---------------------------------------------------------------------------
# Library Service
# ---------------------------------------------------------------------------


class LibraryService:
    def __init__(
        self,
        fine_strategy: FineStrategy | None = None,
        payment_gateway: FinePaymentGateway | None = None,
        loan_period_s: float = 14 * 86_400.0,
        reservation_hold_s: float = 3 * 86_400.0,
        max_renewals: int = 2,
        max_unpaid_fine_minor: int = 1_000,
        clock: Callable[[], float] = time.time,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        for name, val in (("loan_period_s", loan_period_s), ("reservation_hold_s", reservation_hold_s)):
            if isinstance(val, bool) or not (math.isfinite(val) and val > 0):
                raise InvalidInputError(f"{name} must be a finite positive number")
        if isinstance(max_renewals, bool) or not isinstance(max_renewals, int) or max_renewals < 0:
            raise InvalidInputError("max_renewals must be an integer >= 0")
        if (
            isinstance(max_unpaid_fine_minor, bool)
            or not isinstance(max_unpaid_fine_minor, int)
            or max_unpaid_fine_minor < 0
        ):
            raise InvalidInputError("max_unpaid_fine_minor must be an integer >= 0")

        self._fine_strategy: FineStrategy = fine_strategy or DailyFineStrategy()
        self._payment = payment_gateway
        self._loan_period_s = loan_period_s
        self._reservation_hold_s = reservation_hold_s
        self._max_renewals = max_renewals
        self._max_unpaid_fine_minor = max_unpaid_fine_minor
        self._clock = clock
        self._on_listener_error = on_listener_error

        self._books: dict[str, Book] = {}
        self._copies: dict[str, _CopyRecord] = {}
        self._copies_by_isbn: dict[str, list[str]] = {}
        self._members: dict[str, _MemberRecord] = {}
        self._loans: dict[str, _LoanRecord] = {}
        self._waitlists: dict[str, deque[str]] = {}  # isbn -> FIFO member_ids
        self._checkout_idem: dict[str, tuple[tuple[object, ...], str]] = {}
        self._fine_idem: dict[str, tuple[tuple[object, ...], _FinePaymentRecord]] = {}
        self._unknown_payments: dict[str, _FinePaymentRecord] = {}
        self._listeners: list[LibraryListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    @contextmanager
    def _transaction(self) -> Iterator[list[LibraryEvent]]:
        """Hold the lock, then send the collected events after releasing it.

        Events are sent even if the caller's request is refused: an expired hold may already have
        given the book to the next member, who must hear about it.
        """
        events: list[LibraryEvent] = []
        listeners: list[LibraryListener] = []
        try:
            with self._lock:
                listeners = list(self._listeners)
                yield events
        finally:
            self._notify_all(events, listeners)

    def add_book(self, book: Book) -> None:
        with self._lock:
            if book.isbn in self._books:
                raise DuplicateError(f"ISBN '{book.isbn}' already registered")
            self._books[book.isbn] = book
            self._copies_by_isbn[book.isbn] = []
            self._waitlists[book.isbn] = deque()

    def add_copy(self, isbn: str, barcode: str) -> BookCopySnapshot:
        if not isinstance(barcode, str) or not barcode.strip():
            raise InvalidInputError("barcode must be non-empty")
        with self._transaction() as events:
            if isbn not in self._books:
                raise NotFoundError(f"ISBN '{isbn}' not found")
            if barcode in self._copies:
                raise DuplicateError(f"barcode '{barcode}' already exists")
            copy_rec = _CopyRecord(barcode=barcode, isbn=isbn)
            self._copies[barcode] = copy_rec
            self._copies_by_isbn[isbn].append(barcode)
            self._assign_to_waitlist_if_any_locked(copy_rec, events)
            return copy_rec.snapshot()

    def register_member(self, member_id: str, name: str, max_books: int = 5) -> MemberSnapshot:
        if not isinstance(member_id, str) or not member_id.strip():
            raise InvalidInputError("member_id must be non-empty")
        if not isinstance(name, str) or not name.strip():
            raise InvalidInputError("name must be non-empty")
        if isinstance(max_books, bool) or not isinstance(max_books, int) or max_books <= 0:
            raise InvalidInputError("max_books must be a positive integer")
        with self._lock:
            if member_id in self._members:
                raise DuplicateError(f"member '{member_id}' already registered")
            rec = _MemberRecord(member_id=member_id, name=name, max_books=max_books)
            self._members[member_id] = rec
            return rec.snapshot()

    def add_listener(self, listener: LibraryListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def search(
        self,
        title: str | None = None,
        author: str | None = None,
        subject: str | None = None,
    ) -> list[Book]:
        t = title.lower() if title is not None else None
        a = author.lower() if author is not None else None
        s = subject.lower() if subject is not None else None
        with self._lock:
            books = list(self._books.values())
        return sorted(
            (
                b
                for b in books
                if (t is None or t in b.title.lower())
                and (a is None or a in b.author.lower())
                and (s is None or s in b.subject.lower())
            ),
            key=lambda b: (b.title, b.isbn),
        )

    def get_member(self, member_id: str) -> MemberSnapshot:
        with self._lock:
            return self._require_member_locked(member_id).snapshot()

    def get_copy(self, barcode: str) -> BookCopySnapshot:
        with self._transaction() as events:
            copy_rec = self._require_copy_locked(barcode)
            self._expire_hold_if_needed_locked(copy_rec, events)
            return copy_rec.snapshot()

    def checkout(
        self,
        member_id: str,
        isbn: str,
        barcode: str | None = None,
        idempotency_key: str | None = None,
    ) -> Loan:
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise InvalidInputError("idempotency_key must be non-empty when provided")
        fingerprint: tuple[object, ...] = (member_id, isbn, barcode)

        with self._transaction() as events:
            if idempotency_key is not None:
                seen = self._checkout_idem.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fingerprint:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different details"
                        )
                    return self._loans[seen[1]].snapshot()

            member = self._require_member_locked(member_id)
            if not member.active:
                raise InvalidStateError(f"member '{member_id}' is inactive")
            if isbn not in self._books:
                raise NotFoundError(f"ISBN '{isbn}' not found")

            # Lazily expire stale reservation holds on this ISBN before picking a copy
            for bc in self._copies_by_isbn[isbn]:
                self._expire_hold_if_needed_locked(self._copies[bc], events)

            assert member.active_loan_ids is not None
            if len(member.active_loan_ids) >= member.max_books:
                raise BorrowLimitExceededError(f"member '{member_id}' reached borrow limit {member.max_books}")
            if member.unpaid_fine_minor > self._max_unpaid_fine_minor:
                raise BorrowLimitExceededError(
                    f"member '{member_id}' has unpaid fines {member.unpaid_fine_minor}"
                )

            chosen = self._select_copy_for_checkout_locked(member_id, isbn, barcode)
            if chosen is None:
                raise CopyUnavailableError(f"no copy of '{isbn}' available for member '{member_id}'")

            now = self._clock()
            lid = f"loan-{next(self._seq)}"
            loan = _LoanRecord(
                loan_id=lid,
                barcode=chosen.barcode,
                isbn=isbn,
                member_id=member_id,
                checked_out_at=now,
                due_at=now + self._loan_period_s,
            )
            chosen.status = CopyStatus.LOANED
            chosen.current_loan_id = lid
            chosen.reserved_for = None
            chosen.hold_expires_at = None
            self._loans[lid] = loan
            member.active_loan_ids.add(lid)
            if idempotency_key is not None:
                self._checkout_idem[idempotency_key] = (fingerprint, lid)

            events.append(LibraryEvent(EventKind.CHECKED_OUT, member_id, f"{isbn}:{chosen.barcode}"))
            # The member may have taken another copy than the one held for them.
            self._release_hold_locked(member_id, isbn, events)
            return loan.snapshot()

    def return_book(self, barcode: str) -> Loan:
        """Return a loaned copy, compute fine outside lock, and promote next waiting reservation."""
        with self._lock:
            copy_rec = self._require_copy_locked(barcode)
            if copy_rec.status is not CopyStatus.LOANED or copy_rec.current_loan_id is None:
                raise InvalidStateError(f"copy '{barcode}' is {copy_rec.status.name}, not LOANED")
            loan_id = copy_rec.current_loan_id
            due_at = self._loans[loan_id].due_at
            returned_at = self._clock()

        # Caller-supplied FineStrategy executes strictly outside self._lock
        fine_minor = self._fine_strategy.calculate_minor(due_at, returned_at)
        if isinstance(fine_minor, bool) or not isinstance(fine_minor, int) or fine_minor < 0:
            raise InvalidInputError(f"fine strategy returned invalid amount {fine_minor!r}")

        with self._transaction() as events:
            copy_rec = self._require_copy_locked(barcode)
            if copy_rec.status is not CopyStatus.LOANED or copy_rec.current_loan_id != loan_id:
                # Another thread already returned this loan while fine was being computed
                return self._loans[loan_id].snapshot()
            loan = self._loans[loan_id]
            member = self._members[loan.member_id]
            assert member.active_loan_ids is not None

            loan.returned_at = returned_at
            loan.fine_minor = fine_minor
            member.active_loan_ids.discard(loan_id)
            member.unpaid_fine_minor += fine_minor

            copy_rec.current_loan_id = None
            copy_rec.status = CopyStatus.AVAILABLE
            events.append(LibraryEvent(EventKind.RETURNED, loan.member_id, f"{loan.isbn}:{barcode}"))
            self._assign_to_waitlist_if_any_locked(copy_rec, events)
            return loan.snapshot()

    def renew(self, loan_id: str) -> Loan:
        with self._lock:
            loan = self._loans.get(loan_id)
            if loan is None:
                raise NotFoundError(f"loan '{loan_id}' not found")
            if loan.returned_at is not None:
                raise InvalidStateError(f"loan '{loan_id}' is already returned")
            now = self._clock()
            if now > loan.due_at:
                raise RenewalDeniedError("cannot renew an overdue loan")
            if loan.renewals >= self._max_renewals:
                raise RenewalDeniedError(f"loan '{loan_id}' reached max renewals ({self._max_renewals})")
            if self._waitlists[loan.isbn]:
                raise RenewalDeniedError(f"ISBN '{loan.isbn}' has pending member reservations")
            loan.renewals += 1
            loan.due_at += self._loan_period_s
            return loan.snapshot()

    def reserve_book(self, member_id: str, isbn: str) -> int:
        """Join the FIFO reservation queue for `isbn`. Returns 1-based queue position (0 if copy held now)."""
        with self._transaction() as events:
            member = self._require_member_locked(member_id)
            if not member.active:
                raise InvalidStateError(f"member '{member_id}' is inactive")
            if isbn not in self._books:
                raise NotFoundError(f"ISBN '{isbn}' not found")

            # Lazily expire any stale holds first
            for bc in self._copies_by_isbn[isbn]:
                self._expire_hold_if_needed_locked(self._copies[bc], events)

            # Reject if member already holds a reserved copy or is already in waitlist
            for bc in self._copies_by_isbn[isbn]:
                if self._copies[bc].reserved_for == member_id:
                    raise DuplicateError(f"member '{member_id}' already has a ready hold for '{isbn}'")
            queue = self._waitlists[isbn]
            if member_id in queue:
                raise DuplicateError(f"member '{member_id}' is already waiting for '{isbn}'")

            queue.append(member_id)
            self._offer_free_copies_locked(isbn, events)
            return queue.index(member_id) + 1 if member_id in queue else 0

    def mark_lost(self, barcode: str) -> BookCopySnapshot:
        """Mark a copy lost. Closes its loan; a member it was held for goes back to the front."""
        with self._transaction() as events:
            copy_rec = self._require_copy_locked(barcode)
            if copy_rec.status is CopyStatus.LOST:
                return copy_rec.snapshot()
            if copy_rec.status is CopyStatus.LOANED and copy_rec.current_loan_id is not None:
                loan = self._loans[copy_rec.current_loan_id]
                loan.returned_at = self._clock()
                member = self._members[loan.member_id]
                assert member.active_loan_ids is not None
                member.active_loan_ids.discard(loan.loan_id)
                copy_rec.current_loan_id = None
            # Do not run the normal expiry here: it would offer this lost copy to the next member.
            waiting_again = None if self._hold_expired_locked(copy_rec) else copy_rec.reserved_for
            copy_rec.status = CopyStatus.LOST
            copy_rec.reserved_for = None
            copy_rec.hold_expires_at = None
            if waiting_again is not None:
                self._waitlists[copy_rec.isbn].appendleft(waiting_again)
                self._offer_free_copies_locked(copy_rec.isbn, events)
            return copy_rec.snapshot()

    def cancel_reservation(self, member_id: str, isbn: str) -> bool:
        with self._transaction() as events:
            if isbn not in self._books:
                raise NotFoundError(f"ISBN '{isbn}' not found")
            for bc in self._copies_by_isbn[isbn]:
                self._expire_hold_if_needed_locked(self._copies[bc], events)
            queue = self._waitlists[isbn]
            if member_id in queue:
                queue.remove(member_id)
                return True
            return self._release_hold_locked(member_id, isbn, events)

    def deactivate_member(self, member_id: str) -> MemberSnapshot:
        """Close a membership: no loans may be open. Holds and waiting places are given up."""
        with self._transaction() as events:
            member = self._require_member_locked(member_id)
            if member.active_loan_ids:
                raise InvalidStateError(f"member '{member_id}' still has books on loan")
            member.active = False
            for isbn, queue in self._waitlists.items():
                if member_id in queue:
                    queue.remove(member_id)
                self._release_hold_locked(member_id, isbn, events)
            return member.snapshot()

    def pay_fine(
        self,
        member_id: str,
        amount_minor: int,
        idempotency_key: str | None = None,
    ) -> MemberSnapshot:
        """Pay down a member's unpaid fines; external FinePaymentGateway runs outside the lock."""
        if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
            raise InvalidInputError("amount_minor must be a positive integer")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fp: tuple[object, ...] = (member_id, amount_minor)
        with self._lock:
            member = self._require_member_locked(member_id)
            if idempotency_key is not None:
                seen = self._fine_idem.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different fine details"
                        )
                    if seen[1].status == "COMPLETED":
                        return member.snapshot()
                    raise PaymentOutcomeUnknownError(
                        seen[1].payment_id, f"is {seen[1].status}; reconcile first"
                    )

            if amount_minor > member.unpaid_fine_minor:
                raise InvalidInputError(
                    f"payment {amount_minor} exceeds unpaid fine {member.unpaid_fine_minor}"
                )
            if amount_minor > member.unpaid_fine_minor - member.paying_minor:
                # Another payment is running or unknown. Charging now could take the money twice.
                raise InvalidStateError(
                    f"{member.paying_minor} of the fine is already being paid; wait or reconcile first"
                )

            pid = f"fine-{next(self._seq)}"
            pay_rec = _FinePaymentRecord(pid, member_id, amount_minor, idempotency_key, "IN_PROGRESS")
            if idempotency_key is not None:
                self._fine_idem[idempotency_key] = (fp, pay_rec)

            if self._payment is None:
                member.unpaid_fine_minor -= amount_minor
                pay_rec.status = "COMPLETED"
                snap = member.snapshot()
                listeners = list(self._listeners)
                need_gateway = False
            else:
                member.paying_minor += amount_minor
                need_gateway = True

        if not need_gateway:
            self._notify_all([LibraryEvent(EventKind.FINE_PAID, member_id, f"{amount_minor}")], listeners)
            return snap

        assert self._payment is not None
        try:
            res = self._payment.charge(pid, member_id, amount_minor)
        except Exception as exc:
            with self._lock:
                pay_rec.status = "UNKNOWN"
                self._unknown_payments[pid] = pay_rec
            raise PaymentOutcomeUnknownError(pid, "has an unknown outcome") from exc

        with self._lock:
            if res.ok and res.tx_id:
                member.paying_minor -= amount_minor
                member.unpaid_fine_minor -= amount_minor
                pay_rec.status = "COMPLETED"
                snap = member.snapshot()
                listeners = list(self._listeners)
                outcome = "ok"
            elif not res.ok:
                member.paying_minor -= amount_minor
                if idempotency_key is not None and self._fine_idem.get(idempotency_key) == (fp, pay_rec):
                    del self._fine_idem[idempotency_key]
                outcome = "declined"
                reason = res.reason or "fine payment declined"
            else:
                pay_rec.status = "UNKNOWN"
                self._unknown_payments[pid] = pay_rec
                outcome = "unknown"

        if outcome == "declined":
            raise PaymentDeclinedError(reason)
        if outcome == "unknown":
            raise PaymentOutcomeUnknownError(pid, "got a malformed response")
        self._notify_all([LibraryEvent(EventKind.FINE_PAID, member_id, f"{amount_minor}")], listeners)
        return snap

    def reconcile_fine_payment(self, payment_id: str, actually_paid: bool) -> MemberSnapshot:
        with self._lock:
            pay_rec = self._unknown_payments.pop(payment_id, None)
            if pay_rec is None:
                raise InvalidStateError(f"payment '{payment_id}' is not pending reconciliation")
            member = self._members[pay_rec.member_id]
            member.paying_minor -= pay_rec.amount_minor
            if actually_paid:
                member.unpaid_fine_minor -= pay_rec.amount_minor
                pay_rec.status = "COMPLETED"
                listeners = list(self._listeners)
            else:
                if pay_rec.idempotency_key is not None:
                    seen = self._fine_idem.get(pay_rec.idempotency_key)
                    if seen is not None and seen[1] is pay_rec:
                        del self._fine_idem[pay_rec.idempotency_key]
                listeners = []
            snap = member.snapshot()
        if actually_paid:
            self._notify_all(
                [LibraryEvent(EventKind.FINE_PAID, pay_rec.member_id, f"{pay_rec.amount_minor}")],
                listeners,
            )
        return snap

    # -- Internal helpers --

    def _require_member_locked(self, member_id: str) -> _MemberRecord:
        m = self._members.get(member_id)
        if m is None:
            raise NotFoundError(f"member '{member_id}' not found")
        return m

    def _require_copy_locked(self, barcode: str) -> _CopyRecord:
        c = self._copies.get(barcode)
        if c is None:
            raise NotFoundError(f"copy '{barcode}' not found")
        return c

    def _select_copy_for_checkout_locked(
        self,
        member_id: str,
        isbn: str,
        barcode: str | None,
    ) -> _CopyRecord | None:
        if barcode is not None:
            c = self._require_copy_locked(barcode)
            if c.isbn != isbn:
                raise InvalidInputError(f"copy '{barcode}' belongs to ISBN '{c.isbn}', not '{isbn}'")
            if c.status is CopyStatus.AVAILABLE or (
                c.status is CopyStatus.RESERVED and c.reserved_for == member_id
            ):
                return c
            return None
        # Prefer a copy already RESERVED for this member, otherwise pick any AVAILABLE copy
        for bc in self._copies_by_isbn[isbn]:
            c = self._copies[bc]
            if c.status is CopyStatus.RESERVED and c.reserved_for == member_id:
                return c
        for bc in self._copies_by_isbn[isbn]:
            c = self._copies[bc]
            if c.status is CopyStatus.AVAILABLE:
                return c
        return None

    def _assign_to_waitlist_if_any_locked(
        self,
        copy_rec: _CopyRecord,
        events: list[LibraryEvent],
    ) -> None:
        if copy_rec.status is not CopyStatus.AVAILABLE:
            return
        queue = self._waitlists[copy_rec.isbn]
        while queue:
            next_member_id = queue.popleft()
            m = self._members.get(next_member_id)
            if m is None or not m.active:
                continue
            copy_rec.status = CopyStatus.RESERVED
            copy_rec.reserved_for = next_member_id
            copy_rec.hold_expires_at = self._clock() + self._reservation_hold_s
            events.append(
                LibraryEvent(
                    EventKind.RESERVATION_READY,
                    next_member_id,
                    f"{copy_rec.isbn}:{copy_rec.barcode}",
                )
            )
            return

    def _offer_free_copies_locked(self, isbn: str, events: list[LibraryEvent]) -> None:
        for bc in self._copies_by_isbn[isbn]:
            self._assign_to_waitlist_if_any_locked(self._copies[bc], events)

    def _release_hold_locked(self, member_id: str, isbn: str, events: list[LibraryEvent]) -> bool:
        for bc in self._copies_by_isbn[isbn]:
            c = self._copies[bc]
            if c.status is CopyStatus.RESERVED and c.reserved_for == member_id:
                c.status = CopyStatus.AVAILABLE
                c.reserved_for = None
                c.hold_expires_at = None
                self._assign_to_waitlist_if_any_locked(c, events)
                return True
        return False

    def _hold_expired_locked(self, copy_rec: _CopyRecord) -> bool:
        return (
            copy_rec.status is CopyStatus.RESERVED
            and copy_rec.hold_expires_at is not None
            and self._clock() >= copy_rec.hold_expires_at
        )

    def _expire_hold_if_needed_locked(
        self,
        copy_rec: _CopyRecord,
        events: list[LibraryEvent],
    ) -> bool:
        if self._hold_expired_locked(copy_rec):
            copy_rec.status = CopyStatus.AVAILABLE
            copy_rec.reserved_for = None
            copy_rec.hold_expires_at = None
            self._assign_to_waitlist_if_any_locked(copy_rec, events)
            return True
        return False

    def _notify_all(self, events: list[LibraryEvent], listeners: list[LibraryListener]) -> None:
        for ev in events:
            for listener in listeners:
                try:
                    listener(ev)
                except Exception as exc:
                    if self._on_listener_error is not None:
                        try:
                            self._on_listener_error(listener, exc)
                        except Exception:
                            pass


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    class FakeFineGateway:
        def __init__(self) -> None:
            self.mode = "ok"
            self.calls: list[tuple[str, int]] = []
            self.on_charge: Callable[[], None] | None = None

        def charge(self, payment_id: str, member_id: str, amount_minor: int) -> PaymentResult:
            del member_id
            if self.on_charge is not None:
                self.on_charge()
            self.calls.append((payment_id, amount_minor))
            if self.mode == "timeout":
                raise TimeoutError("gateway down")
            if self.mode == "decline":
                return PaymentResult(ok=False, reason="card declined")
            return PaymentResult(ok=True, tx_id=f"tx-{payment_id}")

    print("=== 1. Catalog search, checkout, FIFO waitlist, and lazy pickup hold expiry ===")
    now = [1_000_000.0]
    gw = FakeFineGateway()
    events_seen: list[LibraryEvent] = []
    listener_errors: list[Exception] = []
    lib = LibraryService(
        fine_strategy=DailyFineStrategy(per_day_minor=200, max_fine_minor=1_000),
        payment_gateway=gw,
        loan_period_s=7 * 86_400.0,
        reservation_hold_s=2 * 86_400.0,
        max_renewals=1,
        max_unpaid_fine_minor=500,
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    lib.add_listener(events_seen.append)
    lib.add_listener(lambda _e: (_ for _ in ()).throw(RuntimeError("bad emailer")))

    lib.add_book(Book("978-1", "Designing Data-Intensive Applications", "Martin Kleppmann", "Systems"))
    lib.add_copy("978-1", "BC-1")
    lib.register_member("m1", "Alice", max_books=2)
    lib.register_member("m2", "Bob", max_books=2)
    lib.register_member("m3", "Cara", max_books=2)

    assert len(lib.search(author="kleppmann")) == 1
    l1 = lib.checkout("m1", "978-1", idempotency_key="co-1")
    assert lib.checkout("m1", "978-1", idempotency_key="co-1").loan_id == l1.loan_id
    rejects(IdempotencyConflictError, lambda: lib.checkout("m2", "978-1", idempotency_key="co-1"))
    rejects(CopyUnavailableError, lambda: lib.checkout("m2", "978-1"))

    # Both Bob and Cara join FIFO waitlist
    assert lib.reserve_book("m2", "978-1") == 1
    assert lib.reserve_book("m3", "978-1") == 2
    rejects(DuplicateError, lambda: lib.reserve_book("m2", "978-1"))
    # Renewal denied because waitlist is non-empty
    rejects(RenewalDeniedError, lambda: lib.renew(l1.loan_id))

    # Alice returns 3 days late -> fine = 3 * 200 = 600 (> max_unpaid_fine_minor 500)
    now[0] += 10 * 86_400.0
    ret = lib.return_book("BC-1")
    assert ret.fine_minor == 600 and lib.get_member("m1").unpaid_fine_minor == 600
    # Copy is automatically RESERVED for Bob (FIFO head); Cara cannot steal it
    c_snap = lib.get_copy("BC-1")
    assert c_snap.status is CopyStatus.RESERVED and c_snap.reserved_for == "m2"
    rejects(CopyUnavailableError, lambda: lib.checkout("m3", "978-1"))

    # Bob misses 2-day pickup window -> lazy expiry promotes Cara!
    now[0] += 2 * 86_400.0 + 1.0
    # Bob's own late attempt is refused, but it already promoted Cara: she must be told.
    rejects(CopyUnavailableError, lambda: lib.checkout("m2", "978-1"))
    assert LibraryEvent(EventKind.RESERVATION_READY, "m3", "978-1:BC-1") in events_seen
    l_cara = lib.checkout("m3", "978-1")
    assert l_cara.barcode == "BC-1" and l_cara.member_id == "m3"
    assert listener_errors, "broken listener must be isolated"

    print("=== 2. Overdue fine blocks borrowing; payment timeout & reconciliation ===")
    lib.add_book(Book("978-2", "Database Internals", "Alex Petrov", "Systems"))
    lib.add_copy("978-2", "BC-2")
    rejects(BorrowLimitExceededError, lambda: lib.checkout("m1", "978-2"))

    gw.mode = "decline"
    rejects(PaymentDeclinedError, lambda: lib.pay_fine("m1", 600, idempotency_key="fp-1"))
    assert lib.get_member("m1").unpaid_fine_minor == 600

    gw.mode = "timeout"
    rejects(PaymentOutcomeUnknownError, lambda: lib.pay_fine("m1", 600, idempotency_key="fp-1"))
    rejects(PaymentOutcomeUnknownError, lambda: lib.pay_fine("m1", 600, idempotency_key="fp-1"))
    # A new key must not charge again either while the first result is unknown
    calls_before = len(gw.calls)
    rejects(InvalidStateError, lambda: lib.pay_fine("m1", 600, idempotency_key="fp-2"))
    assert len(gw.calls) == calls_before
    try:
        lib.pay_fine("m1", 600, idempotency_key="fp-1")
        raise AssertionError("expected PaymentOutcomeUnknownError")
    except PaymentOutcomeUnknownError as error:
        unknown_pid = error.payment_id
    assert lib.reconcile_fine_payment(unknown_pid, True).unpaid_fine_minor == 0
    # Repeat with same key returns completed snapshot without charging again
    charges_so_far = len(gw.calls)
    assert lib.pay_fine("m1", 600, idempotency_key="fp-1").unpaid_fine_minor == 0
    assert len(gw.calls) == charges_so_far
    # Now Alice can borrow again and renew (no waitlist on 978-2)
    l2 = lib.checkout("m1", "978-2")
    assert lib.renew(l2.loan_id).renewals == 1
    rejects(RenewalDeniedError, lambda: lib.renew(l2.loan_id))

    # A held copy is lost: the member gets the next copy instead of losing their place
    lib.add_book(Book("978-3", "Refactoring", "Martin Fowler", "Design"))
    lib.add_copy("978-3", "R-1")
    lib.add_copy("978-3", "R-2")
    assert lib.reserve_book("m2", "978-3") == 0 and lib.get_copy("R-1").reserved_for == "m2"
    lib.mark_lost("R-1")
    assert lib.get_copy("R-2").reserved_for == "m2"
    # Taking a different copy than the held one frees the held one
    lib.add_copy("978-3", "R-3")
    lib.checkout("m2", "978-3", barcode="R-3")
    assert lib.get_copy("R-2").status is CopyStatus.AVAILABLE
    # A closed membership gives up its hold to the next member, but not while a book is out
    rejects(InvalidStateError, lambda: lib.deactivate_member("m2"))
    lib.register_member("m4", "Dev")
    lib.reserve_book("m4", "978-3")
    assert lib.reserve_book("m1", "978-3") == 1
    assert not lib.deactivate_member("m4").active
    assert lib.get_copy("R-2").reserved_for == "m1"
    rejects(InvalidStateError, lambda: lib.checkout("m4", "978-3"))

    # Lost after the hold expired: the next member keeps waiting and gets no message about a lost copy
    late_now, late_events = [0.0], []
    late = LibraryService(reservation_hold_s=10.0, clock=lambda: late_now[0])
    late.add_listener(late_events.append)
    late.add_book(Book("978-4", "SRE", "Google", "Ops"))
    late.add_copy("978-4", "S-1")
    for mid in ("a", "b", "c"):
        late.register_member(mid, mid)
    late.reserve_book("a", "978-4")
    late.reserve_book("b", "978-4")
    late_now[0] = 11.0
    late_events.clear()
    late.mark_lost("S-1")
    assert late_events == []
    late.add_copy("978-4", "S-2")
    assert late.get_copy("S-2").reserved_for == "b"
    # Cancelling an expired hold is False, and the next member gets the copy
    late.reserve_book("c", "978-4")
    late_now[0] = 22.0
    assert late.cancel_reservation("b", "978-4") is False
    assert late.get_copy("S-2").reserved_for == "c"

    print("=== 3. Concurrency: 15 members race for 1 copy + lock released during fine payment ===")
    race_gw = FakeFineGateway()
    race_lib = LibraryService(payment_gateway=race_gw)
    race_lib.add_book(Book("978-9", "DDIA", "Kleppmann", "CS"))
    race_lib.add_copy("978-9", "SINGLE")
    for i in range(15):
        race_lib.register_member(f"u{i}", f"User {i}")
    barrier = threading.Barrier(15)

    def grab(i: int) -> bool:
        barrier.wait(5)
        try:
            race_lib.checkout(f"u{i}", "978-9")
            return True
        except CopyUnavailableError:
            return False

    with ThreadPoolExecutor(15) as pool:
        assert sum(pool.map(grab, range(15))) == 1

    # Verify lock is released during pay_fine() gateway call
    race_lib._members["u0"].unpaid_fine_minor = 300
    in_gw, release = threading.Event(), threading.Event()
    race_gw.on_charge = lambda: (in_gw.set(), release.wait(5))
    with ThreadPoolExecutor(2) as pool:
        fut = pool.submit(race_lib.pay_fine, "u0", 300, "fk-1")
        try:
            assert in_gw.wait(5)
            assert len(pool.submit(race_lib.search, "DDIA").result(timeout=1.0)) == 1
            # A second payment during the first one must not charge the same fine again
            rejects(InvalidStateError, lambda: race_lib.pay_fine("u0", 300, "fk-2"))
        finally:
            release.set()
        assert fut.result(5).unpaid_fine_minor == 0
    assert len(race_gw.calls) == 1

    rejects(InvalidInputError, lambda: lib.register_member("bad", "X", max_books=True))  # type: ignore[arg-type]
    rejects(InvalidInputError, lambda: LibraryService(loan_period_s=float("nan")))
    print("All Library Management tests passed!")
