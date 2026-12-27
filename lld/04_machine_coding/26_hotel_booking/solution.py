"""
Hotel Booking System - SDE-III Machine Coding Solution

Highlights:
- Half-open night intervals [check_in, check_out) with exact overlap checks so back-to-back
  stays (checkout day == next check-in day) never falsely conflict.
- Integer minor-unit pricing with pluggable PricingStrategy and CancellationPolicy executed
  strictly outside the service lock.
- Hold-then-confirm workflow with lazy expiry (no background sweeper needed): confirming moves
  HELD -> PAYING under lock before calling PaymentGateway outside the lock.
- Ambiguous payment timeouts move to PAYMENT_UNKNOWN (keeping room nights reserved) until
  reconcile_payment() records the true gateway outcome; refund timeouts move to REFUND_PENDING
  until retry_refund() succeeds.
- Idempotent hold creation via idempotency_key and fault-isolated lifecycle listeners.
"""

from __future__ import annotations

import itertools
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class HotelError(Exception):
    """Base error for hotel booking."""


class InvalidInputError(HotelError):
    """Raised on malformed dates, IDs, prices, or configuration."""


class NotFoundError(HotelError):
    """Raised when a room or reservation does not exist."""


class DuplicateRoomError(HotelError):
    """Raised when registering an already existing room ID."""


class RoomUnavailableError(HotelError):
    """Raised when no eligible room is free for the requested date range."""


class HoldExpiredError(HotelError):
    """Raised when confirming a hold after its expiration time."""


class InvalidStateError(HotelError):
    """Raised on an illegal reservation state transition."""


class IdempotencyConflictError(HotelError):
    """Raised when an idempotency_key is reused with different booking details."""


class PaymentDeclinedError(HotelError):
    """Raised when the payment gateway definitively declines a charge."""


class PaymentOutcomeUnknownError(HotelError):
    """Raised when payment timed out or returned a malformed result; reconcile required."""


class RefundPendingError(HotelError):
    """Raised when cancellation succeeded locally but refund confirmation timed out/failed."""


# ---------------------------------------------------------------------------
# Models & Enums
# ---------------------------------------------------------------------------


class RoomType(Enum):
    STANDARD = auto()
    DELUXE = auto()
    SUITE = auto()


class ReservationState(Enum):
    HELD = auto()
    PAYING = auto()
    PAYMENT_UNKNOWN = auto()
    CONFIRMED = auto()
    CHECKED_IN = auto()
    CHECKED_OUT = auto()
    CANCELLING = auto()
    REFUND_PENDING = auto()
    CANCELLED = auto()
    RELEASED = auto()


_BLOCKING_STATES = frozenset(
    {
        ReservationState.HELD,
        ReservationState.PAYING,
        ReservationState.PAYMENT_UNKNOWN,
        ReservationState.CONFIRMED,
        ReservationState.CHECKED_IN,
    }
)


@dataclass(frozen=True)
class DateRange:
    """Half-open stay [check_in, check_out): check-out morning does not block next check-in."""

    check_in: date
    check_out: date

    def __post_init__(self) -> None:
        for day in (self.check_in, self.check_out):
            # datetime is a subclass of date, but the two cannot be compared with each other
            if not isinstance(day, date) or isinstance(day, datetime):
                raise InvalidInputError("check_in and check_out must be date objects without a time")
        if self.check_out <= self.check_in:
            raise InvalidInputError("check_out must be strictly after check_in")

    @property
    def nights(self) -> int:
        return (self.check_out - self.check_in).days

    def overlaps(self, other: DateRange) -> bool:
        return self.check_in < other.check_out and other.check_in < self.check_out

    def iter_nights(self) -> tuple[date, ...]:
        return tuple(self.check_in + timedelta(days=i) for i in range(self.nights))


@dataclass(frozen=True)
class Room:
    room_id: str
    floor: int
    room_type: RoomType
    base_rate_minor: int

    def __post_init__(self) -> None:
        if not isinstance(self.room_id, str) or not self.room_id.strip():
            raise InvalidInputError("room_id must be non-empty")
        if isinstance(self.floor, bool) or not isinstance(self.floor, int) or self.floor < 1:
            raise InvalidInputError("floor must be an integer >= 1")
        if (
            isinstance(self.base_rate_minor, bool)
            or not isinstance(self.base_rate_minor, int)
            or self.base_rate_minor <= 0
        ):
            raise InvalidInputError("base_rate_minor must be a positive integer")


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    guest_id: str
    room_id: str
    room_type: RoomType
    stay: DateRange
    total_minor: int
    expires_at: float
    state: ReservationState
    payment_tx_id: str | None = None
    refund_minor: int = 0


@dataclass(frozen=True)
class PaymentResult:
    ok: bool
    tx_id: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Protocols & Strategies
# ---------------------------------------------------------------------------


class PricingStrategy(Protocol):
    def quote_minor(self, room: Room, stay: DateRange) -> int: ...


class StandardRatePricing:
    """Flat base rate per night."""

    def quote_minor(self, room: Room, stay: DateRange) -> int:
        return room.base_rate_minor * stay.nights


class WeekendPremiumPricing:
    """Charges a configurable integer-percent multiplier on Friday and Saturday nights."""

    def __init__(self, weekend_multiplier_pct: int = 125) -> None:
        if (
            isinstance(weekend_multiplier_pct, bool)
            or not isinstance(weekend_multiplier_pct, int)
            or weekend_multiplier_pct < 100
        ):
            raise InvalidInputError("weekend_multiplier_pct must be an integer >= 100")
        self._multiplier = weekend_multiplier_pct

    def quote_minor(self, room: Room, stay: DateRange) -> int:
        total = 0
        for night in stay.iter_nights():
            if night.weekday() in (4, 5):  # Friday or Saturday night
                total += (room.base_rate_minor * self._multiplier) // 100
            else:
                total += room.base_rate_minor
        return total


class CancellationPolicy(Protocol):
    def refund_amount_minor(self, reservation: Reservation, cancelled_on: date) -> int: ...


class TieredCancellationPolicy:
    """100% refund >= 2 days before check-in, 50% at 1 day, 0% on or after check-in day."""

    def refund_amount_minor(self, reservation: Reservation, cancelled_on: date) -> int:
        days_before = (reservation.stay.check_in - cancelled_on).days
        if days_before >= 2:
            return reservation.total_minor
        if days_before == 1:
            return reservation.total_minor // 2
        return 0


class PaymentGateway(Protocol):
    def charge(self, reservation_id: str, guest_id: str, amount_minor: int) -> PaymentResult: ...
    def refund(self, tx_id: str, amount_minor: int) -> bool: ...


ReservationListener = Callable[[Reservation], None]
ListenerErrorHook = Callable[[ReservationListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable Record
# ---------------------------------------------------------------------------


@dataclass
class _ReservationRecord:
    reservation_id: str
    guest_id: str
    room_id: str
    room_type: RoomType
    stay: DateRange
    total_minor: int
    expires_at: float
    state: ReservationState = ReservationState.HELD
    payment_tx_id: str | None = None
    refund_minor: int = 0
    idempotency_key: str | None = None

    def snapshot(self) -> Reservation:
        return Reservation(
            reservation_id=self.reservation_id,
            guest_id=self.guest_id,
            room_id=self.room_id,
            room_type=self.room_type,
            stay=self.stay,
            total_minor=self.total_minor,
            expires_at=self.expires_at,
            state=self.state,
            payment_tx_id=self.payment_tx_id,
            refund_minor=self.refund_minor,
        )


# ---------------------------------------------------------------------------
# Hotel Booking Service
# ---------------------------------------------------------------------------


class HotelBookingService:
    def __init__(
        self,
        payment_gateway: PaymentGateway,
        pricing: PricingStrategy | None = None,
        cancellation_policy: CancellationPolicy | None = None,
        hold_s: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
        today_fn: Callable[[], date] = date.today,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(hold_s, bool) or not (math.isfinite(hold_s) and hold_s > 0):
            raise InvalidInputError("hold_s must be a finite positive number")
        self._payment = payment_gateway
        self._pricing: PricingStrategy = pricing or StandardRatePricing()
        self._cancel_policy: CancellationPolicy = cancellation_policy or TieredCancellationPolicy()
        self._hold_s = hold_s
        self._clock = clock
        self._today_fn = today_fn
        self._on_listener_error = on_listener_error

        self._rooms: dict[str, Room] = {}
        self._room_bookings: dict[str, list[_ReservationRecord]] = {}
        self._reservations: dict[str, _ReservationRecord] = {}
        # idempotency_key -> (fingerprint, reservation_id)
        self._idempotency: dict[str, tuple[tuple[object, ...], str]] = {}
        self._listeners: list[ReservationListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_room(self, room: Room) -> None:
        with self._lock:
            if room.room_id in self._rooms:
                raise DuplicateRoomError(f"room '{room.room_id}' already exists")
            self._rooms[room.room_id] = room
            self._room_bookings[room.room_id] = []

    def add_listener(self, listener: ReservationListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def get_reservation(self, reservation_id: str) -> Reservation:
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            self._expire_if_needed_locked(rec)
            return rec.snapshot()

    def available_rooms(self, stay: DateRange, room_type: RoomType | None = None) -> list[Room]:
        with self._lock:
            free: list[Room] = []
            for room_id in sorted(self._rooms):
                room = self._rooms[room_id]
                if room_type is not None and room.room_type is not room_type:
                    continue
                if self._is_room_free_locked(room_id, stay):
                    free.append(room)
            return free

    def hold_room(
        self,
        guest_id: str,
        room_type: RoomType,
        stay: DateRange,
        room_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Reservation:
        """Reserve an available room for `stay`. Pricing runs strictly outside the lock."""
        if not isinstance(guest_id, str) or not guest_id.strip():
            raise InvalidInputError("guest_id must be non-empty")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fingerprint: tuple[object, ...] = (guest_id, room_type, stay, room_id)

        while True:
            with self._lock:
                existing = self._check_idempotency_locked(idempotency_key, fingerprint)
                if existing is not None:
                    return existing
                candidate = self._pick_free_room_locked(room_type, stay, room_id)
                if candidate is None:
                    raise RoomUnavailableError(f"no {room_type.name} room available for {stay}")

            # Caller-supplied PricingStrategy executes outside self._lock
            total_minor = self._pricing.quote_minor(candidate, stay)
            if isinstance(total_minor, bool) or not isinstance(total_minor, int) or total_minor <= 0:
                raise InvalidInputError(f"invalid quoted price: {total_minor!r}")

            with self._lock:
                existing = self._check_idempotency_locked(idempotency_key, fingerprint)
                if existing is not None:
                    return existing
                if not self._is_room_free_locked(candidate.room_id, stay):
                    if room_id is not None:
                        raise RoomUnavailableError(f"room '{room_id}' was taken concurrently")
                    continue  # another guest claimed this room while pricing; pick another

                rid = f"res-{next(self._seq)}"
                rec = _ReservationRecord(
                    reservation_id=rid,
                    guest_id=guest_id,
                    room_id=candidate.room_id,
                    room_type=candidate.room_type,
                    stay=stay,
                    total_minor=total_minor,
                    expires_at=self._clock() + self._hold_s,
                    state=ReservationState.HELD,
                    idempotency_key=idempotency_key,
                )
                self._reservations[rid] = rec
                self._room_bookings[candidate.room_id].append(rec)
                if idempotency_key is not None:
                    self._idempotency[idempotency_key] = (fingerprint, rid)
                snap = rec.snapshot()
                listeners = list(self._listeners)
                break

        self._notify(snap, listeners)
        return snap

    def confirm(self, reservation_id: str) -> Reservation:
        """Transition HELD -> PAYING under lock, charge gateway outside lock, then settle."""
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            if rec.state is ReservationState.CONFIRMED:
                return rec.snapshot()  # idempotent repeat
            if self._expire_if_needed_locked(rec):
                raise HoldExpiredError(f"hold '{reservation_id}' expired and was released")
            if rec.state is not ReservationState.HELD:
                raise InvalidStateError(f"cannot confirm reservation in state {rec.state.name}")
            rec.state = ReservationState.PAYING
            guest_id = rec.guest_id
            amount_minor = rec.total_minor

        # External payment gateway runs strictly outside self._lock
        try:
            res = self._payment.charge(reservation_id, guest_id, amount_minor)
        except Exception as exc:
            with self._lock:
                rec.state = ReservationState.PAYMENT_UNKNOWN
                snap = rec.snapshot()
                listeners = list(self._listeners)
            self._notify(snap, listeners)
            raise PaymentOutcomeUnknownError(
                f"payment outcome unknown for '{reservation_id}'; call reconcile_payment()"
            ) from exc

        with self._lock:
            if res.ok and res.tx_id:
                rec.state = ReservationState.CONFIRMED
                rec.payment_tx_id = res.tx_id
                outcome = "confirmed"
            elif not res.ok:
                rec.state = ReservationState.RELEASED
                self._clear_idempotency_locked(rec)
                outcome = "declined"
                reason = res.reason or "payment declined"
            else:
                rec.state = ReservationState.PAYMENT_UNKNOWN
                outcome = "unknown"
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        if outcome == "declined":
            raise PaymentDeclinedError(reason)
        if outcome == "unknown":
            raise PaymentOutcomeUnknownError(
                f"malformed payment response (missing tx_id) for '{reservation_id}'"
            )
        return snap

    def reconcile_payment(
        self,
        reservation_id: str,
        actually_paid: bool,
        tx_id: str | None = None,
    ) -> Reservation:
        """Resolve a PAYMENT_UNKNOWN reservation once the bank/gateway outcome is known."""
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            target = ReservationState.CONFIRMED if actually_paid else ReservationState.RELEASED
            if rec.state is target:
                return rec.snapshot()  # idempotent webhook replay
            if rec.state is not ReservationState.PAYMENT_UNKNOWN:
                raise InvalidStateError(
                    f"reservation '{reservation_id}' is {rec.state.name}, not PAYMENT_UNKNOWN"
                )
            if actually_paid:
                if not tx_id:
                    raise InvalidInputError("tx_id is required when actually_paid=True")
                rec.state = ReservationState.CONFIRMED
                rec.payment_tx_id = tx_id
            else:
                rec.state = ReservationState.RELEASED
                self._clear_idempotency_locked(rec)
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        return snap

    def check_in(self, reservation_id: str) -> Reservation:
        """Only during the booked nights, and only once the previous guest has left the room."""
        today = self._today_fn()
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            if rec.state is ReservationState.CHECKED_IN:
                return rec.snapshot()
            if rec.state is not ReservationState.CONFIRMED:
                raise InvalidStateError(f"cannot check in a reservation in state {rec.state.name}")
            if not rec.stay.check_in <= today < rec.stay.check_out:
                raise InvalidStateError(f"{today} is outside the booked stay")
            if any(r.state is ReservationState.CHECKED_IN for r in self._room_bookings[rec.room_id]):
                raise InvalidStateError(f"room '{rec.room_id}' is still occupied")
            rec.state = ReservationState.CHECKED_IN
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def check_out(self, reservation_id: str) -> Reservation:
        return self._simple_transition(
            reservation_id, ReservationState.CHECKED_IN, ReservationState.CHECKED_OUT
        )

    def cancel(self, reservation_id: str) -> Reservation:
        """Cancel a HELD or CONFIRMED booking; refund runs strictly outside self._lock.

        A booking that is already cancelled or released is returned unchanged.
        """
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            self._expire_if_needed_locked(rec)
            if rec.state in (ReservationState.CANCELLED, ReservationState.RELEASED):
                return rec.snapshot()
            if rec.state is ReservationState.HELD:
                rec.state = ReservationState.CANCELLED
                self._clear_idempotency_locked(rec)
                snap = rec.snapshot()
                listeners = list(self._listeners)
                need_refund_quote = False
            elif rec.state is ReservationState.CONFIRMED:
                confirmed_snap = rec.snapshot()
                need_refund_quote = True
            else:
                raise InvalidStateError(f"cannot cancel reservation in state {rec.state.name}")

        if not need_refund_quote:
            self._notify(snap, listeners)
            return snap

        # Evaluate caller-supplied CancellationPolicy strictly outside self._lock
        cancelled_on = self._today_fn()
        refund_minor = self._cancel_policy.refund_amount_minor(confirmed_snap, cancelled_on)
        if (
            isinstance(refund_minor, bool)
            or not isinstance(refund_minor, int)
            or not (0 <= refund_minor <= confirmed_snap.total_minor)
        ):
            raise InvalidInputError(f"invalid refund amount {refund_minor!r}")

        with self._lock:
            rec = self._get_record_locked(reservation_id)
            if rec.state is ReservationState.CANCELLED:
                return rec.snapshot()
            if rec.state is not ReservationState.CONFIRMED:
                raise InvalidStateError(
                    f"reservation '{reservation_id}' changed to {rec.state.name} before cancel"
                )
            rec.refund_minor = refund_minor
            if refund_minor == 0 or rec.payment_tx_id is None:
                rec.state = ReservationState.CANCELLED
                snap = rec.snapshot()
                listeners = list(self._listeners)
                tx_id: str | None = None
            else:
                rec.state = ReservationState.CANCELLING
                tx_id = rec.payment_tx_id

        if tx_id is None:
            self._notify(snap, listeners)
            return snap

        # External refund strictly outside self._lock
        refunded = False
        try:
            refunded = bool(self._payment.refund(tx_id, refund_minor))
        except Exception:
            refunded = False

        with self._lock:
            rec.state = ReservationState.CANCELLED if refunded else ReservationState.REFUND_PENDING
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        if not refunded:
            raise RefundPendingError(
                f"reservation '{reservation_id}' cancelled locally; refund of {refund_minor} pending"
            )
        return snap

    def retry_refund(self, reservation_id: str) -> Reservation:
        """Retry refund for a REFUND_PENDING reservation (gateway must treat tx_id idempotently)."""
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            if rec.state is not ReservationState.REFUND_PENDING or rec.payment_tx_id is None:
                raise InvalidStateError(f"reservation '{reservation_id}' has no pending refund")
            rec.state = ReservationState.CANCELLING
            tx_id = rec.payment_tx_id
            amount = rec.refund_minor

        refunded = False
        try:
            refunded = bool(self._payment.refund(tx_id, amount))
        except Exception:
            refunded = False

        with self._lock:
            rec.state = ReservationState.CANCELLED if refunded else ReservationState.REFUND_PENDING
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        if not refunded:
            raise RefundPendingError(f"refund for '{reservation_id}' is still pending")
        return snap

    # -- Internal helpers (caller holds self._lock where suffixed _locked) --

    def _simple_transition(
        self,
        reservation_id: str,
        expected: ReservationState,
        target: ReservationState,
    ) -> Reservation:
        with self._lock:
            rec = self._get_record_locked(reservation_id)
            if rec.state is not expected:
                raise InvalidStateError(
                    f"reservation '{reservation_id}' is {rec.state.name}, expected {expected.name}"
                )
            rec.state = target
            snap = rec.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def _get_record_locked(self, reservation_id: str) -> _ReservationRecord:
        rec = self._reservations.get(reservation_id)
        if rec is None:
            raise NotFoundError(f"reservation '{reservation_id}' not found")
        return rec

    def _expire_if_needed_locked(self, rec: _ReservationRecord) -> bool:
        if rec.state is ReservationState.HELD and self._clock() >= rec.expires_at:
            rec.state = ReservationState.RELEASED
            self._clear_idempotency_locked(rec)
            return True
        return False

    def _is_room_free_locked(self, room_id: str, stay: DateRange) -> bool:
        for rec in self._room_bookings[room_id]:
            self._expire_if_needed_locked(rec)
            if rec.state in _BLOCKING_STATES and rec.stay.overlaps(stay):
                return False
        return True

    def _pick_free_room_locked(
        self,
        room_type: RoomType,
        stay: DateRange,
        room_id: str | None,
    ) -> Room | None:
        if room_id is not None:
            room = self._rooms.get(room_id)
            if room is None:
                raise NotFoundError(f"room '{room_id}' not found")
            if room.room_type is not room_type:
                raise InvalidInputError(f"room '{room_id}' is {room.room_type.name}, not {room_type.name}")
            return room if self._is_room_free_locked(room_id, stay) else None
        for rid in sorted(self._rooms):
            room = self._rooms[rid]
            if room.room_type is room_type and self._is_room_free_locked(rid, stay):
                return room
        return None

    def _check_idempotency_locked(
        self,
        key: str | None,
        fingerprint: tuple[object, ...],
    ) -> Reservation | None:
        if key is None:
            return None
        seen = self._idempotency.get(key)
        if seen is None:
            return None
        prev_fp, prev_rid = seen
        if prev_fp != fingerprint:
            raise IdempotencyConflictError(f"idempotency_key '{key}' reused with different details")
        rec = self._reservations[prev_rid]
        if self._expire_if_needed_locked(rec):
            return None  # expired hold freed the key; caller may reserve fresh
        return rec.snapshot()

    def _clear_idempotency_locked(self, rec: _ReservationRecord) -> None:
        if rec.idempotency_key is not None:
            seen = self._idempotency.get(rec.idempotency_key)
            if seen is not None and seen[1] == rec.reservation_id:
                del self._idempotency[rec.idempotency_key]

    def _notify(self, reservation: Reservation, listeners: list[ReservationListener]) -> None:
        for listener in listeners:
            try:
                listener(reservation)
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

    class FakePaymentGateway:
        def __init__(self) -> None:
            self.mode = "ok"  # ok | decline | timeout | malformed
            self.refund_ok = True
            self.charges: list[tuple[str, int]] = []
            self.refunds: list[tuple[str, int]] = []
            self.on_charge: Callable[[], None] | None = None
            self._lock = threading.Lock()

        def charge(self, reservation_id: str, guest_id: str, amount_minor: int) -> PaymentResult:
            del guest_id
            if self.on_charge is not None:
                self.on_charge()
            with self._lock:
                self.charges.append((reservation_id, amount_minor))
                mode = self.mode
            if mode == "timeout":
                raise TimeoutError("gateway timed out")
            if mode == "decline":
                return PaymentResult(ok=False, reason="insufficient funds")
            if mode == "malformed":
                return PaymentResult(ok=True, tx_id=None)
            return PaymentResult(ok=True, tx_id=f"tx-{reservation_id}")

        def refund(self, tx_id: str, amount_minor: int) -> bool:
            with self._lock:
                self.refunds.append((tx_id, amount_minor))
                ok = self.refund_ok
            if not ok:
                raise TimeoutError("refund gateway down")
            return True

    print("=== 1. Back-to-back stays, weekend pricing, and lazy hold expiry ===")
    now = [100.0]
    today = [date(2026, 7, 1)]
    gw = FakePaymentGateway()
    listener_errors: list[Exception] = []
    svc = HotelBookingService(
        gw,
        pricing=WeekendPremiumPricing(125),
        hold_s=60.0,
        clock=lambda: now[0],
        today_fn=lambda: today[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    svc.add_listener(lambda _r: (_ for _ in ()).throw(RuntimeError("broken webhook")))
    svc.add_room(Room("101", 1, RoomType.STANDARD, 10_000))
    svc.add_room(Room("201", 2, RoomType.SUITE, 30_000))

    # 2026-07-03 is Friday, 2026-07-04 is Saturday -> 2 weekend nights at 12,500 each = 25,000
    stay1 = DateRange(date(2026, 7, 3), date(2026, 7, 5))
    stay_back_to_back = DateRange(date(2026, 7, 5), date(2026, 7, 7))
    stay_overlap = DateRange(date(2026, 7, 4), date(2026, 7, 6))

    r1 = svc.hold_room("g1", RoomType.STANDARD, stay1, idempotency_key="k1")
    assert r1.total_minor == 25_000 and r1.state is ReservationState.HELD
    assert listener_errors, "broken listener must be isolated, not swallowed silently"
    assert svc.hold_room("g1", RoomType.STANDARD, stay1, idempotency_key="k1").reservation_id == r1.reservation_id
    rejects(IdempotencyConflictError, lambda: svc.hold_room("g1", RoomType.SUITE, stay1, idempotency_key="k1"))
    rejects(RoomUnavailableError, lambda: svc.hold_room("g2", RoomType.STANDARD, stay_overlap))
    # Back-to-back check-in on checkout morning succeeds
    r_b2b = svc.hold_room("g2", RoomType.STANDARD, stay_back_to_back)
    assert r_b2b.room_id == "101"

    # Advance clock past hold_s -> r1 expires lazily and room becomes available for overlap
    now[0] += 61.0
    rejects(HoldExpiredError, lambda: svc.confirm(r1.reservation_id))
    assert svc.get_reservation(r1.reservation_id).state is ReservationState.RELEASED
    r_after = svc.hold_room("g3", RoomType.STANDARD, stay_overlap)
    assert r_after.room_id == "101"
    svc.cancel(r_after.reservation_id)

    print("=== 2. Payment decline, timeout -> PAYMENT_UNKNOWN, and reconciliation ===")
    r_dec = svc.hold_room("g1", RoomType.STANDARD, stay1, idempotency_key="k_pay")
    gw.mode = "decline"
    rejects(PaymentDeclinedError, lambda: svc.confirm(r_dec.reservation_id))
    assert svc.get_reservation(r_dec.reservation_id).state is ReservationState.RELEASED
    # Declined payment freed both the room and the idempotency key
    r_retry = svc.hold_room("g1", RoomType.STANDARD, stay1, idempotency_key="k_pay")
    gw.mode = "timeout"
    rejects(PaymentOutcomeUnknownError, lambda: svc.confirm(r_retry.reservation_id))
    assert svc.get_reservation(r_retry.reservation_id).state is ReservationState.PAYMENT_UNKNOWN
    # Room remains blocked during PAYMENT_UNKNOWN
    rejects(RoomUnavailableError, lambda: svc.hold_room("g4", RoomType.STANDARD, stay1))
    rejects(InvalidInputError, lambda: svc.reconcile_payment(r_retry.reservation_id, True))
    confirmed = svc.reconcile_payment(r_retry.reservation_id, True, tx_id="tx-recovered")
    assert confirmed.state is ReservationState.CONFIRMED and confirmed.payment_tx_id == "tx-recovered"
    # Idempotent replay of reconcile and confirm
    assert svc.reconcile_payment(r_retry.reservation_id, True, tx_id="tx-recovered").state is ReservationState.CONFIRMED
    charges_before = len(gw.charges)
    assert svc.confirm(r_retry.reservation_id).state is ReservationState.CONFIRMED
    assert len(gw.charges) == charges_before

    print("=== 3. Cancellation policy, REFUND_PENDING, and retry_refund ===")
    # Cancel 1 day before check-in (2026-07-02 vs 2026-07-03) -> 50% refund = 12,500
    today[0] = date(2026, 7, 2)
    gw.refund_ok = False
    rejects(RefundPendingError, lambda: svc.cancel(r_retry.reservation_id))
    pending = svc.get_reservation(r_retry.reservation_id)
    assert pending.state is ReservationState.REFUND_PENDING and pending.refund_minor == 12_500
    gw.refund_ok = True
    done_cancel = svc.retry_refund(r_retry.reservation_id)
    assert done_cancel.state is ReservationState.CANCELLED

    print("=== 4. Check-in / check-out and invalid inputs (bool, NaN, reversed dates) ===")
    gw.mode = "ok"
    r_stay = svc.hold_room("g5", RoomType.SUITE, stay1)
    svc.confirm(r_stay.reservation_id)
    r_next = svc.hold_room("g6", RoomType.SUITE, stay_back_to_back)
    svc.confirm(r_next.reservation_id)
    rejects(InvalidStateError, lambda: svc.check_in(r_stay.reservation_id))  # a day too early
    today[0] = date(2026, 7, 3)
    assert svc.check_in(r_stay.reservation_id).state is ReservationState.CHECKED_IN
    rejects(InvalidStateError, lambda: svc.cancel(r_stay.reservation_id))
    today[0] = date(2026, 7, 5)
    rejects(InvalidStateError, lambda: svc.check_in(r_next.reservation_id))  # last guest still inside
    assert svc.check_out(r_stay.reservation_id).state is ReservationState.CHECKED_OUT
    assert svc.check_in(r_next.reservation_id).state is ReservationState.CHECKED_IN
    # Reading an expired hold first must not change what cancel() does
    for read_first in (False, True):
        t = [0.0]
        exp = HotelBookingService(gw, hold_s=10.0, clock=lambda: t[0], today_fn=lambda: date(2026, 7, 1))
        exp.add_room(Room("1", 1, RoomType.STANDARD, 100))
        held = exp.hold_room("g", RoomType.STANDARD, DateRange(date(2026, 7, 3), date(2026, 7, 5)))
        t[0] = 20.0
        if read_first:
            exp.get_reservation(held.reservation_id)
        assert exp.cancel(held.reservation_id).state is ReservationState.RELEASED
    rejects(InvalidInputError, lambda: DateRange(datetime(2026, 7, 5), date(2026, 7, 6)))
    rejects(InvalidInputError, lambda: DateRange(date(2026, 7, 5), date(2026, 7, 5)))
    rejects(InvalidInputError, lambda: Room("bad", True, RoomType.STANDARD, 1000))  # type: ignore[arg-type]
    rejects(InvalidInputError, lambda: HotelBookingService(gw, hold_s=float("nan")))

    print("=== 5. Concurrency: 20 guests race for 1 room + lock released during payment ===")
    race_gw = FakePaymentGateway()
    race_svc = HotelBookingService(race_gw)
    race_svc.add_room(Room("ONLY", 1, RoomType.DELUXE, 20_000))
    barrier = threading.Barrier(20)

    def try_book(idx: int) -> bool:
        barrier.wait(5)
        try:
            res = race_svc.hold_room(f"guest-{idx}", RoomType.DELUXE, stay1)
            race_svc.confirm(res.reservation_id)
            return True
        except RoomUnavailableError:
            return False

    with ThreadPoolExecutor(20) as pool:
        winners = sum(pool.map(try_book, range(20)))
    assert winners == 1 and len(race_gw.charges) == 1

    # Verify lock is NOT held while PaymentGateway.charge is running
    paying, release = threading.Event(), threading.Event()
    race_svc.add_room(Room("R2", 1, RoomType.STANDARD, 10_000))
    r_slow = race_svc.hold_room("slow-guest", RoomType.STANDARD, stay1)

    def block_gateway() -> None:
        paying.set()
        release.wait(5)

    race_gw.on_charge = block_gateway
    with ThreadPoolExecutor(2) as pool:
        fut = pool.submit(race_svc.confirm, r_slow.reservation_id)
        try:
            assert paying.wait(5)
            # Another thread reads available_rooms while payment is blocked
            avail = pool.submit(race_svc.available_rooms, stay1, RoomType.STANDARD).result(timeout=1.0)
            assert avail == []
        finally:
            release.set()
        assert fut.result(5).state is ReservationState.CONFIRMED

    print("All Hotel Booking tests passed!")
