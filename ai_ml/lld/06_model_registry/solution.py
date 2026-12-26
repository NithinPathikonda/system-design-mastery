"""
Model Registry & Canary Router - AI/ML Machine Coding Solution

Manages immutable model versions with metrics and lineage across a strict
lifecycle (STAGING -> CANARY -> PRODUCTION -> ARCHIVED), routes users with
deterministic monotonic canary splits, enforces atomic promotion/rollback,
automatically rolls back on guardrail breaches, and emits audit events.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import hashlib
import logging
import threading
import time
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

Clock = Callable[[], float]
logger = logging.getLogger(__name__)


# --- Exceptions ---------------------------------------------------------------

class RegistryError(Exception):
    """Base error for the model registry and canary router."""


class DuplicateVersionError(RegistryError):
    """Raised when registering an already existing (model_name, version)."""


class VersionNotFoundError(RegistryError):
    """Raised when referencing a model or version that does not exist."""


class InvalidStageTransitionError(RegistryError):
    """Raised when a lifecycle move violates allowed stage transitions."""


class CanaryConflictError(RegistryError):
    """Raised when a canary operation conflicts with current rollout state."""


class InvalidTrafficSplitError(RegistryError):
    """Raised when canary traffic percentage is outside [0, 100]."""


class NoProductionVersionError(RegistryError):
    """Raised when routing traffic for a model with no production version."""


# --- Value objects & lifecycle state ------------------------------------------

class ModelStage(Enum):
    STAGING = "STAGING"
    CANARY = "CANARY"
    PRODUCTION = "PRODUCTION"
    ARCHIVED = "ARCHIVED"


ALLOWED_TRANSITIONS: Mapping[ModelStage, frozenset[ModelStage]] = MappingProxyType(
    {
        ModelStage.STAGING: frozenset({ModelStage.CANARY, ModelStage.ARCHIVED}),
        ModelStage.CANARY: frozenset({ModelStage.PRODUCTION, ModelStage.ARCHIVED}),
        ModelStage.PRODUCTION: frozenset({ModelStage.ARCHIVED}),
        ModelStage.ARCHIVED: frozenset(),
    }
)


@dataclass(frozen=True)
class Lineage:
    dataset_uri: str
    code_commit: str
    parent_version: Optional[str] = None
    hyperparams: Tuple[Tuple[str, object], ...] = ()


@dataclass(frozen=True)
class ModelVersion:
    model_name: str
    version: str
    artifact_uri: str
    metrics: Mapping[str, float]
    lineage: Lineage
    created_at: float


@dataclass(frozen=True)
class VersionRecord:
    spec: ModelVersion
    stage: ModelStage


@dataclass(frozen=True)
class RouteDecision:
    model_name: str
    version: str
    stage: ModelStage
    is_canary: bool


@dataclass(frozen=True)
class CanaryTelemetry:
    model_name: str
    version: str
    requests: int
    errors: int
    max_latency_ms: float
    total_latency_ms: float

    @property
    def error_rate(self) -> float:
        return 0.0 if self.requests == 0 else self.errors / self.requests

    @property
    def avg_latency_ms(self) -> float:
        return 0.0 if self.requests == 0 else self.total_latency_ms / self.requests


@dataclass(frozen=True)
class AuditEvent:
    timestamp: float
    model_name: str
    version: str
    action: str
    from_stage: Optional[ModelStage]
    to_stage: Optional[ModelStage]
    detail: str


AuditListener = Callable[[AuditEvent], None]


# --- Strategies: traffic split & guardrails -----------------------------------

class TrafficSplitStrategy(Protocol):
    def in_canary(self, user_id: str, salt: str, percentage: float) -> bool: ...


class HashBucketSplit:
    """
    Deterministic hash bucketing into 10,000 basis points.
    Same (salt, user_id) always lands in the same bucket, so raising percentage
    strictly adds users to the canary and never removes existing canary users.
    """

    def in_canary(self, user_id: str, salt: str, percentage: float) -> bool:
        if percentage <= 0.0:
            return False
        if percentage >= 100.0:
            return True
        digest = hashlib.sha256(f"{salt}:{user_id}".encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:8], "big") % 10_000
        return bucket < int(round(percentage * 100))


class GuardrailPolicy(Protocol):
    def check_breach(self, telemetry: CanaryTelemetry) -> Optional[str]:
        """Return a breach reason string if the canary must roll back, else None."""
        ...


class ThresholdGuardrail:
    """Rolls back once minimum traffic is observed and error rate or latency breaches limits."""

    def __init__(
        self,
        max_error_rate: float = 0.05,
        max_avg_latency_ms: float = 250.0,
        min_requests: int = 20,
    ) -> None:
        self._max_error_rate = max_error_rate
        self._max_avg_latency_ms = max_avg_latency_ms
        self._min_requests = min_requests

    def check_breach(self, telemetry: CanaryTelemetry) -> Optional[str]:
        if telemetry.requests < self._min_requests:
            return None
        if telemetry.error_rate > self._max_error_rate:
            return f"error_rate {telemetry.error_rate:.3f} > {self._max_error_rate:.3f}"
        if telemetry.avg_latency_ms > self._max_avg_latency_ms:
            return f"avg_latency_ms {telemetry.avg_latency_ms:.1f} > {self._max_avg_latency_ms:.1f}"
        return None


# --- Internal mutable state per model -----------------------------------------

class _TelemetryAccumulator:
    def __init__(self, model_name: str, version: str) -> None:
        self.model_name = model_name
        self.version = version
        self.requests = 0
        self.errors = 0
        self.max_latency_ms = 0.0
        self.total_latency_ms = 0.0

    def add(self, latency_ms: float, failed: bool) -> CanaryTelemetry:
        self.requests += 1
        if failed:
            self.errors += 1
        self.total_latency_ms += latency_ms
        if latency_ms > self.max_latency_ms:
            self.max_latency_ms = latency_ms
        return self.snapshot()

    def snapshot(self) -> CanaryTelemetry:
        return CanaryTelemetry(
            model_name=self.model_name,
            version=self.version,
            requests=self.requests,
            errors=self.errors,
            max_latency_ms=self.max_latency_ms,
            total_latency_ms=self.total_latency_ms,
        )


class _ModelState:
    def __init__(self) -> None:
        self.versions: Dict[str, ModelVersion] = {}
        self.stages: Dict[str, ModelStage] = {}
        self.production_version: Optional[str] = None
        self.canary_version: Optional[str] = None
        self.canary_percentage: float = 0.0
        self.canary_salt: str = ""
        self.canary_telemetry: Optional[_TelemetryAccumulator] = None


# --- Registry & Canary Router -------------------------------------------------

class ModelRegistry:
    """
    Thread-safe model registry and canary traffic router.
    All stage transitions are atomic under lock; policies and audit listeners
    always run outside the lock.
    """

    def __init__(
        self,
        split_strategy: Optional[TrafficSplitStrategy] = None,
        guardrail: Optional[GuardrailPolicy] = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self._split = split_strategy or HashBucketSplit()
        self._guardrail = guardrail or ThresholdGuardrail()
        self._clock = clock
        self._models: Dict[str, _ModelState] = {}
        self._listeners: List[AuditListener] = []
        self._lock = threading.Lock()

    def add_listener(self, listener: AuditListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def _emit(self, events: Sequence[AuditEvent]) -> None:
        if not events:
            return
        with self._lock:
            listeners = tuple(self._listeners)
        for event in events:
            for listener in listeners:
                try:
                    listener(event)
                except Exception:
                    # The stage change is already committed. Raising here would tell the
                    # caller it failed, and would hide the event from later listeners.
                    logger.exception("audit listener failed for %s", event.action)

    def _get_model_locked(self, model_name: str) -> _ModelState:
        state = self._models.get(model_name)
        if state is None:
            raise VersionNotFoundError(f"unknown model '{model_name}'")
        return state

    def _get_stage_locked(self, state: _ModelState, model_name: str, version: str) -> ModelStage:
        stage = state.stages.get(version)
        if stage is None:
            raise VersionNotFoundError(f"unknown version '{model_name}:{version}'")
        return stage

    @staticmethod
    def _validate_transition(current: ModelStage, target: ModelStage) -> None:
        if target not in ALLOWED_TRANSITIONS[current]:
            raise InvalidStageTransitionError(f"illegal transition {current.value} -> {target.value}")

    @staticmethod
    def _validate_percentage(percentage: float) -> None:
        if not (0.0 <= percentage <= 100.0):
            raise InvalidTrafficSplitError(f"percentage must be in [0, 100], got {percentage}")

    def register(
        self,
        model_name: str,
        version: str,
        artifact_uri: str,
        metrics: Mapping[str, float],
        lineage: Lineage,
    ) -> VersionRecord:
        """Register an immutable model version in STAGING."""
        now = self._clock()
        spec = ModelVersion(
            model_name=model_name,
            version=version,
            artifact_uri=artifact_uri,
            metrics=MappingProxyType(dict(metrics)),
            lineage=lineage,
            created_at=now,
        )
        with self._lock:
            state = self._models.setdefault(model_name, _ModelState())
            if version in state.versions:
                raise DuplicateVersionError(f"version '{model_name}:{version}' already exists")
            state.versions[version] = spec
            state.stages[version] = ModelStage.STAGING
            event = AuditEvent(now, model_name, version, "register", None, ModelStage.STAGING, artifact_uri)
        self._emit((event,))
        return VersionRecord(spec=spec, stage=ModelStage.STAGING)

    def get_version(self, model_name: str, version: str) -> VersionRecord:
        with self._lock:
            state = self._get_model_locked(model_name)
            stage = self._get_stage_locked(state, model_name, version)
            return VersionRecord(spec=state.versions[version], stage=stage)

    def list_by_stage(self, model_name: str, stage: ModelStage) -> Tuple[VersionRecord, ...]:
        with self._lock:
            state = self._get_model_locked(model_name)
            return tuple(
                VersionRecord(spec=state.versions[v], stage=s)
                for v, s in state.stages.items()
                if s is stage
            )

    def start_canary(
        self,
        model_name: str,
        version: str,
        percentage: float,
        salt: Optional[str] = None,
    ) -> VersionRecord:
        """Move a STAGING version to CANARY and route `percentage` of users to it."""
        self._validate_percentage(percentage)
        now = self._clock()
        with self._lock:
            state = self._get_model_locked(model_name)
            current = self._get_stage_locked(state, model_name, version)
            self._validate_transition(current, ModelStage.CANARY)
            if state.canary_version is not None:
                raise CanaryConflictError(
                    f"model '{model_name}' already has active canary '{state.canary_version}'"
                )
            state.stages[version] = ModelStage.CANARY
            state.canary_version = version
            state.canary_percentage = float(percentage)
            state.canary_salt = salt or f"{model_name}:{version}"
            state.canary_telemetry = _TelemetryAccumulator(model_name, version)
            record = VersionRecord(spec=state.versions[version], stage=ModelStage.CANARY)
            event = AuditEvent(
                now,
                model_name,
                version,
                "start_canary",
                current,
                ModelStage.CANARY,
                f"percentage={percentage:.2f}%",
            )
        self._emit((event,))
        return record

    def set_canary_percentage(self, model_name: str, percentage: float) -> float:
        """Adjust traffic split for the active canary without changing its salt."""
        self._validate_percentage(percentage)
        now = self._clock()
        with self._lock:
            state = self._get_model_locked(model_name)
            if state.canary_version is None:
                raise CanaryConflictError(f"model '{model_name}' has no active canary")
            old = state.canary_percentage
            state.canary_percentage = float(percentage)
            version = state.canary_version
            event = AuditEvent(
                now,
                model_name,
                version,
                "update_canary_split",
                ModelStage.CANARY,
                ModelStage.CANARY,
                f"{old:.2f}% -> {percentage:.2f}%",
            )
        self._emit((event,))
        return float(percentage)

    def promote_canary(self, model_name: str, expected_version: Optional[str] = None) -> VersionRecord:
        """
        Atomically promote the active CANARY to PRODUCTION and archive any prior PRODUCTION.
        Guarantees there is never zero or two production versions once production exists.
        """
        now = self._clock()
        events: List[AuditEvent] = []
        with self._lock:
            state = self._get_model_locked(model_name)
            canary = state.canary_version
            if canary is None:
                if expected_version is not None:
                    current = self._get_stage_locked(state, model_name, expected_version)
                    self._validate_transition(current, ModelStage.PRODUCTION)
                raise CanaryConflictError(f"model '{model_name}' has no active canary to promote")
            if expected_version is not None and canary != expected_version:
                current = self._get_stage_locked(state, model_name, expected_version)
                self._validate_transition(current, ModelStage.PRODUCTION)
                raise CanaryConflictError(
                    f"expected canary '{expected_version}', but active canary is '{canary}'"
                )

            self._validate_transition(state.stages[canary], ModelStage.PRODUCTION)
            prior_prod = state.production_version
            if prior_prod is not None:
                self._validate_transition(state.stages[prior_prod], ModelStage.ARCHIVED)
                state.stages[prior_prod] = ModelStage.ARCHIVED
                events.append(
                    AuditEvent(
                        now,
                        model_name,
                        prior_prod,
                        "archive_replaced_production",
                        ModelStage.PRODUCTION,
                        ModelStage.ARCHIVED,
                        f"replaced by {canary}",
                    )
                )

            state.stages[canary] = ModelStage.PRODUCTION
            state.production_version = canary
            state.canary_version = None
            state.canary_percentage = 0.0
            state.canary_salt = ""
            state.canary_telemetry = None
            record = VersionRecord(spec=state.versions[canary], stage=ModelStage.PRODUCTION)
            events.append(
                AuditEvent(
                    now,
                    model_name,
                    canary,
                    "promote_canary",
                    ModelStage.CANARY,
                    ModelStage.PRODUCTION,
                    f"previous_production={prior_prod}",
                )
            )
        self._emit(events)
        return record

    def rollback_canary(
        self,
        model_name: str,
        reason: str = "manual rollback",
        expected_version: Optional[str] = None,
    ) -> VersionRecord:
        """Atomically abort the active canary (CANARY -> ARCHIVED); production stays intact."""
        now = self._clock()
        with self._lock:
            state = self._get_model_locked(model_name)
            canary = state.canary_version
            if canary is None:
                raise CanaryConflictError(f"model '{model_name}' has no active canary to roll back")
            if expected_version is not None and canary != expected_version:
                raise CanaryConflictError(
                    f"expected canary '{expected_version}', but active canary is '{canary}'"
                )
            self._validate_transition(state.stages[canary], ModelStage.ARCHIVED)
            state.stages[canary] = ModelStage.ARCHIVED
            state.canary_version = None
            state.canary_percentage = 0.0
            state.canary_salt = ""
            state.canary_telemetry = None
            record = VersionRecord(spec=state.versions[canary], stage=ModelStage.ARCHIVED)
            event = AuditEvent(
                now, model_name, canary, "rollback_canary", ModelStage.CANARY, ModelStage.ARCHIVED, reason
            )
        self._emit((event,))
        return record

    def archive_staging(self, model_name: str, version: str, reason: str = "abandoned") -> VersionRecord:
        """Explicitly transition a STAGING version to ARCHIVED. Rejects direct archiving of PRODUCTION."""
        now = self._clock()
        with self._lock:
            state = self._get_model_locked(model_name)
            current = self._get_stage_locked(state, model_name, version)
            if current is ModelStage.PRODUCTION:
                raise InvalidStageTransitionError(
                    f"cannot archive active production '{model_name}:{version}' without promoting a replacement"
                )
            if current is ModelStage.CANARY:
                raise InvalidStageTransitionError(
                    f"use rollback_canary to abort active canary '{model_name}:{version}'"
                )
            self._validate_transition(current, ModelStage.ARCHIVED)
            state.stages[version] = ModelStage.ARCHIVED
            record = VersionRecord(spec=state.versions[version], stage=ModelStage.ARCHIVED)
            event = AuditEvent(
                now, model_name, version, "archive_staging", current, ModelStage.ARCHIVED, reason
            )
        self._emit((event,))
        return record

    def route(self, model_name: str, user_id: str) -> RouteDecision:
        """Select PRODUCTION or CANARY for a user using a lock-free strategy evaluation."""
        with self._lock:
            state = self._get_model_locked(model_name)
            prod = state.production_version
            canary = state.canary_version
            pct = state.canary_percentage
            salt = state.canary_salt
        if prod is None:
            raise NoProductionVersionError(f"model '{model_name}' has no production version")
        if canary is not None and self._split.in_canary(user_id, salt, pct):
            return RouteDecision(model_name, canary, ModelStage.CANARY, is_canary=True)
        return RouteDecision(model_name, prod, ModelStage.PRODUCTION, is_canary=False)

    def record_canary_outcome(
        self,
        model_name: str,
        version: str,
        latency_ms: float,
        failed: bool = False,
    ) -> Optional[str]:
        """
        Record one canary prediction outcome and trigger automatic rollback if the
        guardrail policy is breached. Returns the breach reason if rolled back, else None.
        """
        snapshot: Optional[CanaryTelemetry] = None
        with self._lock:
            state = self._get_model_locked(model_name)
            if state.canary_version != version or state.canary_telemetry is None:
                return None  # stale telemetry for an already-promoted/rolled-back canary
            snapshot = state.canary_telemetry.add(latency_ms, failed)

        # Evaluate guardrail policy completely outside the lock.
        breach = self._guardrail.check_breach(snapshot)
        if breach is None:
            return None

        try:
            self.rollback_canary(model_name, reason=f"guardrail breach: {breach}", expected_version=version)
            return breach
        except CanaryConflictError:
            return None  # another thread already rolled back or promoted this canary


# --- Self-check ---------------------------------------------------------------

if __name__ == "__main__":
    audit_log: List[AuditEvent] = []
    registry = ModelRegistry(
        guardrail=ThresholdGuardrail(max_error_rate=0.05, max_avg_latency_ms=200.0, min_requests=20)
    )
    registry.add_listener(audit_log.append)

    print("=== 1. Register immutable versions and enforce legal lifecycle moves ===")
    v1 = registry.register(
        "fraud_scorer",
        "v1",
        "s3://models/fraud/v1.bin",
        metrics={"auc": 0.91},
        lineage=Lineage(dataset_uri="s3://data/2026-01", code_commit="aaa111"),
    )
    assert v1.stage is ModelStage.STAGING
    try:
        v1.spec.metrics["auc"] = 0.0  # type: ignore[index]
        raise AssertionError("metrics must be immutable")
    except TypeError:
        pass

    # Illegal: STAGING -> PRODUCTION directly (must go through CANARY).
    try:
        registry.promote_canary("fraud_scorer", expected_version="v1")
        raise AssertionError("STAGING -> PRODUCTION must fail")
    except InvalidStageTransitionError:
        pass

    registry.start_canary("fraud_scorer", "v1", percentage=100.0)
    prod_v1 = registry.promote_canary("fraud_scorer", expected_version="v1")
    assert prod_v1.stage is ModelStage.PRODUCTION

    # Illegal: archiving sole production version directly (would leave zero production versions).
    try:
        registry.archive_staging("fraud_scorer", "v1")
        raise AssertionError("archiving sole production must fail")
    except InvalidStageTransitionError:
        pass

    print("=== 2. Stable, monotonic canary assignment close to target over 10,000 users ===")
    registry.register(
        "fraud_scorer",
        "v2",
        "s3://models/fraud/v2.bin",
        metrics={"auc": 0.94},
        lineage=Lineage(dataset_uri="s3://data/2026-02", code_commit="bbb222", parent_version="v1"),
    )
    registry.start_canary("fraud_scorer", "v2", percentage=20.0)

    users = [f"user-{i}" for i in range(10_000)]
    first_pass = {u: registry.route("fraud_scorer", u).version for u in users}
    second_pass = {u: registry.route("fraud_scorer", u).version for u in users}
    assert first_pass == second_pass  # deterministic stability

    canary_at_20 = {u for u, v in first_pass.items() if v == "v2"}
    assert 1850 <= len(canary_at_20) <= 2150, f"unexpected split: {len(canary_at_20)}"

    # Raising canary percentage from 20% -> 35% must ONLY add users, never remove existing ones.
    registry.set_canary_percentage("fraud_scorer", 35.0)
    canary_at_35 = {u for u in users if registry.route("fraud_scorer", u).version == "v2"}
    assert canary_at_20.issubset(canary_at_35)
    assert 3300 <= len(canary_at_35) <= 3700, f"unexpected split: {len(canary_at_35)}"

    print("=== 3. Guardrail breach automatically rolls back canary ===")
    breach_reason: Optional[str] = None
    for i in range(25):
        # 20% error rate breaches the 5% threshold once min_requests=20 is reached.
        res = registry.record_canary_outcome("fraud_scorer", "v2", latency_ms=40.0, failed=(i % 5 == 0))
        if res is not None:
            breach_reason = res
            break
    assert breach_reason is not None and "error_rate" in breach_reason
    assert registry.get_version("fraud_scorer", "v2").stage is ModelStage.ARCHIVED
    assert registry.get_version("fraud_scorer", "v1").stage is ModelStage.PRODUCTION
    assert all(registry.route("fraud_scorer", u).version == "v1" for u in users[:100])

    # Illegal: ARCHIVED -> CANARY must fail.
    try:
        registry.start_canary("fraud_scorer", "v2", percentage=10.0)
        raise AssertionError("ARCHIVED -> CANARY must fail")
    except InvalidStageTransitionError:
        pass

    print("=== 4. Concurrent promotions always leave exactly one production version ===")
    for i in range(3, 23):
        registry.register(
            "fraud_scorer",
            f"v{i}",
            f"s3://models/fraud/v{i}.bin",
            metrics={"auc": 0.95},
            lineage=Lineage(dataset_uri=f"s3://data/2026-0{i}", code_commit=f"c{i}"),
        )

    invariant_violations: List[int] = []
    stop_checking = threading.Event()

    def check_prod_invariant() -> None:
        while not stop_checking.is_set():
            prod_count = len(registry.list_by_stage("fraud_scorer", ModelStage.PRODUCTION))
            if prod_count != 1:
                invariant_violations.append(prod_count)

    checker = threading.Thread(target=check_prod_invariant)
    checker.start()

    promoted_versions: List[str] = []
    promoted_lock = threading.Lock()

    def race_rollout(ver: str) -> None:
        for _ in range(5):
            try:
                registry.start_canary("fraud_scorer", ver, percentage=50.0)
                registry.promote_canary("fraud_scorer", expected_version=ver)
                with promoted_lock:
                    promoted_versions.append(ver)
                return
            except CanaryConflictError:
                time.sleep(0.001)

    workers = [threading.Thread(target=race_rollout, args=(f"v{i}",)) for i in range(3, 23)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    stop_checking.set()
    checker.join()

    assert not invariant_violations, f"production count violated: {invariant_violations}"
    assert len(registry.list_by_stage("fraud_scorer", ModelStage.PRODUCTION)) == 1
    assert len(promoted_versions) >= 1
    assert any(e.action == "rollback_canary" for e in audit_log)
    assert any(e.action == "promote_canary" for e in audit_log)

    print("=== 5. A broken audit listener cannot make a committed change look failed ===")
    logger.disabled = True  # keep the expected error out of the demo output
    isolated = ModelRegistry()
    received: List[AuditEvent] = []

    def broken_listener(_event: AuditEvent) -> None:
        raise RuntimeError("audit sink is down")

    isolated.add_listener(broken_listener)
    isolated.add_listener(received.append)
    isolated.register("m", "v1", "uri", {}, Lineage("data", "commit"))
    assert isolated.start_canary("m", "v1", 10.0).stage is ModelStage.CANARY
    assert [e.action for e in received] == ["register", "start_canary"]

    print("Model registry & canary router verified!")
