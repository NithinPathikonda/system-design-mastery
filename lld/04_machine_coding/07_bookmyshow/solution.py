"""
BookMyShow / Movie Seat Booking - SDE-III Machine Coding Solution

The core problem is seat contention. Each show has its own lock, a hold covers all
requested seats or none, and holds expire lazily, so no cleanup thread is needed.
Payment is slow, so it runs outside the lock while the hold is in the PAYING state.
If the gateway does not answer, the customer may have been charged: the seats stay taken
in PAYMENT_UNKNOWN until resolve_payment() records what really happened.
"""

from __future__ import annotations
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import Enum, auto
import itertools
import math
import threading
import time
from typing import Callable, Dict, FrozenSet, List, Mapping, Optional, Protocol, Sequence


class BookingError(Exception):
    """Base error for booking."""


class SeatUnavailableError(BookingError):
    pass


class UnknownSeatError(BookingError):
    pass


class NotFoundError(BookingError):
    pass


class DuplicateShowError(BookingError):
    pass


class HoldExpiredError(BookingError):
    pass


class InvalidStateError(BookingError):
    pass


class PaymentFailedError(BookingError):
    pass


class PaymentUnknownError(BookingError):
    """The gateway did not answer. Do not free the seats and do not charge again."""


class SeatType(Enum):
    SILVER = auto()
    GOLD = auto()
    RECLINER = auto()


class BookingState(Enum):
    HELD = auto()
    PAYING = auto()
    PAYMENT_UNKNOWN = auto()
    CONFIRMED = auto()
    RELEASED = auto()


@dataclass(frozen=True)
class Show:
    show_id: str
    cinema: str
    movie: str
    starts_at: datetime
    seats: Mapping[str, SeatType]


@dataclass
class Booking:
    """The service keeps the original and returns copies, so callers cannot change a price."""

    booking_id: int
    show_id: str
    user_id: str
    seat_ids: FrozenSet[str]
    amount: int
    expires_at: float
    state: BookingState = BookingState.HELD


class PricingStrategy(Protocol):
    def price(self, show: Show, seat_type: SeatType) -> int: ...


class StandardPricing:
    PRICES = {SeatType.SILVER: 150, SeatType.GOLD: 250, SeatType.RECLINER: 500}

    def price(self, show: Show, seat_type: SeatType) -> int:
        return self.PRICES[seat_type]


class WeekendPricing(StandardPricing):
    def price(self, show: Show, seat_type: SeatType) -> int:
        base = super().price(show, seat_type)
        return base * 120 // 100 if show.starts_at.weekday() >= 5 else base


# (user_id, amount, idempotency_key) -> True if charged, False if declined. Raises if unknown.
PaymentGateway = Callable[[str, int, str], bool]


@dataclass
class _ShowState:
    show: Show
    lock: threading.Lock = field(default_factory=threading.Lock)
    taken: Dict[str, Booking] = field(default_factory=dict)  # seat id -> live booking


class BookingService:
    def __init__(self, payment: PaymentGateway, pricing: Optional[PricingStrategy] = None,
                 hold_s: float = 600, clock: Callable[[], float] = time.monotonic) -> None:
        if not (math.isfinite(hold_s) and hold_s > 0):  # with NaN a hold would never expire
            raise ValueError("hold_s must be a positive number")
        self._payment = payment
        self._pricing = pricing or StandardPricing()
        self._hold_s = hold_s
        self._clock = clock
        self._shows: Dict[str, _ShowState] = {}
        self._bookings: Dict[int, Booking] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()  # guards the dictionaries only, never seat state

    def add_show(self, show: Show) -> None:
        with self._lock:
            if show.show_id in self._shows:  # replacing it would forget every sold seat
                raise DuplicateShowError(show.show_id)
            self._shows[show.show_id] = _ShowState(replace(show, seats=dict(show.seats)))

    def search(self, movie: Optional[str] = None, cinema: Optional[str] = None,
               on: Optional[date] = None) -> List[Show]:
        with self._lock:
            shows = [s.show for s in self._shows.values()]
        return sorted(
            (s for s in shows
             if (movie is None or s.movie == movie)
             and (cinema is None or s.cinema == cinema)
             and (on is None or s.starts_at.date() == on)),
            key=lambda s: s.starts_at,
        )

    def available_seats(self, show_id: str) -> List[str]:
        state = self._show(show_id)
        with state.lock:
            return sorted(s for s in state.show.seats if not self._is_taken(state, s))

    def hold(self, show_id: str, user_id: str, seat_ids: Sequence[str]) -> Booking:
        """All seats or none. Checking and taking under one lock prevents double booking."""
        state, wanted = self._show(show_id), frozenset(seat_ids)
        if not wanted or not wanted <= state.show.seats.keys():
            raise UnknownSeatError(f"invalid seats: {sorted(wanted - state.show.seats.keys())}")
        amount = sum(self._pricing.price(state.show, state.show.seats[s]) for s in wanted)
        with state.lock:
            clash = sorted(s for s in wanted if self._is_taken(state, s))
            if clash:
                raise SeatUnavailableError(f"already taken: {clash}")
            booking = Booking(next(self._ids), show_id, user_id, wanted, amount, self._clock() + self._hold_s)
            for seat in wanted:
                state.taken[seat] = booking
            snapshot = replace(booking)
        with self._lock:
            self._bookings[booking.booking_id] = booking
        return snapshot

    def confirm(self, booking_id: int) -> Booking:
        booking = self._booking(booking_id)
        state = self._show(booking.show_id)
        with state.lock:
            if booking.state is BookingState.CONFIRMED:
                return replace(booking)  # a retried request must not charge twice
            if booking.state is not BookingState.HELD:
                raise InvalidStateError(f"cannot pay for a booking in state {booking.state.name}")
            if self._clock() >= booking.expires_at:
                self._release(state, booking)
                raise HoldExpiredError("the seats were released")
            booking.state = BookingState.PAYING  # from here the hold cannot expire
        try:
            paid = self._payment(booking.user_id, booking.amount, f"booking-{booking_id}")
        except Exception as error:
            with state.lock:
                booking.state = BookingState.PAYMENT_UNKNOWN
            raise PaymentUnknownError(f"booking {booking_id}: call resolve_payment()") from error
        with state.lock:
            settled = self._settle(state, booking, paid)
        if not paid:
            raise PaymentFailedError("payment was declined, seats released")
        return settled

    def resolve_payment(self, booking_id: int, paid: bool) -> Booking:
        """Called when the gateway's webhook or a status query says what happened.

        Gateways may send a webhook twice, so repeating the same outcome changes nothing.
        """
        booking = self._booking(booking_id)
        state = self._show(booking.show_id)
        with state.lock:
            if booking.state is (BookingState.CONFIRMED if paid else BookingState.RELEASED):
                return replace(booking)
            if booking.state is not BookingState.PAYMENT_UNKNOWN:
                raise InvalidStateError(f"nothing to resolve in state {booking.state.name}")
            return self._settle(state, booking, paid)

    def _settle(self, state: _ShowState, booking: Booking, paid: bool) -> Booking:
        """The caller holds state.lock."""
        if paid:
            booking.state = BookingState.CONFIRMED
        else:
            self._release(state, booking)
        return replace(booking)

    def cancel(self, booking_id: int) -> None:
        booking = self._booking(booking_id)
        state = self._show(booking.show_id)
        with state.lock:
            if booking.state is not BookingState.HELD:
                raise InvalidStateError(f"cannot cancel a booking in state {booking.state.name}")
            self._release(state, booking)

    def _is_taken(self, state: _ShowState, seat: str) -> bool:
        booking = state.taken.get(seat)
        if booking is None:
            return False
        if booking.state is BookingState.HELD and self._clock() >= booking.expires_at:
            self._release(state, booking)
            return False
        return True

    @staticmethod
    def _release(state: _ShowState, booking: Booking) -> None:
        booking.state = BookingState.RELEASED
        for seat in booking.seat_ids:
            if state.taken.get(seat) is booking:  # never free a seat someone else took since
                del state.taken[seat]

    def _show(self, show_id: str) -> _ShowState:
        with self._lock:
            if show_id not in self._shows:
                raise NotFoundError(f"show {show_id}")
            return self._shows[show_id]

    def _booking(self, booking_id: int) -> Booking:
        with self._lock:
            if booking_id not in self._bookings:
                raise NotFoundError(f"booking {booking_id}")
            return self._bookings[booking_id]


if __name__ == "__main__":
    now = [0.0]
    accept = [True]
    charges: List[int] = []

    def gateway(_user: str, amount: int, _key: str) -> bool:
        if accept[0]:
            charges.append(amount)
        return accept[0]

    seats = {"A1": SeatType.SILVER, "A2": SeatType.SILVER, "B1": SeatType.GOLD, "C1": SeatType.RECLINER}
    service = BookingService(gateway, WeekendPricing(), clock=lambda: now[0])
    service.add_show(Show("s1", "PVR", "Dune", datetime(2026, 1, 3, 18), seats))  # Saturday
    service.add_show(Show("s2", "INOX", "Dune", datetime(2026, 1, 5, 18), seats))  # Monday

    def rejects(error: type, action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== Search ===")
    assert [s.show_id for s in service.search(movie="Dune")] == ["s1", "s2"]
    assert [s.show_id for s in service.search(cinema="INOX", on=date(2026, 1, 5))] == ["s2"]

    print("=== 100 users click the same seat: exactly one wins ===")
    winners: List[Booking] = []

    def click(user: str) -> None:
        try:
            winners.append(service.hold("s1", user, ["A1"]))
        except SeatUnavailableError:
            pass

    threads = [threading.Thread(target=click, args=(f"u{i}",)) for i in range(100)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1

    print("=== All or nothing: a clash on A1 leaves A2 free ===")
    rejects(SeatUnavailableError, lambda: service.hold("s1", "x", ["A2", "A1"]))
    assert service.available_seats("s1") == ["A2", "B1", "C1"]

    print("=== Confirm is safe to retry; weekend price applies ===")
    assert service.confirm(winners[0].booking_id).state is BookingState.CONFIRMED
    service.confirm(winners[0].booking_id)
    assert charges == [180]
    now[0] = 10_000
    assert "A1" not in service.available_seats("s1")  # confirmed seats never expire

    print("=== A repeated add_show keeps sold seats; callers cannot change a booking ===")
    rejects(DuplicateShowError, lambda: service.add_show(Show("s1", "PVR", "Dune", datetime(2026, 1, 3, 18), seats)))
    assert "A1" not in service.available_seats("s1")
    cheap = service.hold("s1", "mallory", ["A2"])
    cheap.amount = 0
    service.confirm(cheap.booking_id)
    assert charges == [180, 180]
    rejects(ValueError, lambda: BookingService(gateway, hold_s=float("nan")))

    print("=== Hold expires after 10 minutes and cannot be paid ===")
    late = service.hold("s2", "slow", ["B1"])
    now[0] += 599
    rejects(SeatUnavailableError, lambda: service.hold("s2", "y", ["B1"]))
    now[0] += 1
    taken_over = service.hold("s2", "y", ["B1"])
    rejects(InvalidStateError, lambda: service.confirm(late.booking_id))
    assert taken_over.state is BookingState.HELD

    print("=== Declined payment and cancel both free the seats ===")
    accept[0] = False
    rejects(PaymentFailedError, lambda: service.confirm(taken_over.booking_id))
    service.cancel(service.hold("s2", "z", ["B1"]).booking_id)
    assert "B1" in service.available_seats("s2")

    print("=== The hold cannot expire while the payment is running ===")
    def slow_payment(_user: str, _amount: int, _key: str) -> bool:
        now[0] += 5000
        rejects(SeatUnavailableError, lambda: slow.hold("s1", "thief", ["C1"]))
        return True

    slow = BookingService(slow_payment, clock=lambda: now[0])
    slow.add_show(Show("s1", "PVR", "Dune", datetime(2026, 1, 3, 18), seats))
    assert slow.confirm(slow.hold("s1", "u", ["C1"]).booking_id).state is BookingState.CONFIRMED

    print("=== A payment timeout keeps the seats until the outcome is known ===")
    keys: List[str] = []

    def silent_gateway(_user: str, _amount: int, key: str) -> bool:
        keys.append(key)
        raise TimeoutError("no answer")

    unsure = BookingService(silent_gateway, clock=lambda: now[0])
    unsure.add_show(Show("s1", "PVR", "Dune", datetime(2026, 1, 3, 18), seats))
    first, second = unsure.hold("s1", "u", ["A1"]), unsure.hold("s1", "u", ["A2"])
    for booking in (first, second):
        rejects(PaymentUnknownError, lambda: unsure.confirm(booking.booking_id))
        rejects(InvalidStateError, lambda: unsure.confirm(booking.booking_id))  # never charges again
        rejects(InvalidStateError, lambda: unsure.cancel(booking.booking_id))
    now[0] += 10_000
    assert unsure.available_seats("s1") == ["B1", "C1"] and len(set(keys)) == len(keys) == 2
    assert unsure.resolve_payment(first.booking_id, paid=True).state is BookingState.CONFIRMED
    unsure.resolve_payment(second.booking_id, paid=False)
    assert unsure.resolve_payment(first.booking_id, paid=True).state is BookingState.CONFIRMED  # repeated
    assert unsure.resolve_payment(second.booking_id, paid=False).state is BookingState.RELEASED
    rejects(InvalidStateError, lambda: unsure.resolve_payment(second.booking_id, paid=True))  # needs a refund
    rejects(InvalidStateError, lambda: unsure.resolve_payment(first.booking_id, paid=False))
    assert unsure.available_seats("s1") == ["A2", "B1", "C1"]
    print("BookMyShow verified!")
