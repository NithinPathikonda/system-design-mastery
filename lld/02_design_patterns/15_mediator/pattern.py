"""
Mediator Pattern (Behavioral) - SDE-III Implementation
Scenario: Air Traffic Control Tower coordinating Aircraft across Runways.

Aircraft never talk directly to one another (avoiding N^2 peer coupling).
Every landing request, emergency priority jump, and runway release flows
through `AirTrafficControlTower`, which enforces single-occupancy runway safety
under a lock while dispatching colleague notifications outside the lock.
"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import threading
from typing import Callable, Deque, Dict, List, Optional, Protocol, Tuple


class MediatorError(Exception):
    """Base error for Air Traffic Control mediator operations."""


class DuplicateAircraftError(MediatorError):
    """Raised when registering an already registered callsign."""


class UnknownAircraftError(MediatorError):
    """Raised when an unregistered aircraft contacts the tower."""


class InvalidOperationError(MediatorError):
    """Raised when releasing a runway not held by that aircraft or duplicating requests."""


@dataclass(frozen=True)
class TowerMessage:
    recipient: str
    event: str
    runway_id: Optional[str] = None
    detail: str = ""


@dataclass(frozen=True)
class DispatchFailure:
    callsign: str
    error: Exception


class TowerMediator(Protocol):
    def register(self, aircraft: AircraftColleague) -> None: ...
    def request_landing(self, callsign: str, *, emergency: bool = False) -> Optional[str]: ...
    def vacate_runway(self, callsign: str, runway_id: str) -> Tuple[Optional[str], Tuple[DispatchFailure, ...]]: ...


class AircraftColleague(Protocol):
    callsign: str

    def on_tower_message(self, message: TowerMessage) -> None: ...


class Aircraft:
    """Colleague: knows only the TowerMediator, never other Aircraft."""

    def __init__(
        self,
        callsign: str,
        tower: TowerMediator,
        *,
        on_message_hook: Optional[Callable[[TowerMessage], None]] = None,
    ) -> None:
        if not callsign.strip():
            raise InvalidOperationError("callsign must be non-empty")
        self.callsign = callsign.strip().upper()
        self._tower = tower
        self._hook = on_message_hook
        self.inbox: List[TowerMessage] = []
        self._lock = threading.Lock()
        self._tower.register(self)

    def request_landing(self, *, emergency: bool = False) -> Optional[str]:
        return self._tower.request_landing(self.callsign, emergency=emergency)

    def vacate_runway(self, runway_id: str) -> Tuple[Optional[str], Tuple[DispatchFailure, ...]]:
        return self._tower.vacate_runway(self.callsign, runway_id)

    def on_tower_message(self, message: TowerMessage) -> None:
        if self._hook is not None:
            self._hook(message)
        with self._lock:
            self.inbox.append(message)


class AirTrafficControlTower:
    """
    Concrete Mediator enforcing single-aircraft runway occupancy, FIFO waiting
    queue with emergency priority, and out-of-lock message delivery.
    """

    def __init__(self, runway_ids: Tuple[str, ...]) -> None:
        if not runway_ids or len(set(runway_ids)) != len(runway_ids):
            raise InvalidOperationError("runway_ids must be non-empty and unique")
        self._runways: Dict[str, Optional[str]] = {r: None for r in runway_ids}
        self._aircraft: Dict[str, AircraftColleague] = {}
        self._emergency_queue: Deque[str] = deque()
        self._normal_queue: Deque[str] = deque()
        # Every message that could not be delivered; a real system alerts on these.
        self.dispatch_failures: List[DispatchFailure] = []
        self._lock = threading.Lock()

    def register(self, aircraft: AircraftColleague) -> None:
        with self._lock:
            if aircraft.callsign in self._aircraft:
                raise DuplicateAircraftError(f"aircraft '{aircraft.callsign}' already registered")
            self._aircraft[aircraft.callsign] = aircraft

    def runway_occupant(self, runway_id: str) -> Optional[str]:
        with self._lock:
            return self._runways[runway_id]

    def _notify_colleague(
        self, colleague: AircraftColleague, msg: TowerMessage
    ) -> Optional[DispatchFailure]:
        try:
            colleague.on_tower_message(msg)
            return None
        except Exception as exc:
            failure = DispatchFailure(colleague.callsign, exc)
            with self._lock:
                self.dispatch_failures.append(failure)
            return failure

    def request_landing(self, callsign: str, *, emergency: bool = False) -> Optional[str]:
        assigned_runway: Optional[str] = None
        notifications: List[Tuple[AircraftColleague, TowerMessage]] = []

        with self._lock:
            colleague = self._aircraft.get(callsign)
            if colleague is None:
                raise UnknownAircraftError(f"unknown callsign '{callsign}'")
            if callsign in self._runways.values():
                raise InvalidOperationError(f"aircraft '{callsign}' already occupies a runway")
            if callsign in self._emergency_queue or callsign in self._normal_queue:
                raise InvalidOperationError(f"aircraft '{callsign}' is already queued")

            for rw, occupant in self._runways.items():
                if occupant is None:
                    self._runways[rw] = callsign
                    assigned_runway = rw
                    notifications.append(
                        (colleague, TowerMessage(callsign, "CLEARED_TO_LAND", rw))
                    )
                    break

            if assigned_runway is None:
                if emergency:
                    self._emergency_queue.append(callsign)
                else:
                    self._normal_queue.append(callsign)
                notifications.append(
                    (colleague, TowerMessage(callsign, "HOLD_PATTERN", None, "all runways busy"))
                )

        # Deliver notifications completely outside _lock.
        for target, msg in notifications:
            self._notify_colleague(target, msg)
        return assigned_runway

    def vacate_runway(
        self, callsign: str, runway_id: str
    ) -> Tuple[Optional[str], Tuple[DispatchFailure, ...]]:
        """
        Frees `runway_id` and immediately assigns it to the next waiting aircraft
        (emergency queue ahead of normal FIFO queue).
        Returns (next_cleared_callsign, dispatch_failures).
        """
        next_callsign: Optional[str] = None
        notifications: List[Tuple[AircraftColleague, TowerMessage]] = []

        with self._lock:
            if runway_id not in self._runways:
                raise InvalidOperationError(f"unknown runway '{runway_id}'")
            if self._runways[runway_id] != callsign:
                raise InvalidOperationError(
                    f"aircraft '{callsign}' does not hold runway '{runway_id}'"
                )

            self._runways[runway_id] = None
            if self._emergency_queue:
                next_callsign = self._emergency_queue.popleft()
            elif self._normal_queue:
                next_callsign = self._normal_queue.popleft()

            if next_callsign is not None:
                self._runways[runway_id] = next_callsign
                notifications.append(
                    (
                        self._aircraft[next_callsign],
                        TowerMessage(next_callsign, "CLEARED_TO_LAND", runway_id),
                    )
                )

            # Notify departing plane and broadcast runway update to remaining registered aircraft.
            for cs, peer in self._aircraft.items():
                if cs != next_callsign:
                    notifications.append(
                        (peer, TowerMessage(cs, "RUNWAY_STATUS", runway_id, f"vacated_by={callsign}"))
                    )

        failures: List[DispatchFailure] = []
        for target, msg in notifications:
            err = self._notify_colleague(target, msg)
            if err is not None:
                failures.append(err)
        return next_callsign, tuple(failures)


if __name__ == "__main__":
    # 1. Single runway: second plane holds, emergency jumps ahead of normal queue
    tower = AirTrafficControlTower(("RWY-1",))
    f1 = Aircraft("AI101", tower)
    f2 = Aircraft("BA202", tower)
    f3 = Aircraft("MAYDAY1", tower)

    assert f1.request_landing() == "RWY-1"
    assert f2.request_landing() is None
    assert f3.request_landing(emergency=True) is None

    # Vacating RWY-1 grants clearance to MAYDAY1 before BA202
    next_plane, errs = f1.vacate_runway("RWY-1")
    assert next_plane == "MAYDAY1" and errs == ()
    assert tower.runway_occupant("RWY-1") == "MAYDAY1"

    next_plane, errs = f3.vacate_runway("RWY-1")
    assert next_plane == "BA202" and errs == ()
    assert f2.inbox[-1].event == "CLEARED_TO_LAND" and f2.inbox[-1].runway_id == "RWY-1"

    # 2. Edge case: raising colleague callback neither breaks tower state nor blocks other aircraft
    def broken_radio(_msg: TowerMessage) -> None:
        raise RuntimeError("radio static")

    f_broken = Aircraft("BROKEN9", tower, on_message_hook=broken_radio)
    next_plane, errs = f2.vacate_runway("RWY-1")
    assert next_plane is None
    assert len(errs) == 1 and errs[0].callsign == "BROKEN9"
    assert tower.runway_occupant("RWY-1") is None
    assert f1.inbox[-1].event == "RUNWAY_STATUS"

    # 3. Edge case: duplicate callsigns, unknown aircraft, wrong runway vacate, and duplicate queue rejected
    try:
        Aircraft("AI101", tower)
        raise AssertionError("duplicate callsign must fail")
    except DuplicateAircraftError:
        pass

    try:
        tower.request_landing("GHOST99")
        raise AssertionError("unregistered aircraft must fail")
    except UnknownAircraftError:
        pass

    try:
        f1.vacate_runway("RWY-1")  # RWY-1 is currently empty
        raise AssertionError("vacating unheld runway must fail")
    except InvalidOperationError:
        pass

    # 4. Edge case: 10 concurrent aircraft across 2 runways never double-occupy a runway
    busy_tower = AirTrafficControlTower(("RWY-A", "RWY-B"))
    landed: List[str] = []
    landed_lock = threading.Lock()
    active_on_runway: Dict[str, int] = {"RWY-A": 0, "RWY-B": 0}
    occ_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def fly(idx: int) -> None:
        cleared = threading.Event()
        assigned: List[str] = []

        def on_msg(msg: TowerMessage) -> None:
            if msg.event == "CLEARED_TO_LAND" and msg.runway_id is not None:
                assigned.append(msg.runway_id)
                cleared.set()

        plane = Aircraft(f"FLT{idx}", busy_tower, on_message_hook=on_msg)
        barrier.wait()
        plane.request_landing(emergency=(idx == 9))
        assert cleared.wait(timeout=3.0), f"{plane.callsign} never received landing clearance!"
        rw = assigned[0]
        with occ_lock:
            active_on_runway[rw] += 1
            assert active_on_runway[rw] == 1, f"collision on {rw}!"
        try:
            with landed_lock:
                landed.append(plane.callsign)
        finally:
            with occ_lock:
                active_on_runway[rw] -= 1
            plane.vacate_runway(rw)

    threads = [threading.Thread(target=fly, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
        assert not t.is_alive()
    assert len(landed) == 10 and len(set(landed)) == 10

    # Regression: a lost clearance must be visible, not silently ignored
    def dead_radio(_message: TowerMessage) -> None:
        raise RuntimeError("radio broken")

    quiet = AirTrafficControlTower(("R9",))
    silent = Aircraft("ZZ9", quiet, on_message_hook=dead_radio)
    assert silent.request_landing() == "R9"
    assert [f.callsign for f in quiet.dispatch_failures] == ["ZZ9"]

    print("Mediator pattern verified!")
