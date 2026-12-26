"""
Observer / Event-Bus Pattern (Behavioral) - SDE-III Implementation
Scenario: Live Cricket Match Score Publisher.

Supports match-scoped and wildcard subscribers, thread-safe snapshot dispatch
(never holding locks while running callbacks), re-entrant unsubscribe during
notification, and explicit per-observer failure reporting so one broken
listener neither blocks healthy listeners nor fails silently.
"""

from __future__ import annotations
from dataclasses import dataclass
import threading
from typing import Callable, Dict, List, Optional, Tuple


class ObserverError(Exception):
    """Base domain error for the event publisher."""


class InvalidScoreEventError(ObserverError):
    """Raised when a ScoreEvent violates cricket scoring invariants."""


@dataclass(frozen=True)
class ScoreEvent:
    match_id: str
    runs: int
    wickets: int
    overs: float
    commentary: str

    def __post_init__(self) -> None:
        if not self.match_id.strip():
            raise InvalidScoreEventError("match_id must be non-empty")
        if self.runs < 0:
            raise InvalidScoreEventError(f"runs must be >= 0, got {self.runs}")
        if not (0 <= self.wickets <= 10):
            raise InvalidScoreEventError(f"wickets must be in [0, 10], got {self.wickets}")
        if self.overs < 0:
            raise InvalidScoreEventError(f"overs must be >= 0, got {self.overs}")


ObserverCallback = Callable[[ScoreEvent], None]


@dataclass(frozen=True)
class ObserverFailure:
    observer_name: str
    error: Exception


@dataclass(frozen=True)
class PublishReport:
    match_id: str
    delivered: int
    failures: Tuple[ObserverFailure, ...]

    @property
    def ok(self) -> bool:
        return len(self.failures) == 0


class MatchEventPublisher:
    """
    Thread-safe synchronous Subject / Event Bus with match-level topic isolation.

    Subscribers can listen to a specific `match_id` or pass `match_id=None` for
    all matches. Dispatch snapshots listeners under a lock and invokes callbacks
    outside the lock so re-entrant subscribe/unsubscribe cannot deadlock or skip
    subscribers.
    """

    def __init__(self) -> None:
        self._by_match: Dict[Optional[str], List[ObserverCallback]] = {}
        self._lock = threading.Lock()

    def subscribe(self, observer: ObserverCallback, match_id: Optional[str] = None) -> None:
        with self._lock:
            bucket = self._by_match.setdefault(match_id, [])
            if observer not in bucket:
                bucket.append(observer)

    def unsubscribe(self, observer: ObserverCallback, match_id: Optional[str] = None) -> None:
        with self._lock:
            bucket = self._by_match.get(match_id)
            if bucket and observer in bucket:
                bucket.remove(observer)
                if not bucket:
                    del self._by_match[match_id]

    def notify(self, event: ScoreEvent) -> PublishReport:
        with self._lock:
            # Snapshot both match-specific and wildcard listeners, deduplicating by identity.
            scoped = list(self._by_match.get(event.match_id, ()))
            wildcard = list(self._by_match.get(None, ()))
        snapshot: List[ObserverCallback] = []
        for obs in scoped + wildcard:
            if obs not in snapshot:
                snapshot.append(obs)

        delivered = 0
        failures: List[ObserverFailure] = []
        # Invoke every observer outside the lock so callbacks cannot deadlock the bus.
        for obs in snapshot:
            try:
                obs(event)
                delivered += 1
            except Exception as exc:
                name = getattr(obs, "__name__", obs.__class__.__name__)
                failures.append(ObserverFailure(observer_name=name, error=exc))
        return PublishReport(match_id=event.match_id, delivered=delivered, failures=tuple(failures))


if __name__ == "__main__":
    bus = MatchEventPublisher()

    # 1. Basic delivery + topic isolation between matches
    ind_events: List[ScoreEvent] = []
    eng_events: List[ScoreEvent] = []
    all_events: List[ScoreEvent] = []

    bus.subscribe(ind_events.append, match_id="IND-AUS")
    bus.subscribe(eng_events.append, match_id="ENG-SA")
    bus.subscribe(all_events.append, match_id=None)  # wildcard analytics

    ev1 = ScoreEvent("IND-AUS", 145, 2, 18.1, "1 run to deep midwicket")
    rep1 = bus.notify(ev1)
    assert rep1.ok and rep1.delivered == 2
    assert ind_events == [ev1] and eng_events == [] and all_events == [ev1]

    # 2. Edge case: a raising observer neither blocks healthy observers nor hides silently
    after_crash: List[ScoreEvent] = []

    def crashing_push_service(_event: ScoreEvent) -> None:
        raise ConnectionError("APNs timeout")

    bus.subscribe(crashing_push_service, match_id="IND-AUS")
    bus.subscribe(after_crash.append, match_id="IND-AUS")

    ev2 = ScoreEvent("IND-AUS", 151, 2, 18.2, "SIX! Smashed over long-on!")
    rep2 = bus.notify(ev2)
    assert not rep2.ok
    assert rep2.delivered == 3  # ind_events, after_crash, all_events all succeeded
    assert len(rep2.failures) == 1
    assert rep2.failures[0].observer_name == "crashing_push_service"
    assert isinstance(rep2.failures[0].error, ConnectionError)
    assert after_crash == [ev2]

    # 3. Edge case: observer unsubscribes itself mid-notification without skipping next observer
    bus.unsubscribe(crashing_push_service, match_id="IND-AUS")
    called_order: List[str] = []

    def one_shot_observer(event: ScoreEvent) -> None:
        called_order.append("one_shot")
        bus.unsubscribe(one_shot_observer, match_id=event.match_id)

    def second_observer(_event: ScoreEvent) -> None:
        called_order.append("second")

    bus.subscribe(one_shot_observer, match_id="ENG-SA")
    bus.subscribe(second_observer, match_id="ENG-SA")

    ev3 = ScoreEvent("ENG-SA", 50, 1, 6.0, "FOUR through covers")
    rep3 = bus.notify(ev3)
    assert rep3.ok and called_order == ["one_shot", "second"]

    # Second event on ENG-SA must not call one_shot_observer again
    called_order.clear()
    bus.notify(ScoreEvent("ENG-SA", 54, 1, 6.1, "FOUR again"))
    assert called_order == ["second"]

    # 4. Edge case: invalid ScoreEvent is rejected up front
    try:
        ScoreEvent("IND-AUS", -1, 0, 0.0, "bad")
        raise AssertionError("negative runs must fail")
    except InvalidScoreEventError:
        pass

    try:
        ScoreEvent("IND-AUS", 10, 11, 1.0, "bad")
        raise AssertionError("wickets > 10 must fail")
    except InvalidScoreEventError:
        pass

    # 5. Edge case: concurrent publish + subscribe/unsubscribe without deadlocks
    conc_bus = MatchEventPublisher()
    conc_hits = [0]
    hits_lock = threading.Lock()

    def counter(_ev: ScoreEvent) -> None:
        with hits_lock:
            conc_hits[0] += 1

    conc_bus.subscribe(counter, match_id="M1")

    def churn_subscribers() -> None:
        for _ in range(50):
            fn = lambda _e: None
            conc_bus.subscribe(fn, match_id="M1")
            conc_bus.unsubscribe(fn, match_id="M1")

    def publish_many() -> None:
        for i in range(50):
            r = conc_bus.notify(ScoreEvent("M1", i, 0, 1.0, "ball"))
            assert r.ok

    t_sub = threading.Thread(target=churn_subscribers)
    t_pub = threading.Thread(target=publish_many)
    t_sub.start()
    t_pub.start()
    t_sub.join(timeout=3.0)
    t_pub.join(timeout=3.0)
    assert not t_sub.is_alive() and not t_pub.is_alive()
    assert conc_hits[0] == 50

    print("Observer pattern verified!")
