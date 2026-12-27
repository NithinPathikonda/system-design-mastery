"""
ML Data & Prediction Drift Detector (PSI, Two-Sample KS, Missing/OOV Tracking)
SDE-III AI/ML Machine Coding Solution

Highlights:
- Exact Population Stability Index (PSI) with reference quantile bins (numeric) and
  unseen-category bucket (categorical), epsilon-floored against zero-division.
- Exact two-sample Kolmogorov-Smirnov (KS) statistic D over sorted empirical CDFs.
- Separate missing-value (None / NaN) and out-of-range tracking; min_samples guard.
- Thread-safe bounded sliding window with event_id deduplication.
- External AlertSink executes strictly outside locks with full timeout -> UNKNOWN ->
  reconcile_alert(), decline, retry, and concurrent duplicate protection.
"""

from __future__ import annotations

import bisect
import itertools
import math
import threading
from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class DriftError(Exception):
    """Base error for drift detector."""


class InvalidInputError(DriftError):
    """Raised on empty baselines, invalid thresholds, or mismatched feature types."""


class FeatureNotFoundError(DriftError):
    """Raised when observing or evaluating an unregistered feature."""


class AlertDeclinedError(DriftError):
    """Raised when the external AlertSink definitively declines delivery."""


class AlertOutcomeUnknownError(DriftError):
    """Raised when AlertSink timed out; resolve via reconcile_alert()."""


class AlertInProgressError(DriftError):
    """Raised when a duplicate alert idempotency_key is already in flight."""


class IdempotencyConflictError(DriftError):
    """Raised when an alert idempotency_key is reused for a different report."""


class InvalidStateError(DriftError):
    """Raised when reconciling an alert_id not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Public Models & Protocols
# ---------------------------------------------------------------------------


class FeatureKind(Enum):
    NUMERIC = auto()
    CATEGORICAL = auto()


class DriftSeverity(Enum):
    INSUFFICIENT_DATA = auto()
    NONE = auto()
    WARNING = auto()
    CRITICAL = auto()


@dataclass(frozen=True)
class DriftThresholds:
    psi_warning: float = 0.10
    psi_critical: float = 0.25
    ks_warning: float = 0.15
    ks_critical: float = 0.30
    missing_rate_delta_critical: float = 0.10
    min_samples: int = 30

    def __post_init__(self) -> None:
        if not (0 < self.psi_warning < self.psi_critical):
            raise InvalidInputError("require 0 < psi_warning < psi_critical")
        if not (0 < self.ks_warning < self.ks_critical <= 1.0):
            raise InvalidInputError("require 0 < ks_warning < ks_critical <= 1.0")
        if isinstance(self.min_samples, bool) or self.min_samples <= 0:
            raise InvalidInputError("min_samples must be > 0")


@dataclass(frozen=True)
class DriftReport:
    feature_name: str
    kind: FeatureKind
    sample_count: int
    psi: float | None
    ks_stat: float | None
    missing_rate: float
    ref_missing_rate: float
    out_of_range_rate: float
    severity: DriftSeverity
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class AlertResponse:
    ok: bool
    provider_alert_id: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class AlertReceipt:
    alert_id: str
    feature_name: str
    severity: DriftSeverity
    provider_alert_id: str


class AlertSink(Protocol):
    def send(self, alert_id: str, report: DriftReport) -> AlertResponse: ...


# ---------------------------------------------------------------------------
# Statistical Helpers (Pure, Lock-Free)
# ---------------------------------------------------------------------------


_EPS = 1e-6


def _is_missing_numeric(val: object) -> bool:
    if val is None:
        return True
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise InvalidInputError(f"expected numeric value or None, got {val!r}")
    return math.isnan(float(val)) or math.isinf(float(val))


def _compute_quantile_edges(sorted_vals: list[float], num_bins: int) -> tuple[float, ...]:
    """Compute strictly increasing interior quantile cut-points from sorted baseline values."""
    n = len(sorted_vals)
    edges: list[float] = []
    for i in range(1, num_bins):
        pos = (n - 1) * i / num_bins
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        val = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)
        if not edges or val > edges[-1]:
            edges.append(val)
    return tuple(edges)


def _bin_proportions(values: Sequence[float], edges: tuple[float, ...]) -> list[float]:
    n = len(values)
    counts = [0] * (len(edges) + 1)
    for v in values:
        idx = bisect.bisect_right(edges, v)
        counts[idx] += 1
    return [c / n for c in counts]


def _psi(expected: Sequence[float], actual: Sequence[float]) -> float:
    total = 0.0
    for e, a in zip(expected, actual):
        e_safe = max(e, _EPS)
        a_safe = max(a, _EPS)
        total += (a_safe - e_safe) * math.log(a_safe / e_safe)
    return total


def _ks_two_sample(sorted_ref: Sequence[float], sorted_cur: Sequence[float]) -> float:
    """Exact two-sample Kolmogorov-Smirnov statistic D = max |F_ref(x) - F_cur(x)|."""
    n1 = len(sorted_ref)
    n2 = len(sorted_cur)
    if n1 == 0 or n2 == 0:
        return 0.0
    i = j = 0
    max_d = 0.0
    while i < n1 and j < n2:
        v = min(sorted_ref[i], sorted_cur[j])
        while i < n1 and sorted_ref[i] <= v:
            i += 1
        while j < n2 and sorted_cur[j] <= v:
            j += 1
        d = abs((i / n1) - (j / n2))
        if d > max_d:
            max_d = d
    return max_d


# ---------------------------------------------------------------------------
# Internal Per-Feature State & Alert Records
# ---------------------------------------------------------------------------


@dataclass
class _FeatureState:
    name: str
    kind: FeatureKind
    window_size: int
    # Numeric baseline fields
    ref_sorted: tuple[float, ...] = ()
    bin_edges: tuple[float, ...] = ()
    ref_bin_props: tuple[float, ...] = ()
    ref_min: float = 0.0
    ref_max: float = 0.0
    # Categorical baseline fields
    ref_cat_props: dict[str, float] = field(default_factory=dict)
    ref_missing_rate: float = 0.0
    # Live sliding window: stores normalized values (float | None for numeric; str | None for cat)
    window: deque[object] = field(default_factory=deque)
    seen_event_ids: deque[str] = field(default_factory=deque)
    seen_event_set: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class _AlertIdem:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    alert_id: str
    receipt: AlertReceipt | None = None


@dataclass(frozen=True)
class _UnknownAlert:
    alert_id: str
    feature_name: str
    severity: DriftSeverity
    idempotency_key: str | None


# ---------------------------------------------------------------------------
# Drift Detector
# ---------------------------------------------------------------------------


class DriftDetector:
    def __init__(
        self,
        thresholds: DriftThresholds | None = None,
        alert_sink: AlertSink | None = None,
        dedup_capacity: int = 10_000,
    ) -> None:
        if isinstance(dedup_capacity, bool) or dedup_capacity <= 0:
            raise InvalidInputError("dedup_capacity must be > 0")
        self._thresholds = thresholds or DriftThresholds()
        self._alert_sink = alert_sink
        self._dedup_capacity = dedup_capacity
        self._features: dict[str, _FeatureState] = {}
        self._alert_idem: dict[str, _AlertIdem] = {}
        self._unknown_alerts: dict[str, _UnknownAlert] = {}
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def register_numeric(
        self,
        name: str,
        reference_values: Sequence[float | int | None],
        num_bins: int = 10,
        window_size: int = 1000,
    ) -> None:
        if not name or isinstance(num_bins, bool) or num_bins < 2 or isinstance(window_size, bool) or window_size <= 0:
            raise InvalidInputError("invalid numeric feature registration arguments")
        if not reference_values:
            raise InvalidInputError("reference_values must be non-empty")

        valid: list[float] = []
        missing = 0
        for v in reference_values:
            if _is_missing_numeric(v):
                missing += 1
            else:
                valid.append(float(v))  # type: ignore[arg-type]
        if len(valid) < 2:
            raise InvalidInputError("reference_values needs at least 2 valid numeric values")

        valid.sort()
        edges = _compute_quantile_edges(valid, num_bins)
        props = tuple(_bin_proportions(valid, edges))
        st = _FeatureState(
            name=name,
            kind=FeatureKind.NUMERIC,
            window_size=window_size,
            ref_sorted=tuple(valid),
            bin_edges=edges,
            ref_bin_props=props,
            ref_min=valid[0],
            ref_max=valid[-1],
            ref_missing_rate=missing / len(reference_values),
            window=deque(maxlen=window_size),
        )
        with self._lock:
            self._features[name] = st

    def register_categorical(
        self,
        name: str,
        reference_values: Sequence[str | None],
        window_size: int = 1000,
    ) -> None:
        if not name or isinstance(window_size, bool) or window_size <= 0 or not reference_values:
            raise InvalidInputError("invalid categorical feature registration arguments")
        counts: Counter[str] = Counter()
        missing = 0
        for v in reference_values:
            if v is None:
                missing += 1
            elif isinstance(v, str):
                counts[v] += 1
            else:
                raise InvalidInputError(f"expected str or None, got {v!r}")
        valid_total = sum(counts.values())
        if valid_total == 0:
            raise InvalidInputError("reference_values needs at least 1 non-missing category")

        props = {cat: cnt / valid_total for cat, cnt in counts.items()}
        st = _FeatureState(
            name=name,
            kind=FeatureKind.CATEGORICAL,
            window_size=window_size,
            ref_cat_props=props,
            ref_missing_rate=missing / len(reference_values),
            window=deque(maxlen=window_size),
        )
        with self._lock:
            self._features[name] = st

    def _get_feature(self, name: str) -> _FeatureState:
        with self._lock:
            st = self._features.get(name)
            if st is None:
                raise FeatureNotFoundError(f"feature '{name}' is not registered")
            return st

    def observe(
        self,
        feature_name: str,
        value: float | int | str | None,
        event_id: str | None = None,
    ) -> bool:
        """Record one live observation into the bounded window. Returns False if duplicate event_id."""
        if event_id is not None and not event_id:
            raise InvalidInputError("event_id must be non-empty when provided")
        st = self._get_feature(feature_name)

        if st.kind is FeatureKind.NUMERIC:
            stored: object = None if _is_missing_numeric(value) else float(value)  # type: ignore[arg-type]
        else:
            if value is not None and not isinstance(value, str):
                raise InvalidInputError(f"categorical feature '{feature_name}' requires str or None")
            stored = value

        with st.lock:
            if event_id is not None:
                if event_id in st.seen_event_set:
                    return False
                if len(st.seen_event_ids) >= self._dedup_capacity:
                    oldest = st.seen_event_ids.popleft()
                    st.seen_event_set.discard(oldest)
                st.seen_event_ids.append(event_id)
                st.seen_event_set.add(event_id)
            st.window.append(stored)
            return True

    def evaluate(self, feature_name: str) -> DriftReport:
        """Snapshot sliding window under lock, then compute PSI / KS / quality metrics lock-free."""
        st = self._get_feature(feature_name)
        with st.lock:
            samples = list(st.window)

        total = len(samples)
        if total < self._thresholds.min_samples:
            return DriftReport(
                feature_name=st.name,
                kind=st.kind,
                sample_count=total,
                psi=None,
                ks_stat=None,
                missing_rate=(sum(1 for x in samples if x is None) / total) if total else 0.0,
                ref_missing_rate=st.ref_missing_rate,
                out_of_range_rate=0.0,
                severity=DriftSeverity.INSUFFICIENT_DATA,
                reasons=("fewer samples than min_samples",),
            )

        missing = sum(1 for x in samples if x is None)
        missing_rate = missing / total
        reasons: list[str] = []
        severity = DriftSeverity.NONE

        def bump(level: DriftSeverity, reason: str) -> None:
            nonlocal severity
            reasons.append(reason)
            if level is DriftSeverity.CRITICAL or severity is DriftSeverity.NONE:
                severity = level

        if missing_rate - st.ref_missing_rate >= self._thresholds.missing_rate_delta_critical:
            bump(
                DriftSeverity.CRITICAL,
                f"missing rate jumped from {st.ref_missing_rate:.2%} to {missing_rate:.2%}",
            )

        if st.kind is FeatureKind.NUMERIC:
            valid = sorted(float(x) for x in samples if x is not None)
            if not valid:
                return DriftReport(
                    st.name, st.kind, total, None, None, missing_rate, st.ref_missing_rate, 0.0,
                    DriftSeverity.CRITICAL, tuple(reasons or ["100% missing values"]),
                )
            oor = sum(1 for v in valid if v < st.ref_min or v > st.ref_max) / len(valid)
            actual_props = _bin_proportions(valid, st.bin_edges)
            psi_val = _psi(st.ref_bin_props, actual_props)
            ks_val = _ks_two_sample(st.ref_sorted, valid)

            if psi_val >= self._thresholds.psi_critical:
                bump(DriftSeverity.CRITICAL, f"PSI={psi_val:.3f} >= {self._thresholds.psi_critical}")
            elif psi_val >= self._thresholds.psi_warning:
                bump(DriftSeverity.WARNING, f"PSI={psi_val:.3f} >= {self._thresholds.psi_warning}")

            if ks_val >= self._thresholds.ks_critical:
                bump(DriftSeverity.CRITICAL, f"KS={ks_val:.3f} >= {self._thresholds.ks_critical}")
            elif ks_val >= self._thresholds.ks_warning:
                bump(DriftSeverity.WARNING, f"KS={ks_val:.3f} >= {self._thresholds.ks_warning}")

            return DriftReport(
                st.name, st.kind, total, psi_val, ks_val, missing_rate, st.ref_missing_rate,
                oor, severity, tuple(reasons),
            )

        # Categorical feature
        valid_cats = [str(x) for x in samples if x is not None]
        if not valid_cats:
            return DriftReport(
                st.name, st.kind, total, None, None, missing_rate, st.ref_missing_rate, 0.0,
                DriftSeverity.CRITICAL, tuple(reasons or ["100% missing values"]),
            )
        cur_counts = Counter(valid_cats)
        known_keys = sorted(st.ref_cat_props.keys())
        unseen_count = sum(cnt for cat, cnt in cur_counts.items() if cat not in st.ref_cat_props)
        unseen_rate = unseen_count / len(valid_cats)

        exp_props = [st.ref_cat_props[k] for k in known_keys]
        act_props = [cur_counts.get(k, 0) / len(valid_cats) for k in known_keys]
        if unseen_count > 0:
            exp_props.append(_EPS)
            act_props.append(unseen_rate)
        psi_val = _psi(exp_props, act_props)

        if psi_val >= self._thresholds.psi_critical:
            bump(DriftSeverity.CRITICAL, f"categorical PSI={psi_val:.3f} >= {self._thresholds.psi_critical}")
        elif psi_val >= self._thresholds.psi_warning:
            bump(DriftSeverity.WARNING, f"categorical PSI={psi_val:.3f} >= {self._thresholds.psi_warning}")

        return DriftReport(
            st.name, st.kind, total, psi_val, None, missing_rate, st.ref_missing_rate,
            unseen_rate, severity, tuple(reasons),
        )

    def unknown_alerts(self) -> list[str]:
        with self._lock:
            return list(self._unknown_alerts.keys())

    def dispatch_alert(
        self,
        report: DriftReport,
        idempotency_key: str | None = None,
    ) -> AlertReceipt:
        """Deliver a drift alert to AlertSink strictly outside locks with idempotency & UNKNOWN handling."""
        if self._alert_sink is None:
            raise InvalidStateError("no AlertSink configured")
        if report.severity not in (DriftSeverity.WARNING, DriftSeverity.CRITICAL):
            raise InvalidInputError(f"cannot alert on severity {report.severity.name}")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fp: tuple[object, ...] = (report.feature_name, report.severity, report.sample_count)
        with self._lock:
            if idempotency_key is not None:
                seen = self._alert_idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused for a different alert"
                        )
                    if seen.status == "COMPLETED" and seen.receipt is not None:
                        return seen.receipt
                    if seen.status == "UNKNOWN":
                        raise AlertOutcomeUnknownError(
                            f"alert '{seen.alert_id}' is UNKNOWN; call reconcile_alert()"
                        )
                    raise AlertInProgressError(f"alert '{seen.alert_id}' is already in flight")
            alert_id = f"alrt-{next(self._seq)}"
            if idempotency_key is not None:
                self._alert_idem[idempotency_key] = _AlertIdem(fp, "IN_PROGRESS", alert_id)

        try:
            resp = self._alert_sink.send(alert_id, report)
        except Exception as exc:
            with self._lock:
                self._unknown_alerts[alert_id] = _UnknownAlert(
                    alert_id, report.feature_name, report.severity, idempotency_key
                )
                if idempotency_key is not None and idempotency_key in self._alert_idem:
                    self._alert_idem[idempotency_key].status = "UNKNOWN"
            raise AlertOutcomeUnknownError(
                f"alert '{alert_id}' delivery outcome unknown; call reconcile_alert()"
            ) from exc

        if not resp.ok:
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._alert_idem:
                    if self._alert_idem[idempotency_key].alert_id == alert_id:
                        del self._alert_idem[idempotency_key]
            raise AlertDeclinedError(resp.reason or "AlertSink declined alert")

        if not resp.provider_alert_id:
            with self._lock:
                self._unknown_alerts[alert_id] = _UnknownAlert(
                    alert_id, report.feature_name, report.severity, idempotency_key
                )
                if idempotency_key is not None and idempotency_key in self._alert_idem:
                    self._alert_idem[idempotency_key].status = "UNKNOWN"
            raise AlertOutcomeUnknownError(f"malformed AlertSink response for '{alert_id}'")

        receipt = AlertReceipt(alert_id, report.feature_name, report.severity, resp.provider_alert_id)
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._alert_idem:
                self._alert_idem[idempotency_key].status = "COMPLETED"
                self._alert_idem[idempotency_key].receipt = receipt
        return receipt

    def reconcile_alert(
        self,
        alert_id: str,
        provider_alert_id: str | None,
    ) -> AlertReceipt | None:
        """Resolve an UNKNOWN timed-out alert (pass provider_alert_id if delivered, or None if not)."""
        with self._lock:
            pending = self._unknown_alerts.pop(alert_id, None)
            if pending is None:
                raise InvalidStateError(f"alert '{alert_id}' is not pending reconciliation")
            if provider_alert_id is None:
                if pending.idempotency_key is not None:
                    rec = self._alert_idem.get(pending.idempotency_key)
                    if rec is not None and rec.alert_id == alert_id:
                        del self._alert_idem[pending.idempotency_key]
                return None
            receipt = AlertReceipt(alert_id, pending.feature_name, pending.severity, provider_alert_id)
            if pending.idempotency_key is not None and pending.idempotency_key in self._alert_idem:
                self._alert_idem[pending.idempotency_key].status = "COMPLETED"
                self._alert_idem[pending.idempotency_key].receipt = receipt
            return receipt


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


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

    class FakeAlertSink:
        def __init__(self, det_ref: list[DriftDetector]) -> None:
            self.mode = "ok"  # "ok" | "decline" | "timeout" | "slow"
            self.sent: list[str] = []
            self.started = threading.Event()
            self.release = threading.Event()
            self._det_ref = det_ref

        def send(self, alert_id: str, report: DriftReport) -> AlertResponse:
            del report
            if self._det_ref:
                assert not _is_held_here(self._det_ref[0]._lock), "AlertSink must run outside lock"
            if self.mode == "slow":
                self.started.set()
                self.release.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("PagerDuty timed out")
            if self.mode == "decline":
                return AlertResponse(ok=False, reason="rate limited 429")
            self.sent.append(alert_id)
            return AlertResponse(ok=True, provider_alert_id=f"pd-{len(self.sent)}")

    det_ref: list[DriftDetector] = []
    sink = FakeAlertSink(det_ref)
    det = DriftDetector(thresholds=DriftThresholds(min_samples=40), alert_sink=sink)
    det_ref.append(det)

    print("=== 1. Stable numeric feature yields PSI≈0, KS≈0; insufficient samples guarded ===")
    ref = [float(i) for i in range(100)]
    det.register_numeric("amount", ref, num_bins=10, window_size=100)
    for i in range(10):
        det.observe("amount", float(i))
    assert det.evaluate("amount").severity is DriftSeverity.INSUFFICIENT_DATA

    # Fill exact reference distribution -> zero drift
    for i in range(100):
        det.observe("amount", float(i), event_id=f"ev-{i}")
    # Duplicate event_id is ignored
    assert det.observe("amount", 99999.0, event_id="ev-0") is False
    stable = det.evaluate("amount")
    assert stable.severity is DriftSeverity.NONE
    assert stable.psi is not None and stable.psi < 0.01
    assert stable.ks_stat is not None and stable.ks_stat < 0.01

    print("=== 2. Shifted numeric distribution + NaN spike triggers CRITICAL drift ===")
    for i in range(100):
        det.observe("amount", float(150 + i))  # completely shifted above baseline [0, 99]
    shifted = det.evaluate("amount")
    assert shifted.severity is DriftSeverity.CRITICAL
    assert shifted.psi is not None and shifted.psi >= 0.25
    assert shifted.ks_stat == 1.0 and shifted.out_of_range_rate == 1.0

    # NaN/None spike triggers missing-rate CRITICAL without crashing
    det.register_numeric("latency", ref, num_bins=5, window_size=50)
    for i in range(25):
        det.observe("latency", float(i))
    for _ in range(25):
        det.observe("latency", float("nan"))
    nan_rep = det.evaluate("latency")
    assert nan_rep.severity is DriftSeverity.CRITICAL and abs(nan_rep.missing_rate - 0.5) < 1e-9

    print("=== 3. Categorical drift & unseen-category detection ===")
    det.register_categorical("country", ["IN"] * 50 + ["US"] * 50, window_size=100)
    for _ in range(50):
        det.observe("country", "IN")
    for _ in range(50):
        det.observe("country", "ZZ_NEW")  # unseen category!
    cat_rep = det.evaluate("country")
    assert cat_rep.severity is DriftSeverity.CRITICAL and abs(cat_rep.out_of_range_rate - 0.5) < 1e-9

    print("=== 4. External AlertSink: decline, timeout -> UNKNOWN -> reconcile, retry, & 2 at once ===")
    r1 = det.dispatch_alert(shifted, idempotency_key="alrt-1")
    assert det.dispatch_alert(shifted, idempotency_key="alrt-1") == r1 and len(sink.sent) == 1
    rejects(IdempotencyConflictError, lambda: det.dispatch_alert(cat_rep, idempotency_key="alrt-1"))

    sink.mode = "decline"
    rejects(AlertDeclinedError, lambda: det.dispatch_alert(cat_rep, idempotency_key="alrt-dec"))
    sink.mode = "ok"
    assert det.dispatch_alert(cat_rep, idempotency_key="alrt-dec").feature_name == "country"

    sink.mode = "timeout"
    rejects(AlertOutcomeUnknownError, lambda: det.dispatch_alert(nan_rep, idempotency_key="alrt-to"))
    (unk_id,) = det.unknown_alerts()
    rejects(AlertOutcomeUnknownError, lambda: det.dispatch_alert(nan_rep, idempotency_key="alrt-to"))
    reconciled = det.reconcile_alert(unk_id, provider_alert_id="pd-recovered")
    assert reconciled is not None and not det.unknown_alerts()
    sent_before = len(sink.sent)
    assert det.dispatch_alert(nan_rep, idempotency_key="alrt-to") == reconciled
    assert len(sink.sent) == sent_before

    # Two concurrent alert dispatches with the same key: only 1 hits AlertSink
    sink.mode = "slow"
    sink.started.clear()
    sink.release.clear()
    out: list[AlertReceipt] = []
    th = threading.Thread(target=lambda: out.append(det.dispatch_alert(shifted, idempotency_key="alrt-race")))
    th.start()
    assert sink.started.wait(timeout=1.0)
    rejects(AlertInProgressError, lambda: det.dispatch_alert(shifted, idempotency_key="alrt-race"))
    sink.release.set()
    th.join()
    assert len(out) == 1

    print("=== 5. Concurrency: 30 threads observe concurrently into bounded sliding window ===")
    det.register_numeric("conc_feat", ref, num_bins=5, window_size=60)
    barrier = threading.Barrier(30)

    def push(idx: int) -> None:
        barrier.wait()
        for j in range(10):
            det.observe("conc_feat", float((idx * 10 + j) % 100))

    threads = [threading.Thread(target=push, args=(i,)) for i in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert det.evaluate("conc_feat").sample_count == 60

    print("Drift Detector verified!")
