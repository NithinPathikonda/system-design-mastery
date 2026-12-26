"""
In-Memory Feature Store - AI/ML Machine Coding Solution

Two stores, one definition:
- Offline store: full history, answers "what did we know at time T?" for training.
- Online store: latest value per entity, answers in O(1) for serving.

The hard part is the point-in-time join. Joining a label with a value that only
became known later leaks the future: great offline metrics, bad production model.
"""

from __future__ import annotations
from bisect import bisect_right, insort
from dataclasses import dataclass
import threading
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

Value = object
SeriesKey = Tuple[str, str]  # (feature name, entity id)


class FeatureStoreError(Exception):
    """Base error for the feature store."""


class UnknownFeatureError(FeatureStoreError):
    pass


class FeatureAlreadyRegisteredError(FeatureStoreError):
    pass


class InvalidTimestampError(FeatureStoreError):
    pass


@dataclass(frozen=True)
class FeatureDefinition:
    name: str
    ttl_s: float  # older values are treated as missing, offline and online alike
    default: Value = None


@dataclass(frozen=True)
class FeatureEvent:
    """event_time: when it happened. available_time: when our system knew about it."""
    feature: str
    entity_id: str
    value: Value
    event_time: float
    available_time: float


@dataclass(frozen=True)
class LabelRow:
    entity_id: str
    timestamp: float  # the moment the prediction would have been made
    label: Value


@dataclass(frozen=True)
class TrainingRow:
    entity_id: str
    timestamp: float
    features: Mapping[str, Value]
    label: Value


class OfflineStore:
    """Append-only history per series, kept sorted by event time."""

    def __init__(self) -> None:
        # (event_time, sequence, event). The unique sequence keeps events from being compared.
        self._series: Dict[SeriesKey, List[Tuple[float, int, FeatureEvent]]] = {}
        self._sequence = 0

    def append(self, event: FeatureEvent) -> None:
        self._sequence += 1
        insort(self._series.setdefault((event.feature, event.entity_id), []),
               (event.event_time, self._sequence, event))

    def as_of(self, feature: str, entity_id: str, at: float, ttl_s: float) -> Optional[FeatureEvent]:
        series = self._series.get((feature, entity_id), [])
        i = bisect_right(series, at, key=lambda row: row[0]) - 1
        while i >= 0 and at - series[i][0] <= ttl_s:
            if series[i][2].available_time <= at:
                return series[i][2]
            i -= 1  # it had happened, but we had not ingested it yet
        return None


class OnlineStore:
    def __init__(self) -> None:
        self._latest: Dict[SeriesKey, FeatureEvent] = {}

    def put(self, event: FeatureEvent) -> bool:
        """Compare on event time: a late event must not overwrite a newer value."""
        key = (event.feature, event.entity_id)
        current = self._latest.get(key)
        if current is not None and current.event_time > event.event_time:
            return False
        self._latest[key] = event
        return True

    def get(self, feature: str, entity_id: str) -> Optional[FeatureEvent]:
        return self._latest.get((feature, entity_id))


class FeatureStore:
    """Facade. One write path feeds both stores, which is what prevents skew."""

    def __init__(self) -> None:
        self._definitions: Dict[str, FeatureDefinition] = {}
        self._offline = OfflineStore()
        self._online = OnlineStore()
        self._lock = threading.RLock()

    def register(self, definition: FeatureDefinition) -> None:
        with self._lock:
            if definition.name in self._definitions:
                raise FeatureAlreadyRegisteredError(definition.name)
            self._definitions[definition.name] = definition

    def ingest(self, event: FeatureEvent) -> None:
        if event.available_time < event.event_time:
            raise InvalidTimestampError("a value cannot be known before it happened")
        with self._lock:
            self._definition(event.feature)
            self._offline.append(event)
            self._online.put(event)

    def get_online(self, entity_id: str, features: Sequence[str], now: float) -> Dict[str, Value]:
        with self._lock:
            result: Dict[str, Value] = {}
            for name in features:
                definition = self._definition(name)
                event = self._online.get(name, entity_id)
                fresh = event is not None and now - event.event_time <= definition.ttl_s
                result[name] = event.value if fresh else definition.default
            return result

    def build_training_set(self, labels: Sequence[LabelRow], features: Sequence[str]) -> List[TrainingRow]:
        with self._lock:
            rows = []
            for row in labels:
                values: Dict[str, Value] = {}
                for name in features:
                    definition = self._definition(name)
                    event = self._offline.as_of(name, row.entity_id, row.timestamp, definition.ttl_s)
                    values[name] = event.value if event is not None else definition.default
                rows.append(TrainingRow(row.entity_id, row.timestamp, values, row.label))
            return rows

    def _definition(self, name: str) -> FeatureDefinition:
        try:
            return self._definitions[name]
        except KeyError:
            raise UnknownFeatureError(name) from None


if __name__ == "__main__":
    store = FeatureStore()
    store.register(FeatureDefinition("orders_7d", ttl_s=100, default=0))
    F = ["orders_7d"]

    def at(t: float) -> Value:
        return store.build_training_set([LabelRow("u1", t, 1)], F)[0].features["orders_7d"]

    store.ingest(FeatureEvent("orders_7d", "u1", 3, event_time=10, available_time=10))
    store.ingest(FeatureEvent("orders_7d", "u1", 8, event_time=50, available_time=60))

    print("=== Point-in-time join never sees the future ===")
    assert at(5) == 0       # nothing known yet -> default
    assert at(10) == 3      # boundary is inclusive
    assert at(49) == 3
    assert at(55) == 3      # happened at 50, but only ingested at 60
    assert at(60) == 8

    print("=== TTL applies offline and online ===")
    assert at(150) == 8 and at(151) == 0
    assert store.get_online("u1", F, now=150) == {"orders_7d": 8}
    assert store.get_online("u1", F, now=151) == {"orders_7d": 0}

    print("=== A late event joins history but does not clobber the online value ===")
    store.ingest(FeatureEvent("orders_7d", "u1", 5, event_time=30, available_time=70))
    assert store.get_online("u1", F, now=70) == {"orders_7d": 8}
    assert at(40) == 3      # still 3: the late value was unknown at t=40

    print("=== No training-serving skew: replayed serving equals the training set ===")
    live = FeatureStore()
    live.register(FeatureDefinition("clicks", ttl_s=25, default=0))
    served = []
    for t in range(0, 200, 10):
        if t % 30 == 0:
            live.ingest(FeatureEvent("clicks", "u1", t, event_time=t, available_time=t))
        served.append(live.get_online("u1", ["clicks"], now=t))
    trained = live.build_training_set([LabelRow("u1", t, 0) for t in range(0, 200, 10)], ["clicks"])
    assert served == [dict(r.features) for r in trained]

    print("=== Errors ===")
    for action, error in (
        (lambda: store.get_online("u1", ["nope"], 0), UnknownFeatureError),
        (lambda: store.register(FeatureDefinition("orders_7d", 1)), FeatureAlreadyRegisteredError),
        (lambda: store.ingest(FeatureEvent("orders_7d", "u1", 1, 10, 5)), InvalidTimestampError),
    ):
        try:
            action()
            raise AssertionError("should have failed")
        except error:
            pass
    print("Feature store verified!")
