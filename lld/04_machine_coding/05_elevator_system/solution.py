"""
Multi-Car Elevator System - SDE-III Machine Coding Solution

LOOK      : a car keeps its direction while there is work ahead, then turns around.
            Going up it picks up only people who want to go up, unless it is about to turn.
Strategy  : a dispatcher picks the car for a hall call from read-only snapshots.
State     : IDLE, UP or DOWN, plus an out-of-service flag for maintenance.
Simulation: one step moves a car one floor or opens its doors, so tests need no sleeping.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class ElevatorError(Exception):
    """Base error for the elevator system."""


class InvalidFloorError(ElevatorError):
    pass


class InvalidCallError(ElevatorError):
    pass


class UnknownCarError(ElevatorError):
    pass


class OutOfServiceError(ElevatorError):
    pass


class Direction(Enum):
    UP = 1
    DOWN = -1
    IDLE = 0

    @property
    def opposite(self) -> Direction:
        return Direction(-self.value)


@dataclass(frozen=True)
class CarView:
    """What a dispatcher may know about a car."""

    car_id: int
    floor: int
    direction: Direction
    stops: frozenset[int]


class _Car:
    """Every method is called with the system lock held."""

    def __init__(self, car_id: int) -> None:
        self.car_id = car_id
        self.floor = 1
        self.direction = Direction.IDLE
        self.in_service = True
        self.buttons: set[int] = set()
        self.calls: dict[Direction, set[int]] = {Direction.UP: set(), Direction.DOWN: set()}

    @property
    def stops(self) -> frozenset[int]:
        return frozenset(self.buttons | self.calls[Direction.UP] | self.calls[Direction.DOWN])

    def step(self) -> int | None:
        """Serve this floor or move one floor. Returns the floor when the doors open."""
        if not self.stops:
            self.direction = Direction.IDLE
            return None
        if self.direction is Direction.IDLE:
            self.direction = self._first_direction()
        if self._serve():
            if not self.stops:
                self.direction = Direction.IDLE
            return self.floor
        if not self._work_ahead():
            self.direction = self.direction.opposite
        self.floor += self.direction.value
        return None

    def _first_direction(self) -> Direction:
        if self.floor in self.calls[Direction.UP]:
            return Direction.UP
        if self.floor in self.calls[Direction.DOWN]:
            return Direction.DOWN
        nearest = min(self.stops, key=lambda stop: (abs(stop - self.floor), stop))
        return Direction.UP if nearest >= self.floor else Direction.DOWN

    def _work_ahead(self) -> bool:
        return any((stop - self.floor) * self.direction.value > 0 for stop in self.stops)

    def _serve(self) -> bool:
        here, same_way = self.floor, self.calls[self.direction]
        opposite_way = self.calls[self.direction.opposite]
        if here in same_way:
            same_way.remove(here)
        elif here in opposite_way and not self._work_ahead():
            self.direction = self.direction.opposite  # turning here, so these people can board
            opposite_way.remove(here)
        elif here not in self.buttons:
            return False
        self.buttons.discard(here)
        return True


class Dispatcher(Protocol):
    def choose(self, cars: Sequence[CarView], floor: int, direction: Direction) -> int: ...


class ShortestTravelDispatcher:
    """Fewest floors a car must travel to serve the call, counting its turn-around."""

    def choose(self, cars: Sequence[CarView], floor: int, direction: Direction) -> int:
        return min(cars, key=lambda car: (self._travel(car, floor, direction), car.car_id)).car_id

    @staticmethod
    def _travel(car: CarView, floor: int, direction: Direction) -> int:
        way = car.direction.value
        if car.direction is Direction.IDLE:
            return abs(floor - car.floor)
        if car.direction is direction and (floor - car.floor) * way >= 0:
            return abs(floor - car.floor)  # on the way
        turn = max({*car.stops, car.floor, floor}, key=lambda stop: stop * way)
        return abs(turn - car.floor) + abs(turn - floor)


class ElevatorSystem:
    def __init__(self, cars: int, floors: int, dispatcher: Dispatcher | None = None) -> None:
        if cars < 1 or floors < 2:
            raise ElevatorError("need at least 1 car and 2 floors")
        self._floors = floors
        self._dispatcher = dispatcher or ShortestTravelDispatcher()
        self._cars = {car_id: _Car(car_id) for car_id in range(1, cars + 1)}
        self._lock = threading.Lock()

    def call(self, floor: int, direction: Direction) -> int:
        """Hall button. Returns the car that will come."""
        self._check_floor(floor)
        top = floor == self._floors and direction is Direction.UP
        bottom = floor == 1 and direction is Direction.DOWN
        if direction is Direction.IDLE or top or bottom:
            raise InvalidCallError(f"cannot go {direction.name} from floor {floor}")
        while True:
            with self._lock:
                for car in self._cars.values():
                    if floor in car.calls[direction]:
                        return car.car_id  # the button is already lit
                views = [CarView(c.car_id, c.floor, c.direction, c.stops)
                         for c in self._cars.values() if c.in_service]
            chosen = self._dispatcher.choose(views, floor, direction)  # caller code: no lock held
            if chosen not in {view.car_id for view in views}:
                raise UnknownCarError(f"the dispatcher chose car {chosen}")
            with self._lock:
                car = self._car(chosen)
                if not car.in_service:
                    continue  # it went out of service meanwhile, so choose again
                if not any(floor in c.calls[direction] for c in self._cars.values()):
                    car.calls[direction].add(floor)
                    return chosen

    def press(self, car_id: int, floor: int) -> None:
        """Button inside a car."""
        self._check_floor(floor)
        with self._lock:
            car = self._car(car_id)
            if not car.in_service:
                raise OutOfServiceError(f"car {car_id}")
            car.buttons.add(floor)

    def set_in_service(self, car_id: int, in_service: bool) -> None:
        """A car leaving service still delivers its passengers; its hall calls move to other cars.

        If the dispatcher fails, the car takes the remaining calls back and stays in service.
        """
        moved: list[tuple[int, Direction]] = []
        with self._lock:
            car = self._car(car_id)
            if not in_service and not any(c.in_service for c in self._cars.values() if c is not car):
                raise OutOfServiceError("the last working car must stay in service")
            car.in_service = in_service
            if not in_service:
                for direction, floors in car.calls.items():
                    moved += [(floor, direction) for floor in floors]
                    floors.clear()
        while moved:
            try:
                self.call(*moved[-1])
            except Exception:
                with self._lock:
                    car.in_service = True
                    for floor, direction in moved:
                        if not any(floor in c.calls[direction] for c in self._cars.values()):
                            car.calls[direction].add(floor)
                raise
            moved.pop()

    def step(self) -> dict[int, int]:
        """Advance every car once. Returns {car id: floor} for the doors that opened."""
        with self._lock:
            opened = {car_id: car.step() for car_id, car in self._cars.items()}
        return {car_id: floor for car_id, floor in opened.items() if floor is not None}

    def view(self, car_id: int) -> CarView:
        with self._lock:
            car = self._car(car_id)
            return CarView(car.car_id, car.floor, car.direction, car.stops)

    def _car(self, car_id: int) -> _Car:
        if car_id not in self._cars:
            raise UnknownCarError(str(car_id))
        return self._cars[car_id]

    def _check_floor(self, floor: int) -> None:
        whole = isinstance(floor, int) and not isinstance(floor, bool)  # 2.5 could never be reached
        if not whole or not 1 <= floor <= self._floors:
            raise InvalidFloorError(str(floor))


if __name__ == "__main__":
    import random

    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    def run(system: ElevatorSystem, steps: int = 200) -> list[tuple[int, int]]:
        return [stop for _ in range(steps) for stop in system.step().items()]

    print("=== A call from the car's own floor opens the doors ===")
    one = ElevatorSystem(cars=1, floors=10)
    one.call(1, Direction.UP)
    assert one.step() == {1: 1} and one.view(1).direction is Direction.IDLE

    print("=== LOOK: going up, people who want to go down are picked up on the way back ===")
    one.press(1, 8)
    one.step()
    one.call(5, Direction.DOWN)
    one.call(4, Direction.UP)
    assert [floor for _, floor in run(one)] == [4, 8, 5]

    print("=== The dispatcher prefers a car that is already on the way ===")
    two = ElevatorSystem(cars=2, floors=10)
    two.press(2, 9)
    for _ in range(3):
        two.step()  # car 2 is at 4 and going up, car 1 waits at 1
    assert two.call(6, Direction.UP) == 2 and two.call(6, Direction.UP) == 2
    assert two.call(3, Direction.UP) == 1

    print("=== Maintenance: calls move to another car, passengers are still delivered ===")
    two.set_in_service(2, False)
    rejects(OutOfServiceError, lambda: two.press(2, 5))
    rejects(OutOfServiceError, lambda: two.set_in_service(1, False))
    assert two.view(1).stops == {3, 6} and two.view(2).stops == {9}
    assert sorted(run(two)) == [(1, 3), (1, 6), (2, 9)]

    print("=== A failing dispatcher does not lose hall calls ===")
    class FlakyDispatcher:
        failing = False

        def choose(self, cars: Sequence[CarView], floor: int, direction: Direction) -> int:
            if self.failing:
                raise TimeoutError("no answer")
            return cars[0].car_id

    flaky = FlakyDispatcher()
    safe = ElevatorSystem(cars=2, floors=10, dispatcher=flaky)
    safe.call(5, Direction.UP)
    safe.call(8, Direction.DOWN)
    flaky.failing = True
    rejects(TimeoutError, lambda: safe.set_in_service(1, False))
    assert safe.view(1).stops == {5, 8}
    flaky.failing = False
    safe.set_in_service(1, False)
    assert not safe.view(1).stops and safe.view(2).stops == {5, 8}

    print("=== Bad requests ===")
    rejects(InvalidFloorError, lambda: two.press(1, 2.5))  # type: ignore[arg-type]
    rejects(InvalidFloorError, lambda: two.call(11, Direction.UP))
    rejects(InvalidCallError, lambda: two.call(10, Direction.UP))
    rejects(InvalidCallError, lambda: two.call(1, Direction.DOWN))
    rejects(UnknownCarError, lambda: two.press(7, 2))

    print("=== Random and parallel calls: every request is served ===")
    rng = random.Random(7)
    for _ in range(300):
        system = ElevatorSystem(cars=3, floors=12)
        for _ in range(15):
            floor = rng.randint(2, 11)
            system.call(floor, rng.choice([Direction.UP, Direction.DOWN]))
            system.press(rng.randint(1, 3), rng.randint(1, 12))
            system.step()
        run(system)
        assert all(not system.view(car).stops for car in (1, 2, 3))
    crowd = ElevatorSystem(cars=3, floors=30)
    threads = [threading.Thread(target=crowd.call, args=(2 + n % 28, Direction.UP)) for n in range(100)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(floor for _, floor in run(crowd)) == list(range(2, 30))  # each call served once
    print("Elevator system verified!")
