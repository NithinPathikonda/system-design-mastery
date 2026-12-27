"""
Deterministic Experiment Assignment Engine (Overlapping Layers & Exposure Reconciliation)
SDE-III AI/ML Machine Coding Solution

Highlights:
- Deterministic SHA-256 bucketing across 10,000 basis-point slots with independent
  layer_salt (mutual exclusion & traffic allocation) and exp_salt (variant selection).
- Monotonic traffic ramp-up (e.g. 10% -> 50% -> 100%) preserves 100% of existing users' variants.
- Targeting predicates and external ExposureLogger execute strictly outside all locks.
- Full external ExposureLogger resilience: timeout -> UNKNOWN -> reconcile_exposure(),
  decline, idempotent retry (zero SRM double-logging), and concurrent duplicate rejection.
"""

from __future__ import annotations

import hashlib
import itertools
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class ExperimentError(Exception):
    """Base error for experiment assignment engine."""


class InvalidConfigError(ExperimentError):
    """Raised on invalid bucket ranges, duplicate IDs, or malformed variant weights."""


class LayerNotFoundError(ExperimentError):
    """Raised when referencing an unregistered layer."""


class ExperimentNotFoundError(ExperimentError):
    """Raised when referencing an unregistered experiment."""


class BucketOverlapError(ExperimentError):
    """Raised when an experiment's traffic slice overlaps another active experiment in the same layer."""


class ExposureDeclinedError(ExperimentError):
    """Raised when the external ExposureLogger definitively declines an exposure event."""


class ExposureOutcomeUnknownError(ExperimentError):
    """Raised when ExposureLogger timed out; resolve via reconcile_exposure()."""


class ExposureInProgressError(ExperimentError):
    """Raised when a duplicate exposure idempotency_key is already in flight."""


class IdempotencyConflictError(ExperimentError):
    """Raised when an exposure idempotency_key is reused with a different assignment."""


class InvalidStateError(ExperimentError):
    """Raised when reconciling an exposure_id not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Public Models & Protocols
# ---------------------------------------------------------------------------


TOTAL_BUCKETS = 10_000  # 0.01% basis-point granularity


class ExperimentState(Enum):
    RUNNING = auto()
    PAUSED = auto()
    CONCLUDED = auto()


@dataclass(frozen=True)
class BucketRange:
    start: int  # inclusive, 0..9999
    end: int    # exclusive, 1..10000

    def __post_init__(self) -> None:
        if (
            isinstance(self.start, bool)
            or isinstance(self.end, bool)
            or not (0 <= self.start < self.end <= TOTAL_BUCKETS)
        ):
            raise InvalidConfigError(f"invalid BucketRange [{self.start}, {self.end})")

    def contains(self, bucket: int) -> bool:
        return self.start <= bucket < self.end

    def overlaps(self, other: BucketRange) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True)
class VariantSpec:
    name: str
    weight_bps: int  # basis points out of TOTAL_BUCKETS (sum across variants must equal 10,000)

    def __post_init__(self) -> None:
        if not self.name or isinstance(self.weight_bps, bool) or self.weight_bps <= 0:
            raise InvalidConfigError("variant name must be non-empty and weight_bps > 0")


@dataclass(frozen=True)
class UserContext:
    unit_id: str
    attributes: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.unit_id:
            raise InvalidConfigError("unit_id must be non-empty")


TargetingRule = Callable[[UserContext], bool]


@dataclass(frozen=True)
class Assignment:
    experiment_id: str
    layer_id: str
    unit_id: str
    variant: str
    reason: str  # "bucketed" | "override" | "concluded"


@dataclass(frozen=True)
class ExposureResponse:
    ok: bool
    event_ack_id: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class ExposureReceipt:
    exposure_id: str
    assignment: Assignment
    event_ack_id: str


class ExposureLogger(Protocol):
    def record(self, exposure_id: str, assignment: Assignment) -> ExposureResponse: ...


def _hash_bucket(salt: str, unit_id: str) -> int:
    digest = hashlib.sha256(f"{salt}:{unit_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % TOTAL_BUCKETS


# ---------------------------------------------------------------------------
# Internal Mutable Definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ExperimentConfig:
    experiment_id: str
    layer_id: str
    exp_salt: str
    layer_range: BucketRange
    variants: tuple[VariantSpec, ...]
    state: ExperimentState
    winner_variant: str | None
    targeting: TargetingRule | None


@dataclass
class _LayerState:
    layer_id: str
    layer_salt: str
    experiments: dict[str, _ExperimentConfig] = field(default_factory=dict)


@dataclass
class _ExposureIdem:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    exposure_id: str
    receipt: ExposureReceipt | None = None


@dataclass(frozen=True)
class _UnknownExposure:
    exposure_id: str
    assignment: Assignment
    idempotency_key: str | None


# ---------------------------------------------------------------------------
# Experiment Assignment Engine
# ---------------------------------------------------------------------------


class ExperimentEngine:
    def __init__(self, exposure_logger: ExposureLogger | None = None) -> None:
        self._exposure_logger = exposure_logger
        self._layers: dict[str, _LayerState] = {}
        self._exp_to_layer: dict[str, str] = {}
        self._overrides: dict[tuple[str, str], str] = {}  # (experiment_id, unit_id) -> variant
        self._exp_idem: dict[str, _ExposureIdem] = {}
        self._unknown_exposures: dict[str, _UnknownExposure] = {}
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def create_layer(self, layer_id: str, salt: str | None = None) -> None:
        if not layer_id:
            raise InvalidConfigError("layer_id must be non-empty")
        actual_salt = salt if salt is not None else f"layer:{layer_id}"
        with self._lock:
            if layer_id in self._layers:
                raise InvalidConfigError(f"layer '{layer_id}' already exists")
            self._layers[layer_id] = _LayerState(layer_id, actual_salt)

    def create_experiment(
        self,
        experiment_id: str,
        layer_id: str,
        layer_range: BucketRange,
        variants: Sequence[VariantSpec],
        salt: str | None = None,
        targeting: TargetingRule | None = None,
    ) -> None:
        if not experiment_id or not variants:
            raise InvalidConfigError("experiment_id and variants are required")
        names = [v.name for v in variants]
        if len(set(names)) != len(names):
            raise InvalidConfigError("variant names must be unique")
        if sum(v.weight_bps for v in variants) != TOTAL_BUCKETS:
            raise InvalidConfigError(f"variant weights must sum to {TOTAL_BUCKETS} bps")

        actual_salt = salt if salt is not None else f"exp:{experiment_id}"
        cfg = _ExperimentConfig(
            experiment_id=experiment_id,
            layer_id=layer_id,
            exp_salt=actual_salt,
            layer_range=layer_range,
            variants=tuple(variants),
            state=ExperimentState.RUNNING,
            winner_variant=None,
            targeting=targeting,
        )
        with self._lock:
            if experiment_id in self._exp_to_layer:
                raise InvalidConfigError(f"experiment '{experiment_id}' already exists")
            layer = self._layers.get(layer_id)
            if layer is None:
                raise LayerNotFoundError(f"layer '{layer_id}' not found")
            for other in layer.experiments.values():
                if other.state is ExperimentState.RUNNING and other.layer_range.overlaps(layer_range):
                    raise BucketOverlapError(
                        f"range {layer_range} overlaps active experiment '{other.experiment_id}'"
                    )
            layer.experiments[experiment_id] = cfg
            self._exp_to_layer[experiment_id] = layer_id

    def update_traffic_range(self, experiment_id: str, new_range: BucketRange) -> None:
        """Ramp traffic (e.g., [0, 1000) -> [0, 5000)) without changing variant salt."""
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            layer = self._layers[layer_id]
            cfg = layer.experiments[experiment_id]
            if cfg.state is ExperimentState.CONCLUDED:
                raise InvalidStateError(f"experiment '{experiment_id}' is concluded")
            for oid, other in layer.experiments.items():
                if oid != experiment_id and other.state is ExperimentState.RUNNING and other.layer_range.overlaps(new_range):
                    raise BucketOverlapError(
                        f"new range {new_range} overlaps active experiment '{oid}'"
                    )
            layer.experiments[experiment_id] = _ExperimentConfig(
                cfg.experiment_id, cfg.layer_id, cfg.exp_salt, new_range,
                cfg.variants, cfg.state, cfg.winner_variant, cfg.targeting,
            )

    def pause_experiment(self, experiment_id: str) -> None:
        self._set_state(experiment_id, ExperimentState.PAUSED, None)

    def resume_experiment(self, experiment_id: str) -> None:
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            layer = self._layers[layer_id]
            cfg = layer.experiments[experiment_id]
            if cfg.state is ExperimentState.CONCLUDED:
                raise InvalidStateError(f"experiment '{experiment_id}' is concluded")
            for oid, other in layer.experiments.items():
                if oid != experiment_id and other.state is ExperimentState.RUNNING and other.layer_range.overlaps(cfg.layer_range):
                    raise BucketOverlapError(f"cannot resume: overlaps active experiment '{oid}'")
            layer.experiments[experiment_id] = _ExperimentConfig(
                cfg.experiment_id, cfg.layer_id, cfg.exp_salt, cfg.layer_range,
                cfg.variants, ExperimentState.RUNNING, None, cfg.targeting,
            )

    def conclude_experiment(self, experiment_id: str, winner_variant: str) -> None:
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            cfg = self._layers[layer_id].experiments[experiment_id]
            if winner_variant not in {v.name for v in cfg.variants}:
                raise InvalidConfigError(f"unknown winner_variant '{winner_variant}'")
        self._set_state(experiment_id, ExperimentState.CONCLUDED, winner_variant)

    def _set_state(
        self,
        experiment_id: str,
        state: ExperimentState,
        winner: str | None,
    ) -> None:
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            layer = self._layers[layer_id]
            cfg = layer.experiments[experiment_id]
            # Checked in the same critical section as the write: concluded is final.
            if cfg.state is ExperimentState.CONCLUDED:
                if state is ExperimentState.CONCLUDED and winner == cfg.winner_variant:
                    return
                raise InvalidStateError(f"experiment '{experiment_id}' is concluded")
            layer.experiments[experiment_id] = _ExperimentConfig(
                cfg.experiment_id, cfg.layer_id, cfg.exp_salt, cfg.layer_range,
                cfg.variants, state, winner, cfg.targeting,
            )

    def set_override(self, experiment_id: str, unit_id: str, variant_name: str) -> None:
        if not unit_id:
            raise InvalidConfigError("unit_id must be non-empty")
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            cfg = self._layers[layer_id].experiments[experiment_id]
            if variant_name not in {v.name for v in cfg.variants}:
                raise InvalidConfigError(f"unknown variant '{variant_name}'")
            self._overrides[(experiment_id, unit_id)] = variant_name

    @staticmethod
    def _pick_variant(cfg: _ExperimentConfig, unit_id: str) -> str:
        b = _hash_bucket(cfg.exp_salt, unit_id)
        acc = 0
        for v in cfg.variants:
            acc += v.weight_bps
            if b < acc:
                return v.name
        return cfg.variants[-1].name  # pragma: no cover

    def assign(self, experiment_id: str, user: UserContext) -> Assignment | None:
        """Snapshot immutable config under lock, run targeting predicate & hashing lock-free."""
        with self._lock:
            layer_id = self._exp_to_layer.get(experiment_id)
            if layer_id is None:
                raise ExperimentNotFoundError(f"experiment '{experiment_id}' not found")
            layer = self._layers[layer_id]
            cfg = layer.experiments[experiment_id]
            layer_salt = layer.layer_salt
            override = self._overrides.get((experiment_id, user.unit_id))

        if cfg.state is ExperimentState.PAUSED:
            return None
        if cfg.state is ExperimentState.CONCLUDED:
            assert cfg.winner_variant is not None
            return Assignment(cfg.experiment_id, cfg.layer_id, user.unit_id, cfg.winner_variant, "concluded")
        if override is not None:
            return Assignment(cfg.experiment_id, cfg.layer_id, user.unit_id, override, "override")

        # User-supplied targeting rule executes strictly outside self._lock
        if cfg.targeting is not None and not cfg.targeting(user):
            return None

        layer_bucket = _hash_bucket(layer_salt, user.unit_id)
        if not cfg.layer_range.contains(layer_bucket):
            return None
        variant = self._pick_variant(cfg, user.unit_id)
        return Assignment(cfg.experiment_id, cfg.layer_id, user.unit_id, variant, "bucketed")

    def assign_layer(self, layer_id: str, user: UserContext) -> Assignment | None:
        """Assign at most one running experiment within a mutual-exclusion layer."""
        with self._lock:
            layer = self._layers.get(layer_id)
            if layer is None:
                raise LayerNotFoundError(f"layer '{layer_id}' not found")
            layer_salt = layer.layer_salt
            configs = tuple(layer.experiments.values())
            overrides = {
                cfg.experiment_id: self._overrides[(cfg.experiment_id, user.unit_id)]
                for cfg in configs
                if (cfg.experiment_id, user.unit_id) in self._overrides
            }

        # Check QA overrides first (deterministic order by experiment_id)
        for cfg in sorted(configs, key=lambda c: c.experiment_id):
            if cfg.state is ExperimentState.RUNNING and cfg.experiment_id in overrides:
                return Assignment(cfg.experiment_id, layer_id, user.unit_id, overrides[cfg.experiment_id], "override")

        layer_bucket = _hash_bucket(layer_salt, user.unit_id)
        for cfg in configs:
            if cfg.state is not ExperimentState.RUNNING:
                continue
            if not cfg.layer_range.contains(layer_bucket):
                continue
            if cfg.targeting is not None and not cfg.targeting(user):
                return None
            return Assignment(cfg.experiment_id, layer_id, user.unit_id, self._pick_variant(cfg, user.unit_id), "bucketed")
        return None

    def unknown_exposures(self) -> list[str]:
        with self._lock:
            return list(self._unknown_exposures.keys())

    def log_exposure(
        self,
        assignment: Assignment,
        idempotency_key: str | None = None,
    ) -> ExposureReceipt:
        """Send exposure event strictly outside lock with dedup, decline, & UNKNOWN reconciliation."""
        if self._exposure_logger is None:
            raise InvalidStateError("no ExposureLogger configured")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidConfigError("idempotency_key must be non-empty when provided")

        fp: tuple[object, ...] = (assignment.experiment_id, assignment.unit_id, assignment.variant)
        with self._lock:
            if idempotency_key is not None:
                seen = self._exp_idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused for a different exposure"
                        )
                    if seen.status == "COMPLETED" and seen.receipt is not None:
                        return seen.receipt
                    if seen.status == "UNKNOWN":
                        raise ExposureOutcomeUnknownError(
                            f"exposure '{seen.exposure_id}' is UNKNOWN; call reconcile_exposure()"
                        )
                    raise ExposureInProgressError(
                        f"exposure '{seen.exposure_id}' is already in flight"
                    )
            exp_id = f"exp-log-{next(self._seq)}"
            if idempotency_key is not None:
                self._exp_idem[idempotency_key] = _ExposureIdem(fp, "IN_PROGRESS", exp_id)

        try:
            resp = self._exposure_logger.record(exp_id, assignment)
        except Exception as exc:
            with self._lock:
                self._unknown_exposures[exp_id] = _UnknownExposure(exp_id, assignment, idempotency_key)
                if idempotency_key is not None and idempotency_key in self._exp_idem:
                    self._exp_idem[idempotency_key].status = "UNKNOWN"
            raise ExposureOutcomeUnknownError(
                f"exposure '{exp_id}' delivery outcome unknown; call reconcile_exposure()"
            ) from exc

        if not resp.ok:
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._exp_idem:
                    if self._exp_idem[idempotency_key].exposure_id == exp_id:
                        del self._exp_idem[idempotency_key]
            raise ExposureDeclinedError(resp.reason or "ExposureLogger declined event")

        if not resp.event_ack_id:
            with self._lock:
                self._unknown_exposures[exp_id] = _UnknownExposure(exp_id, assignment, idempotency_key)
                if idempotency_key is not None and idempotency_key in self._exp_idem:
                    self._exp_idem[idempotency_key].status = "UNKNOWN"
            raise ExposureOutcomeUnknownError(f"malformed ExposureLogger response for '{exp_id}'")

        receipt = ExposureReceipt(exp_id, assignment, resp.event_ack_id)
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._exp_idem:
                self._exp_idem[idempotency_key].status = "COMPLETED"
                self._exp_idem[idempotency_key].receipt = receipt
        return receipt

    def reconcile_exposure(
        self,
        exposure_id: str,
        event_ack_id: str | None,
    ) -> ExposureReceipt | None:
        """Resolve an UNKNOWN timed-out exposure (pass ack_id if recorded, or None to allow retry)."""
        with self._lock:
            pending = self._unknown_exposures.pop(exposure_id, None)
            if pending is None:
                raise InvalidStateError(f"exposure '{exposure_id}' is not pending reconciliation")
            if event_ack_id is None:
                if pending.idempotency_key is not None:
                    rec = self._exp_idem.get(pending.idempotency_key)
                    if rec is not None and rec.exposure_id == exposure_id:
                        del self._exp_idem[pending.idempotency_key]
                return None
            receipt = ExposureReceipt(exposure_id, pending.assignment, event_ack_id)
            if pending.idempotency_key is not None and pending.idempotency_key in self._exp_idem:
                self._exp_idem[pending.idempotency_key].status = "COMPLETED"
                self._exp_idem[pending.idempotency_key].receipt = receipt
            return receipt


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    engine = ExperimentEngine()
    engine.create_layer("l")
    engine.create_experiment("e", "l", BucketRange(0, 10_000), [VariantSpec("a", 10_000)])
    engine.conclude_experiment("e", "a")
    for action in (engine.pause_experiment, engine.resume_experiment):
        try:
            action("e")
            raise AssertionError("a concluded experiment must stay concluded")
        except InvalidStateError:
            pass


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

    class FakeExposureLogger:
        def __init__(self, eng_ref: list[ExperimentEngine]) -> None:
            self.mode = "ok"  # "ok" | "decline" | "timeout" | "slow"
            self.logged: list[str] = []
            self.started = threading.Event()
            self.release = threading.Event()
            self._eng_ref = eng_ref

        def record(self, exposure_id: str, assignment: Assignment) -> ExposureResponse:
            del assignment
            if self._eng_ref:
                assert not _is_held_here(self._eng_ref[0]._lock), "ExposureLogger must run outside lock"
            if self.mode == "slow":
                self.started.set()
                self.release.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("telemetry sink timed out")
            if self.mode == "decline":
                return ExposureResponse(ok=False, reason="schema rejected")
            self.logged.append(exposure_id)
            return ExposureResponse(ok=True, event_ack_id=f"ack-{len(self.logged)}")

    eng_ref: list[ExperimentEngine] = []
    logger = FakeExposureLogger(eng_ref)
    eng = ExperimentEngine(exposure_logger=logger)
    eng_ref.append(eng)

    print("=== 1. Mutual-exclusion layers, overlap rejection, and uniform 50/50 split ===")
    eng.create_layer("checkout_ui")
    eng.create_layer("ranking_model")
    variants = (VariantSpec("control", 5000), VariantSpec("treatment", 5000))
    eng.create_experiment("exp_btn", "checkout_ui", BucketRange(0, 1000), variants)       # 10%
    eng.create_experiment("exp_copy", "checkout_ui", BucketRange(5000, 10000), variants)  # 50% disjoint
    rejects(BucketOverlapError, lambda: eng.create_experiment("exp_bad", "checkout_ui", BucketRange(500, 1500), variants))
    eng.create_experiment("exp_rank", "ranking_model", BucketRange(0, 10000), variants)   # orthogonal 100%

    initial_10pct: dict[str, str] = {}
    rank_counts = {"control": 0, "treatment": 0}
    for i in range(5000):
        u = UserContext(f"user-{i}")
        a_btn = eng.assign("exp_btn", u)
        a_copy = eng.assign("exp_copy", u)
        # Mutual exclusion: NEVER assigned to both exp_btn and exp_copy in checkout_ui!
        assert not (a_btn is not None and a_copy is not None)
        if a_btn is not None:
            initial_10pct[u.unit_id] = a_btn.variant
        a_rank = eng.assign("exp_rank", u)
        assert a_rank is not None
        rank_counts[a_rank.variant] += 1

    # 50/50 balance check on 5,000 users (expected 2500 +/- 200)
    assert 2300 <= rank_counts["control"] <= 2700 and 2300 <= rank_counts["treatment"] <= 2700

    print("=== 2. Monotonic ramp-up (10% -> 50%) preserves 100% of existing users' variants ===")
    eng.update_traffic_range("exp_btn", BucketRange(0, 5000))
    for uid, old_variant in initial_10pct.items():
        after = eng.assign("exp_btn", UserContext(uid))
        assert after is not None and after.variant == old_variant

    print("=== 3. Lock-free targeting rule, QA override, pause, and winner rollout ===")
    def india_only(u: UserContext) -> bool:
        assert not _is_held_here(eng._lock), "targeting predicate must run outside lock"
        return u.attributes.get("country") == "IN"

    eng.create_layer("pricing")
    eng.create_experiment("exp_in", "pricing", BucketRange(0, 10000), variants, targeting=india_only)
    assert eng.assign("exp_in", UserContext("u1", {"country": "US"})) is None
    assert eng.assign("exp_in", UserContext("u1", {"country": "IN"})) is not None
    eng.set_override("exp_in", "qa-1", "treatment")
    assert eng.assign("exp_in", UserContext("qa-1", {"country": "US"})).variant == "treatment"  # type: ignore[union-attr]
    eng.pause_experiment("exp_in")
    assert eng.assign("exp_in", UserContext("u1", {"country": "IN"})) is None
    eng.conclude_experiment("exp_in", "treatment")
    concluded = eng.assign("exp_in", UserContext("u999"))
    assert concluded is not None and concluded.variant == "treatment" and concluded.reason == "concluded"
    rejects(InvalidStateError, lambda: eng.update_traffic_range("exp_in", BucketRange(0, 1000)))

    print("=== 4. External ExposureLogger: decline, timeout -> UNKNOWN -> reconcile, retry, & 2 at once ===")
    sample = eng.assign("exp_rank", UserContext("u42"))
    assert sample is not None
    rec1 = eng.log_exposure(sample, idempotency_key="ex-1")
    assert eng.log_exposure(sample, idempotency_key="ex-1") == rec1 and len(logger.logged) == 1
    other_sample = eng.assign("exp_rank", UserContext("u99"))
    assert other_sample is not None
    rejects(IdempotencyConflictError, lambda: eng.log_exposure(other_sample, idempotency_key="ex-1"))

    logger.mode = "decline"
    rejects(ExposureDeclinedError, lambda: eng.log_exposure(other_sample, idempotency_key="ex-dec"))
    logger.mode = "ok"
    assert eng.log_exposure(other_sample, idempotency_key="ex-dec").assignment == other_sample

    logger.mode = "timeout"
    rejects(ExposureOutcomeUnknownError, lambda: eng.log_exposure(sample, idempotency_key="ex-to"))
    (unk_id,) = eng.unknown_exposures()
    rejects(ExposureOutcomeUnknownError, lambda: eng.log_exposure(sample, idempotency_key="ex-to"))
    resolved = eng.reconcile_exposure(unk_id, event_ack_id="ack-recovered")
    assert resolved is not None and not eng.unknown_exposures()
    before_logs = len(logger.logged)
    assert eng.log_exposure(sample, idempotency_key="ex-to") == resolved and len(logger.logged) == before_logs

    # Two concurrent log_exposure calls with same key at once -> only 1 hits logger
    logger.mode = "slow"
    logger.started.clear()
    logger.release.clear()
    out: list[ExposureReceipt] = []
    th = threading.Thread(target=lambda: out.append(eng.log_exposure(sample, idempotency_key="ex-race")))
    th.start()
    assert logger.started.wait(timeout=1.0)
    rejects(ExposureInProgressError, lambda: eng.log_exposure(sample, idempotency_key="ex-race"))
    logger.release.set()
    th.join()
    assert len(out) == 1

    print("Experiment Assignment Engine verified!")
    _check_review_fixes()
