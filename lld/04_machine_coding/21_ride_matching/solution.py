"""
Ride Matching & Dispatch System (Uber / Lyft) - SDE-III Machine Coding Solution

Highlights:
- 2D grid spatial index for nearby driver discovery without full-fleet scans.
- Coordinated Ride and Driver state machines with compound atomic guards
  (status == OFFERED AND current_ride_id == ride_id) so a late offer timeout
  can NEVER release a driver who already accepted (zero double-booking).
- MatchingStrategy, PricingStrategy, PaymentGateway, and RideListeners all run
  strictly outside the dispatch lock.
- Idempotent ride requests and safe FarePaymentUnknownError handling on payment
  timeout (driver is still freed; rider is never double-charged).
"""

from __future__ import annotations

import itertools
import math
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class DispatchError(Exception):
    """Base error for ride matching and dispatch."""


class InvalidInputError(DispatchError):
    """Raised on invalid coordinates, IDs, ratings, or TTLs."""


class NotFoundError(DispatchError):
    """Raised when a driver or ride does not exist."""


class NoDriverAvailableError(DispatchError):
    """Raised when no eligible driver is available within range."""


class OfferExpiredError(DispatchError):
    """Raised when a driver tries to accept an expired offer."""


class InvalidStateError(DispatchError):
    """Raised on an illegal ride or driver state transition."""


class IdempotencyConflictError(DispatchError):
    """Raised when an idempotency_key is reused with different trip parameters."""


class FarePaymentUnknownError(DispatchError):
    """Raised when fare capture timed out; ride completed & driver freed, reconcile payment."""


class FarePaymentDeclinedError(DispatchError):
    """Raised when fare capture was definitively declined by the gateway."""


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class VehicleType(Enum):
    AUTO = auto()
    SEDAN = auto()
    SUV = auto()


class DriverStatus(Enum):
    OFFLINE = auto()
    AVAILABLE = auto()
    OFFERED = auto()
    ON_TRIP = auto()


class RideState(Enum):
    SEARCHING = auto()
    OFFERED = auto()
    ACCEPTED = auto()
    IN_PROGRESS = auto()
    COMPLETED = auto()
    CANCELLED = auto()


class PaymentState(Enum):
    UNPAID = auto()
    CHARGING = auto()
    PAID = auto()
    DECLINED = auto()
    UNKNOWN = auto()


@dataclass(frozen=True)
class Location:
    x: float
    y: float

    def distance_to(self, other: Location) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass(frozen=True)
class DriverSnapshot:
    driver_id: str
    name: str
    vehicle_type: VehicleType
    rating: float
    location: Location
    status: DriverStatus
    current_ride_id: str | None


@dataclass(frozen=True)
class Ride:
    ride_id: str
    rider_id: str
    pickup: Location
    dropoff: Location
    vehicle_type: VehicleType
    estimated_fare_minor: int
    state: RideState
    driver_id: str | None
    payment_state: PaymentState
    payment_tx_id: str | None = None


@dataclass(frozen=True)
class ChargeResult:
    ok: bool
    tx_id: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Protocols & Strategies
# ---------------------------------------------------------------------------


class PricingStrategy(Protocol):
    def estimate_minor(
        self,
        pickup: Location,
        dropoff: Location,
        vehicle_type: VehicleType,
        surge_numerator: int = 100,
    ) -> int: ...


class DistancePricingStrategy:
    """Integer minor-unit fare calculation (no floating-point money)."""

    _BASE_MINOR = {
        VehicleType.AUTO: 3000,
        VehicleType.SEDAN: 5000,
        VehicleType.SUV: 8000,
    }
    _PER_UNIT_MINOR = {
        VehicleType.AUTO: 1000,
        VehicleType.SEDAN: 1500,
        VehicleType.SUV: 2200,
    }

    def estimate_minor(
        self,
        pickup: Location,
        dropoff: Location,
        vehicle_type: VehicleType,
        surge_numerator: int = 100,
    ) -> int:
        # Round distance up to integer tenths of a unit for deterministic integer arithmetic
        dist_tenths = math.ceil(pickup.distance_to(dropoff) * 10)
        base = self._BASE_MINOR[vehicle_type]
        var = (dist_tenths * self._PER_UNIT_MINOR[vehicle_type]) // 10
        return ((base + var) * surge_numerator) // 100


class MatchingStrategy(Protocol):
    def rank_and_pick(
        self,
        pickup: Location,
        candidates: Sequence[DriverSnapshot],
    ) -> DriverSnapshot: ...


class NearestHighestRatedStrategy:
    def rank_and_pick(
        self,
        pickup: Location,
        candidates: Sequence[DriverSnapshot],
    ) -> DriverSnapshot:
        if not candidates:
            raise NoDriverAvailableError("no candidate drivers")
        return min(
            candidates,
            key=lambda d: (round(pickup.distance_to(d.location), 6), -d.rating, d.driver_id),
        )


class FarePaymentGateway(Protocol):
    def charge(self, ride_id: str, rider_id: str, amount_minor: int) -> ChargeResult: ...


RideListener = Callable[[Ride], None]
ListenerErrorHook = Callable[[RideListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State & Spatial Grid
# ---------------------------------------------------------------------------


@dataclass
class _DriverState:
    driver_id: str
    name: str
    vehicle_type: VehicleType
    rating: float
    location: Location
    status: DriverStatus = DriverStatus.AVAILABLE
    current_ride_id: str | None = None
    offer_expires_at: float | None = None

    def snapshot(self) -> DriverSnapshot:
        return DriverSnapshot(
            driver_id=self.driver_id,
            name=self.name,
            vehicle_type=self.vehicle_type,
            rating=self.rating,
            location=self.location,
            status=self.status,
            current_ride_id=self.current_ride_id,
        )


@dataclass
class _RideState:
    ride_id: str
    rider_id: str
    pickup: Location
    dropoff: Location
    vehicle_type: VehicleType
    estimated_fare_minor: int
    state: RideState = RideState.SEARCHING
    driver_id: str | None = None
    offer_expires_at: float | None = None
    payment_state: PaymentState = PaymentState.UNPAID
    payment_tx_id: str | None = None

    def snapshot(self) -> Ride:
        return Ride(
            ride_id=self.ride_id,
            rider_id=self.rider_id,
            pickup=self.pickup,
            dropoff=self.dropoff,
            vehicle_type=self.vehicle_type,
            estimated_fare_minor=self.estimated_fare_minor,
            state=self.state,
            driver_id=self.driver_id,
            payment_state=self.payment_state,
            payment_tx_id=self.payment_tx_id,
        )


class _SpatialGrid:
    def __init__(self, cell_size: float = 5.0) -> None:
        self._cell_size = cell_size
        self._cells: dict[tuple[int, int], set[str]] = {}
        self._driver_cell: dict[str, tuple[int, int]] = {}

    def _cell_of(self, loc: Location) -> tuple[int, int]:
        return (math.floor(loc.x / self._cell_size), math.floor(loc.y / self._cell_size))

    def upsert(self, driver_id: str, loc: Location) -> None:
        new_cell = self._cell_of(loc)
        old_cell = self._driver_cell.get(driver_id)
        if old_cell == new_cell:
            return
        if old_cell is not None:
            bucket = self._cells.get(old_cell)
            if bucket is not None:
                bucket.discard(driver_id)
                if not bucket:
                    del self._cells[old_cell]
        self._cells.setdefault(new_cell, set()).add(driver_id)
        self._driver_cell[driver_id] = new_cell

    def nearby_driver_ids(self, loc: Location, max_radius: float) -> set[str]:
        cx, cy = self._cell_of(loc)
        ring = max(1, math.ceil(max_radius / self._cell_size))
        found: set[str] = set()
        for dx in range(-ring, ring + 1):
            for dy in range(-ring, ring + 1):
                found |= self._cells.get((cx + dx, cy + dy), set())
        return found


# ---------------------------------------------------------------------------
# Ride Matching & Dispatch Service
# ---------------------------------------------------------------------------


class RideMatchingService:
    def __init__(
        self,
        pricing: PricingStrategy | None = None,
        matching: MatchingStrategy | None = None,
        payment_gateway: FarePaymentGateway | None = None,
        offer_ttl_s: float = 15.0,
        search_radius: float = 20.0,
        cell_size: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(offer_ttl_s, bool) or offer_ttl_s <= 0:
            raise InvalidInputError("offer_ttl_s must be > 0")
        if isinstance(search_radius, bool) or search_radius <= 0:
            raise InvalidInputError("search_radius must be > 0")
        self._pricing: PricingStrategy = pricing or DistancePricingStrategy()
        self._matching: MatchingStrategy = matching or NearestHighestRatedStrategy()
        self._payment = payment_gateway
        self._offer_ttl_s = offer_ttl_s
        self._search_radius = search_radius
        self._clock = clock
        self._on_listener_error = on_listener_error
        self._grid = _SpatialGrid(cell_size=cell_size)
        self._drivers: dict[str, _DriverState] = {}
        self._rides: dict[str, _RideState] = {}
        # idempotency_key -> (fingerprint, ride_id)
        self._idempotency: dict[str, tuple[tuple[object, ...], str]] = {}
        self._listeners: list[RideListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def register_driver(
        self,
        driver_id: str,
        name: str,
        vehicle_type: VehicleType,
        location: Location,
        rating: float = 5.0,
    ) -> None:
        if not driver_id or not name or not (1.0 <= rating <= 5.0):
            raise InvalidInputError("invalid driver registration details")
        with self._lock:
            if driver_id in self._drivers:
                raise InvalidInputError(f"driver '{driver_id}' already registered")
            self._drivers[driver_id] = _DriverState(driver_id, name, vehicle_type, rating, location)
            self._grid.upsert(driver_id, location)

    def update_driver_location(self, driver_id: str, location: Location) -> None:
        with self._lock:
            drv = self._drivers.get(driver_id)
            if drv is None:
                raise NotFoundError(f"driver '{driver_id}' not found")
            drv.location = location
            self._grid.upsert(driver_id, location)

    def add_listener(self, listener: RideListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def get_ride(self, ride_id: str) -> Ride:
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.state is RideState.OFFERED and ride.driver_id is not None:
                self._expire_driver_offer_if_needed_locked(self._drivers[ride.driver_id])
            return ride.snapshot()

    def get_driver(self, driver_id: str) -> DriverSnapshot:
        with self._lock:
            drv = self._drivers.get(driver_id)
            if drv is None:
                raise NotFoundError(f"driver '{driver_id}' not found")
            self._expire_driver_offer_if_needed_locked(drv)
            return drv.snapshot()

    def _notify(self, ride: Ride, listeners: list[RideListener]) -> None:
        for listener in listeners:
            try:
                listener(ride)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def _expire_driver_offer_if_needed_locked(self, drv: _DriverState) -> bool:
        """
        Safely expire a timed-out OFFERED hold ONLY if status is still OFFERED.
        Never touches ON_TRIP drivers!
        """
        if (
            drv.status is DriverStatus.OFFERED
            and drv.offer_expires_at is not None
            and self._clock() >= drv.offer_expires_at
        ):
            rid = drv.current_ride_id
            drv.status = DriverStatus.AVAILABLE
            drv.current_ride_id = None
            drv.offer_expires_at = None
            if rid is not None:
                ride = self._rides.get(rid)
                if ride is not None and ride.state is RideState.OFFERED and ride.driver_id == drv.driver_id:
                    ride.state = RideState.SEARCHING
                    ride.driver_id = None
                    ride.offer_expires_at = None
            return True
        return False

    def request_ride(
        self,
        rider_id: str,
        pickup: Location,
        dropoff: Location,
        vehicle_type: VehicleType,
        surge_numerator: int = 100,
        idempotency_key: str | None = None,
    ) -> Ride:
        if not rider_id:
            raise InvalidInputError("rider_id must be non-empty")
        if isinstance(surge_numerator, bool) or surge_numerator < 100:
            raise InvalidInputError("surge_numerator must be >= 100")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fingerprint: tuple[object, ...] = (rider_id, pickup, dropoff, vehicle_type, surge_numerator)
        # Run pricing strategy outside lock
        estimated_fare = self._pricing.estimate_minor(pickup, dropoff, vehicle_type, surge_numerator)

        with self._lock:
            if idempotency_key is not None:
                seen = self._idempotency.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fingerprint:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different trip parameters"
                        )
                    return self._rides[seen[1]].snapshot()

            rid = f"ride-{next(self._seq)}"
            rec = _RideState(
                ride_id=rid,
                rider_id=rider_id,
                pickup=pickup,
                dropoff=dropoff,
                vehicle_type=vehicle_type,
                estimated_fare_minor=estimated_fare,
            )
            self._rides[rid] = rec
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = (fingerprint, rid)
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        return snap

    def offer_to_driver(
        self,
        ride_id: str,
        exclude_driver_ids: frozenset[str] = frozenset(),
    ) -> Ride:
        """Select best nearby available driver outside lock, then claim atomically under lock."""
        while True:
            with self._lock:
                ride = self._rides.get(ride_id)
                if ride is None:
                    raise NotFoundError(f"ride '{ride_id}' not found")
                # Lazily expire if ride's own current offer timed out
                if ride.state is RideState.OFFERED and ride.driver_id is not None:
                    self._expire_driver_offer_if_needed_locked(self._drivers[ride.driver_id])
                if ride.state is not RideState.SEARCHING:
                    raise InvalidStateError(f"cannot offer ride '{ride_id}' in state {ride.state.name}")

                nearby_ids = self._grid.nearby_driver_ids(ride.pickup, self._search_radius)
                candidates: list[DriverSnapshot] = []
                for did in nearby_ids:
                    if did in exclude_driver_ids:
                        continue
                    drv = self._drivers[did]
                    self._expire_driver_offer_if_needed_locked(drv)
                    if (
                        drv.vehicle_type is ride.vehicle_type
                        and drv.status is DriverStatus.AVAILABLE
                        and drv.current_ride_id is None
                        and ride.pickup.distance_to(drv.location) <= self._search_radius
                    ):
                        candidates.append(drv.snapshot())
                if not candidates:
                    raise NoDriverAvailableError(f"no {ride.vehicle_type.name} driver within range")
                pickup = ride.pickup

            # User-supplied MatchingStrategy runs strictly outside self._lock
            chosen = self._matching.rank_and_pick(pickup, tuple(candidates))
            if chosen.driver_id not in {c.driver_id for c in candidates}:
                raise NoDriverAvailableError(f"strategy picked non-candidate '{chosen.driver_id}'")

            # Re-verify ride + driver atomically under lock
            with self._lock:
                ride = self._rides[ride_id]
                if ride.state is not RideState.SEARCHING:
                    raise InvalidStateError(f"ride '{ride_id}' moved to {ride.state.name}")
                drv = self._drivers[chosen.driver_id]
                self._expire_driver_offer_if_needed_locked(drv)
                if drv.status is DriverStatus.AVAILABLE and drv.current_ride_id is None:
                    expires_at = self._clock() + self._offer_ttl_s
                    drv.status = DriverStatus.OFFERED
                    drv.current_ride_id = ride_id
                    drv.offer_expires_at = expires_at
                    ride.state = RideState.OFFERED
                    ride.driver_id = drv.driver_id
                    ride.offer_expires_at = expires_at
                    snap = ride.snapshot()
                    listeners = list(self._listeners)
                    break
                # Driver was claimed concurrently; retry loop with fresh candidates

        self._notify(snap, listeners)
        return snap

    def accept_offer(self, ride_id: str, driver_id: str) -> Ride:
        """Atomically transition OFFERED -> ACCEPTED/ON_TRIP only if hold is still live."""
        with self._lock:
            ride = self._rides.get(ride_id)
            drv = self._drivers.get(driver_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if drv is None:
                raise NotFoundError(f"driver '{driver_id}' not found")

            if self._expire_driver_offer_if_needed_locked(drv):
                raise OfferExpiredError(f"offer for ride '{ride_id}' expired")

            if (
                ride.state is not RideState.OFFERED
                or ride.driver_id != driver_id
                or drv.status is not DriverStatus.OFFERED
                or drv.current_ride_id != ride_id
            ):
                raise InvalidStateError(
                    f"driver '{driver_id}' cannot accept ride '{ride_id}' "
                    f"(ride={ride.state.name}, driver={drv.status.name})"
                )

            drv.status = DriverStatus.ON_TRIP
            drv.offer_expires_at = None
            ride.state = RideState.ACCEPTED
            ride.offer_expires_at = None
            snap = ride.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        return snap

    def release_offer(self, ride_id: str, driver_id: str) -> Ride:
        """
        Release a declined or timed-out offer ONLY if driver is still in OFFERED for this ride.
        If driver already accepted (ON_TRIP), this is a safe no-op preventing double-booking.
        """
        with self._lock:
            ride = self._rides.get(ride_id)
            drv = self._drivers.get(driver_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if drv is None:
                raise NotFoundError(f"driver '{driver_id}' not found")

            # Compound guard: BOTH status == OFFERED AND current_ride_id == ride_id
            if (
                drv.status is DriverStatus.OFFERED
                and drv.current_ride_id == ride_id
                and ride.state is RideState.OFFERED
                and ride.driver_id == driver_id
            ):
                drv.status = DriverStatus.AVAILABLE
                drv.current_ride_id = None
                drv.offer_expires_at = None
                ride.state = RideState.SEARCHING
                ride.driver_id = None
                ride.offer_expires_at = None
                snap = ride.snapshot()
                listeners = list(self._listeners)
            else:
                # Already accepted/started/reassigned: do NOT corrupt driver state!
                return ride.snapshot()

        self._notify(snap, listeners)
        return snap

    def start_ride(self, ride_id: str, driver_id: str) -> Ride:
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.state is not RideState.ACCEPTED or ride.driver_id != driver_id:
                raise InvalidStateError(f"cannot start ride '{ride_id}' in state {ride.state.name}")
            ride.state = RideState.IN_PROGRESS
            snap = ride.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def complete_ride(self, ride_id: str, driver_id: str) -> Ride:
        """Complete trip, free driver at dropoff, and charge fare outside lock."""
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.driver_id != driver_id:
                raise InvalidStateError(f"driver '{driver_id}' is not assigned to ride '{ride_id}'")
            if ride.state is RideState.COMPLETED:
                if ride.payment_state in (PaymentState.CHARGING, PaymentState.UNKNOWN):
                    raise FarePaymentUnknownError(
                        f"fare payment for ride '{ride_id}' is {ride.payment_state.name}; reconcile before retrying"
                    )
                if ride.payment_state is PaymentState.DECLINED:
                    raise FarePaymentDeclinedError(f"fare payment for ride '{ride_id}' was declined")
                return ride.snapshot()
            if ride.state is not RideState.IN_PROGRESS:
                raise InvalidStateError(f"cannot complete ride '{ride_id}' in state {ride.state.name}")

            # Physical trip finished: move to COMPLETED and free driver immediately
            ride.state = RideState.COMPLETED
            drv = self._drivers[driver_id]
            if drv.current_ride_id == ride_id:
                drv.status = DriverStatus.AVAILABLE
                drv.current_ride_id = None
                drv.location = ride.dropoff
                self._grid.upsert(driver_id, ride.dropoff)

            if self._payment is None:
                ride.payment_state = PaymentState.PAID
                snap = ride.snapshot()
                listeners = list(self._listeners)
                need_charge = False
            else:
                ride.payment_state = PaymentState.CHARGING
                amount = ride.estimated_fare_minor
                rider_id = ride.rider_id
                need_charge = True

        if not need_charge:
            self._notify(snap, listeners)
            return snap

        # Charge fare strictly outside self._lock
        assert self._payment is not None
        try:
            res = self._payment.charge(ride_id, rider_id, amount)
        except Exception as exc:
            with self._lock:
                ride.payment_state = PaymentState.UNKNOWN
                snap = ride.snapshot()
                listeners = list(self._listeners)
            self._notify(snap, listeners)
            raise FarePaymentUnknownError(
                f"fare capture outcome unknown for ride '{ride_id}'; driver freed, reconcile payment"
            ) from exc

        with self._lock:
            if res.ok and res.tx_id:
                ride.payment_state = PaymentState.PAID
                ride.payment_tx_id = res.tx_id
                outcome = "paid"
            elif not res.ok:
                ride.payment_state = PaymentState.DECLINED
                outcome = "declined"
                reason = res.reason or "fare declined"
            else:
                ride.payment_state = PaymentState.UNKNOWN
                outcome = "unknown"
            snap = ride.snapshot()
            listeners = list(self._listeners)

        self._notify(snap, listeners)
        if outcome == "declined":
            raise FarePaymentDeclinedError(reason)
        if outcome == "unknown":
            raise FarePaymentUnknownError(f"malformed charge response for ride '{ride_id}'")
        return snap


    def reconcile_fare(self, ride_id: str, actually_paid: bool, tx_id: str | None = None) -> Ride:
        """Settle an UNKNOWN fare after checking with the payment provider."""
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.payment_state is not PaymentState.UNKNOWN:
                raise InvalidStateError(f"ride '{ride_id}' has no unknown fare")
            if actually_paid and not tx_id:
                raise InvalidInputError("tx_id is required when actually_paid=True")
            ride.payment_state = PaymentState.PAID if actually_paid else PaymentState.DECLINED
            ride.payment_tx_id = tx_id if actually_paid else None
            snap = ride.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def retry_fare(self, ride_id: str) -> Ride:
        """Charge again after a definite decline, for example with a new card."""
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.payment_state is not PaymentState.DECLINED or self._payment is None:
                raise InvalidStateError(f"ride '{ride_id}' has no declined fare")
            ride.payment_state = PaymentState.CHARGING  # blocks a concurrent retry
            rider_id, amount = ride.rider_id, ride.estimated_fare_minor
        try:
            result = self._payment.charge(ride_id, rider_id, amount)
        except Exception as exc:
            with self._lock:
                ride.payment_state = PaymentState.UNKNOWN
            raise FarePaymentUnknownError(f"fare for ride '{ride_id}' is unknown") from exc
        with self._lock:
            if result.ok and result.tx_id:
                ride.payment_state = PaymentState.PAID
                ride.payment_tx_id = result.tx_id
            elif not result.ok:
                ride.payment_state = PaymentState.DECLINED
            else:
                ride.payment_state = PaymentState.UNKNOWN
            state = ride.payment_state
            snap = ride.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        if state is PaymentState.DECLINED:
            raise FarePaymentDeclinedError(result.reason or "fare declined")
        if state is PaymentState.UNKNOWN:
            raise FarePaymentUnknownError(f"fare for ride '{ride_id}' is unknown")
        return snap

    def cancel_ride(self, ride_id: str) -> Ride:
        with self._lock:
            ride = self._rides.get(ride_id)
            if ride is None:
                raise NotFoundError(f"ride '{ride_id}' not found")
            if ride.state is RideState.CANCELLED:
                return ride.snapshot()
            if ride.state in (RideState.IN_PROGRESS, RideState.COMPLETED):
                raise InvalidStateError(f"cannot cancel ride in state {ride.state.name}")
            if ride.driver_id is not None:
                drv = self._drivers[ride.driver_id]
                if drv.current_ride_id == ride_id:
                    drv.status = DriverStatus.AVAILABLE
                    drv.current_ride_id = None
                    drv.offer_expires_at = None
                ride.driver_id = None
            ride.state = RideState.CANCELLED
            ride.offer_expires_at = None
            snap = ride.snapshot()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Gateway:
        calls = 0

        def charge(self, ride_id: str, rider_id: str, amount_minor: int) -> ChargeResult:
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("no answer")
            return ChargeResult(ok=True, tx_id="t2")

    now = [0.0]
    service = RideMatchingService(payment_gateway=Gateway(), clock=lambda: now[0])
    vehicle = next(iter(VehicleType))
    service.register_driver("d", "D", vehicle, Location(0, 0))
    ride_id = service.request_ride("u", Location(0, 0), Location(1, 1), vehicle).ride_id
    service.offer_to_driver(ride_id)
    now[0] += 100
    assert service.get_ride(ride_id).state is RideState.SEARCHING  # offer expired
    service.offer_to_driver(ride_id)
    service.accept_offer(ride_id, "d")
    service.start_ride(ride_id, "d")
    try:
        service.complete_ride(ride_id, "d")
    except FarePaymentUnknownError:
        pass
    assert service.reconcile_fare(ride_id, False).payment_state is PaymentState.DECLINED
    assert service.retry_fare(ride_id).payment_state is PaymentState.PAID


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

    class FakeFareGateway:
        def __init__(self, svc_ref: list[RideMatchingService]) -> None:
            self.mode = "ok"
            self.charges: list[tuple[str, int]] = []
            self._svc_ref = svc_ref
            self._seq = itertools.count(1)

        def charge(self, ride_id: str, rider_id: str, amount_minor: int) -> ChargeResult:
            del rider_id
            if self._svc_ref:
                assert not _is_held_here(self._svc_ref[0]._lock), "fare gateway must run outside lock"
            if self.mode == "timeout":
                raise TimeoutError("payment processor timed out")
            if self.mode == "decline":
                return ChargeResult(ok=False, reason="card expired")
            self.charges.append((ride_id, amount_minor))
            return ChargeResult(ok=True, tx_id=f"fare-{next(self._seq)}")

    now = [0.0]
    svc_ref: list[RideMatchingService] = []
    gw = FakeFareGateway(svc_ref)
    listener_errors: list[Exception] = []
    events: list[Ride] = []

    class CheckingMatching(NearestHighestRatedStrategy):
        def rank_and_pick(
            self,
            pickup: Location,
            candidates: Sequence[DriverSnapshot],
        ) -> DriverSnapshot:
            assert not _is_held_here(svc._lock), "MatchingStrategy must run outside lock"
            return super().rank_and_pick(pickup, candidates)

    svc = RideMatchingService(
        matching=CheckingMatching(),
        payment_gateway=gw,
        offer_ttl_s=15.0,
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    svc_ref.append(svc)

    def broken_push(_r: Ride) -> None:
        assert not _is_held_here(svc._lock), "listener must run outside lock"
        raise RuntimeError("push service down")

    svc.add_listener(broken_push)
    svc.add_listener(lambda r: events.append(r))
    svc.register_driver("d1", "Asha", VehicleType.SEDAN, Location(1.0, 1.0), rating=4.9)
    svc.register_driver("d2", "Ravi", VehicleType.SEDAN, Location(1.0, 1.0), rating=4.5)

    print("=== 1. Idempotent request, nearest+highest-rated match, and late release_offer guard ===")
    r1 = svc.request_ride("u1", Location(0.0, 0.0), Location(3.0, 4.0), VehicleType.SEDAN, idempotency_key="trip-1")
    assert svc.request_ride("u1", Location(0.0, 0.0), Location(3.0, 4.0), VehicleType.SEDAN, idempotency_key="trip-1") == r1
    rejects(
        IdempotencyConflictError,
        lambda: svc.request_ride("u1", Location(0.0, 0.0), Location(9.0, 9.0), VehicleType.SEDAN, idempotency_key="trip-1"),
    )
    offered = svc.offer_to_driver(r1.ride_id)
    assert offered.driver_id == "d1"  # equal distance, higher rating wins
    accepted = svc.accept_offer(r1.ride_id, "d1")
    assert accepted.state is RideState.ACCEPTED
    assert svc.get_driver("d1").status is DriverStatus.ON_TRIP

    # CRITICAL REGRESSION: a late offer timeout calling release_offer MUST NOT free an ON_TRIP driver!
    after_late_release = svc.release_offer(r1.ride_id, "d1")
    assert after_late_release.state is RideState.ACCEPTED
    assert svc.get_driver("d1").status is DriverStatus.ON_TRIP
    assert svc.get_driver("d1").current_ride_id == r1.ride_id

    svc.start_ride(r1.ride_id, "d1")
    done = svc.complete_ride(r1.ride_id, "d1")
    assert done.state is RideState.COMPLETED and done.payment_state is PaymentState.PAID
    assert svc.get_driver("d1").status is DriverStatus.AVAILABLE
    assert svc.get_driver("d1").location == Location(3.0, 4.0)
    # Retrying complete_ride does not double-charge
    assert svc.complete_ride(r1.ride_id, "d1") == done and len(gw.charges) == 1
    assert len(listener_errors) > 0 and len(events) == len(listener_errors)

    print("=== 2. Offer expiry frees driver cleanly & rejects stale accept ===")
    r2 = svc.request_ride("u2", Location(3.0, 4.0), Location(5.0, 4.0), VehicleType.SEDAN)
    off2 = svc.offer_to_driver(r2.ride_id)
    assert off2.driver_id == "d1"
    now[0] += 15.0
    rejects(OfferExpiredError, lambda: svc.accept_offer(r2.ride_id, "d1"))
    assert svc.get_driver("d1").status is DriverStatus.AVAILABLE
    assert svc.get_ride(r2.ride_id).state is RideState.SEARCHING
    # Next ride immediately matches d1 cleanly (timeout did not break driver or service)
    r3 = svc.request_ride("u3", Location(3.0, 4.0), Location(6.0, 8.0), VehicleType.SEDAN)
    assert svc.offer_to_driver(r3.ride_id).driver_id == "d1"
    svc.accept_offer(r3.ride_id, "d1")
    svc.start_ride(r3.ride_id, "d1")

    print("=== 3. Fare payment timeout frees driver, marks UNKNOWN, and blocks blind double-charge ===")
    gw.mode = "timeout"
    rejects(FarePaymentUnknownError, lambda: svc.complete_ride(r3.ride_id, "d1"))
    assert svc.get_ride(r3.ride_id).state is RideState.COMPLETED
    assert svc.get_ride(r3.ride_id).payment_state is PaymentState.UNKNOWN
    assert svc.get_driver("d1").status is DriverStatus.AVAILABLE  # driver is not trapped
    rejects(FarePaymentUnknownError, lambda: svc.complete_ride(r3.ride_id, "d1"))
    gw.mode = "ok"

    print("=== 4. Concurrency: 30 rides race for 1 available driver; exactly one gets the offer ===")
    s_conc = RideMatchingService()
    s_conc.register_driver("only", "Only", VehicleType.AUTO, Location(0.0, 0.0))
    rides = [
        s_conc.request_ride(f"rider-{i}", Location(0.5, 0.5), Location(2.0, 2.0), VehicleType.AUTO)
        for i in range(30)
    ]
    barrier = threading.Barrier(30)
    matched: list[Ride] = []
    m_lock = threading.Lock()

    def race_offer(rid: str) -> None:
        barrier.wait()
        try:
            r = s_conc.offer_to_driver(rid)
            with m_lock:
                matched.append(r)
        except NoDriverAvailableError:
            pass

    threads = [threading.Thread(target=race_offer, args=(r.ride_id,)) for r in rides]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(matched) == 1 and matched[0].driver_id == "only"

    print("Ride Matching & Dispatch verified!")
    _check_review_fixes()
