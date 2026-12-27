"""
Multilevel Parking Lot - SDE-III Machine Coding Solution

Allocation: free spots sit in one heap per spot type, ordered by (floor, spot id), so
            the nearest free spot is found in O(log n) without scanning floors.
Strategy  : SpotPolicy decides which spot types fit a vehicle; FeeStrategy prices a stay.
Threads   : one lock makes "find a spot and take it" a single step for every gate.
            Strategies are caller code, so they run outside that lock.
Money is in integer minor units. The clock is injected, so tests control time.
"""

from __future__ import annotations

import heapq
import itertools
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol


class ParkingError(Exception):
    """Base error for the parking lot."""


class LotFullError(ParkingError):
    pass


class AlreadyParkedError(ParkingError):
    pass


class TicketNotFoundError(ParkingError):
    """The ticket never existed, or the vehicle has already left."""


class InvalidLayoutError(ParkingError):
    pass


class InvalidVehicleError(ParkingError):
    pass


class InvalidFeeError(ParkingError):
    pass


class VehicleType(Enum):
    MOTORCYCLE = auto()
    CAR = auto()
    TRUCK = auto()
    ELECTRIC = auto()


class SpotType(Enum):
    MOTORCYCLE = auto()
    COMPACT = auto()
    LARGE = auto()
    EV = auto()


@dataclass(frozen=True)
class Vehicle:
    plate: str
    vehicle_type: VehicleType

    def __post_init__(self) -> None:
        if not self.plate.strip():
            raise InvalidVehicleError("the plate must not be empty")


@dataclass(frozen=True, order=True)
class Spot:
    floor: int
    spot_id: str


@dataclass(frozen=True)
class Ticket:
    ticket_id: int
    vehicle: Vehicle
    spot: Spot
    spot_type: SpotType
    entered_at: float


@dataclass(frozen=True)
class Receipt:
    ticket: Ticket
    left_at: float
    fee: int


class SpotPolicy(Protocol):
    def allowed(self, vehicle_type: VehicleType) -> Sequence[SpotType]:
        """Spot types this vehicle may use, best first."""
        ...


class DefaultSpotPolicy:
    FITS: Mapping[VehicleType, Sequence[SpotType]] = {
        VehicleType.MOTORCYCLE: (SpotType.MOTORCYCLE, SpotType.COMPACT, SpotType.LARGE),
        VehicleType.CAR: (SpotType.COMPACT, SpotType.LARGE),
        VehicleType.TRUCK: (SpotType.LARGE,),
        VehicleType.ELECTRIC: (SpotType.EV, SpotType.COMPACT, SpotType.LARGE),
    }

    def allowed(self, vehicle_type: VehicleType) -> Sequence[SpotType]:
        return self.FITS[vehicle_type]


class FeeStrategy(Protocol):
    def fee(self, ticket: Ticket, left_at: float) -> int: ...


class HourlyFee:
    """Every started hour is charged, with a minimum of one."""

    RATES: Mapping[VehicleType, int] = {
        VehicleType.MOTORCYCLE: 1000,
        VehicleType.CAR: 2500,
        VehicleType.TRUCK: 5000,
        VehicleType.ELECTRIC: 3000,
    }

    def fee(self, ticket: Ticket, left_at: float) -> int:
        seconds = max(0.0, left_at - ticket.entered_at)
        hours = max(1, int(-(-seconds // 3600)))  # ceiling division
        return hours * self.RATES[ticket.vehicle.vehicle_type]


class FlatFee:
    def __init__(self, amount: int) -> None:
        if amount < 0:
            raise InvalidFeeError("a fee must not be negative")
        self._amount = amount

    def fee(self, ticket: Ticket, left_at: float) -> int:
        return self._amount


class ParkingLot:
    def __init__(self, spots: Mapping[Spot, SpotType], fees: FeeStrategy | None = None,
                 policy: SpotPolicy | None = None, clock: Callable[[], float] = time.time) -> None:
        if not spots:
            raise InvalidLayoutError("a parking lot needs at least one spot")
        self._fees = fees or HourlyFee()
        self._policy = policy or DefaultSpotPolicy()
        self._clock = clock
        self._free: dict[SpotType, list[Spot]] = {t: [] for t in SpotType}
        for spot, spot_type in spots.items():
            self._free[spot_type].append(spot)
        for heap in self._free.values():
            heapq.heapify(heap)
        self._active: dict[int, Ticket] = {}
        self._plates: set[str] = set()
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def park(self, vehicle: Vehicle) -> Ticket:
        allowed = tuple(self._policy.allowed(vehicle.vehicle_type))
        with self._lock:
            if vehicle.plate in self._plates:
                raise AlreadyParkedError(vehicle.plate)
            entered_at = self._clock()  # may fail, so read it before taking a spot
            for spot_type in allowed:
                if self._free[spot_type]:
                    spot = heapq.heappop(self._free[spot_type])
                    ticket = Ticket(next(self._ids), vehicle, spot, spot_type, entered_at)
                    self._active[ticket.ticket_id] = ticket
                    self._plates.add(vehicle.plate)
                    return ticket
        raise LotFullError(f"no spot for a {vehicle.vehicle_type.name.lower()}")

    def leave(self, ticket_id: int) -> Receipt:
        with self._lock:
            ticket = self._active.get(ticket_id)
        if ticket is None:
            raise TicketNotFoundError(str(ticket_id))
        # If pricing fails, nothing has changed yet: the vehicle is still parked.
        left_at = self._clock()
        receipt = Receipt(ticket, left_at, self._fees.fee(ticket, left_at))
        with self._lock:
            if self._active.pop(ticket_id, None) is None:
                raise TicketNotFoundError(str(ticket_id))  # another gate finished first
            self._plates.remove(ticket.vehicle.plate)
            heapq.heappush(self._free[ticket.spot_type], ticket.spot)
        return receipt

    def free_spots(self) -> Mapping[SpotType, int]:
        with self._lock:
            return {spot_type: len(heap) for spot_type, heap in self._free.items()}


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    now = [0.0]
    layout = {Spot(1, "C1"): SpotType.COMPACT, Spot(1, "C2"): SpotType.COMPACT,
              Spot(1, "M1"): SpotType.MOTORCYCLE, Spot(2, "C1"): SpotType.COMPACT,
              Spot(2, "L1"): SpotType.LARGE}
    lot = ParkingLot(layout, clock=lambda: now[0])

    print("=== Nearest spot first; a car may use a large spot when compact ones are full ===")
    cars = [lot.park(Vehicle(f"KA-{n}", VehicleType.CAR)) for n in range(4)]
    assert [t.spot for t in cars] == [Spot(1, "C1"), Spot(1, "C2"), Spot(2, "C1"), Spot(2, "L1")]
    rejects(LotFullError, lambda: lot.park(Vehicle("KA-9", VehicleType.CAR)))
    rejects(LotFullError, lambda: lot.park(Vehicle("TR-1", VehicleType.TRUCK)))
    rejects(AlreadyParkedError, lambda: lot.park(Vehicle("KA-0", VehicleType.CAR)))

    print("=== Every started hour is charged; the freed spot is reused ===")
    now[0] = 3600
    assert lot.leave(cars[1].ticket_id).fee == 2500
    now[0] = 3601
    assert lot.leave(cars[0].ticket_id).fee == 5000
    rejects(TicketNotFoundError, lambda: lot.leave(cars[0].ticket_id))
    assert lot.park(Vehicle("EV-1", VehicleType.ELECTRIC)).spot == Spot(1, "C1")

    print("=== A failing fee strategy leaves the vehicle parked ===")
    class BrokenFee:
        def fee(self, ticket: Ticket, left_at: float) -> int:
            raise RuntimeError("price service down")

    broken = ParkingLot({Spot(1, "C1"): SpotType.COMPACT}, fees=BrokenFee())
    stuck = broken.park(Vehicle("X", VehicleType.CAR))
    rejects(RuntimeError, lambda: broken.leave(stuck.ticket_id))
    assert broken.free_spots()[SpotType.COMPACT] == 0

    print("=== A failing clock does not lose a spot; bad input is refused ===")
    def broken_clock() -> float:
        raise TimeoutError("no time")

    timeless = ParkingLot({Spot(1, "C1"): SpotType.COMPACT}, clock=broken_clock)
    rejects(TimeoutError, lambda: timeless.park(Vehicle("X", VehicleType.CAR)))
    assert timeless.free_spots()[SpotType.COMPACT] == 1
    rejects(InvalidVehicleError, lambda: Vehicle(" ", VehicleType.CAR))
    rejects(InvalidFeeError, lambda: FlatFee(-500))

    print("=== 50 cars at parallel gates, 10 spots: 10 get in, each on its own spot ===")
    busy = ParkingLot({Spot(1, f"C{n:02}"): SpotType.COMPACT for n in range(10)}, fees=FlatFee(500))
    parked: list[Ticket] = []

    def arrive(n: int) -> None:
        try:
            parked.append(busy.park(Vehicle(f"P{n}", VehicleType.CAR)))
        except LotFullError:
            pass

    threads = [threading.Thread(target=arrive, args=(n,)) for n in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(parked) == 10 and len({t.spot for t in parked}) == 10

    print("=== The same ticket at 20 exits is paid once ===")
    paid: list[Receipt] = []

    def exit_gate() -> None:
        try:
            paid.append(busy.leave(parked[0].ticket_id))
        except TicketNotFoundError:
            pass

    threads = [threading.Thread(target=exit_gate) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(paid) == 1 and busy.free_spots()[SpotType.COMPACT] == 1
    print("Parking lot verified!")
