# AI/ML Machine Coding: ML Data & Prediction Drift Detector
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Register baseline reference distributions for **numeric** features (quantile-bucketed PSI + exact two-sample Kolmogorov-Smirnov statistic `D`) and **categorical** features (categorical PSI + unseen-category rate).
- Ingest live serving observations into a thread-safe bounded sliding window (`observe`), with optional `event_id` deduplication so retried inference logs are not double-counted.
- Track missing-value (`None` / `NaN`) rates and out-of-range rates alongside distribution shift, suppressing noisy alerts until `min_samples` are collected.
- Evaluate drift reports lock-free (`evaluate`) and deliver drift alerts through an external `AlertSink` (`dispatch_alert`) with idempotency, timeout/decline handling, concurrent dispatch protection, and `UNKNOWN` alert reconciliation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during statistical computation or external alert calls**: window data is snapshotted under lock; KS/PSI calculation and `AlertSink.send()` run strictly outside all locks.
- **Numerical safety**: zero-count buckets use a small epsilon floor (`1e-6`) so `ln(actual / expected)` never divides by zero; `NaN` and `None` are routed to missing-rate tracking rather than corrupting quantile comparisons.
- **External call resilience**: `dispatch_alert()` handles timeout (`AlertOutcomeUnknownError` -> `unknown_alerts()` + `reconcile_alert()`), definitive decline (`AlertDeclinedError`), idempotent retries (no duplicate pages), and two concurrent dispatches with the same key (`AlertInProgressError`).

---

## 3. Recommended Design Patterns
- **Strategy / Polymorphic Feature Monitors**: numeric (quantile PSI + KS) and categorical (frequency PSI + unseen-token) evaluators share a uniform `DriftReport` schema.
- **Sliding Window Ring Buffer**: `collections.deque(maxlen=window_size)` bounds memory per feature.
- **Idempotency & Reconciliation State Machine**: prevents alert storms on retry and resolves timed-out webhook deliveries.

---

## 4. What the Self-Check Must Prove
- Identical distribution yields `PSI ≈ 0.0`, `KS ≈ 0.0`, and `DriftSeverity.NONE`; shifted numeric distribution triggers `CRITICAL` PSI and high KS `D`.
- Categorical drift and unseen categories trigger `WARNING`/`CRITICAL`; `None`/`NaN` spikes trigger missing-rate drift without crashing.
- Insufficient samples (`< min_samples`) report `INSUFFICIENT_DATA` instead of false alarms.
- Duplicate `event_id` observations are ignored; 30 concurrent observers respect `window_size` safely.
- External `AlertSink` checks: decline releases key, timeout -> `UNKNOWN` -> `reconcile_alert()`, idempotent retry sends once, and two concurrent dispatches with the same key send at most once.

---

## 5. Interviewer Follow-ups
1. **Why use quantile bins from the reference distribution for PSI instead of equal-width bins?**
   Real data is often uneven. With equal widths, most values land in one bin and the others are nearly empty and noisy. Quantile bins start with about the same share each.
2. **What kind of shift can KS detect that a coarse 10-bin PSI might miss (and vice versa)?**
   KS compares the full distributions, so it sees a shift inside one wide bin. It reports only the largest gap and is weak in the tails. PSI adds up changes over all bins and also works for categories.
3. **Why must `NaN` values be separated into a missing-rate metric before computing KS or quantiles?**
   `<`, `>` and `==` with `NaN` are always false (only `!=` is true), so sorting and binning give wrong results. A jump in missing values is also a signal of its own, often a broken pipeline.
4. **How do you distinguish harmless seasonal drift from real concept drift before triggering automatic retraining?**
   Compare with the same period last week or last year. Concept drift means the link between input and result changed, and input data alone cannot show it, so check quality once labels arrive. Rule out a data bug before retraining.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/14_drift_detector/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class DriftDetector {
        +register_numeric(name, reference_values, num_bins, window_size)
        +register_categorical(name, reference_values, window_size)
        +observe(feature_name, value, event_id) bool
        +evaluate(feature_name) DriftReport
        +dispatch_alert(report, idempotency_key) AlertReceipt
        +reconcile_alert(alert_id, provider_alert_id) Optional
        +unknown_alerts() tuple
    }
    class _FeatureState {
        +str name
        +FeatureKind kind
        +int window_size
        +Lock lock
    }
    class DriftThresholds {
        +float psi_warning
        +float psi_critical
        +float ks_warning
        +float ks_critical
        +int min_samples
    }
    class DriftReport {
        +str feature_name
        +int sample_count
        +float psi
        +float ks_stat
        +float missing_rate
        +DriftSeverity severity
    }
    class AlertSink {
        <<interface>>
        +send(alert_id, report) AlertResponse
    }
    class AlertReceipt {
        +str alert_id
        +str feature_name
        +DriftSeverity severity
        +str provider_alert_id
    }
    DriftDetector "1" *-- "many" _FeatureState : one lock per feature
    DriftDetector --> DriftThresholds
    DriftDetector --> AlertSink
    DriftDetector ..> DriftReport : computes
    DriftDetector ..> AlertReceipt : returns
```

### Observing samples, evaluating drift and alerting
```mermaid
sequenceDiagram
    actor P as Producer
    participant D as DriftDetector
    participant F as _FeatureState
    participant S as AlertSink
    P->>D: observe(feature_name, value, event_id)
    D->>F: Lock feature, dedup event_id, append to bounded sliding window
    P->>D: evaluate(feature_name)
    D->>F: Snapshot window under feature lock and unlock
    Note over D: Compute PSI, KS statistic, missing-rate delta and out-of-range rate outside lock
    D-->>P: DriftReport
    P->>D: dispatch_alert(report, idempotency_key)
    Note over D: Reserve idempotency slot under lock; release lock before calling AlertSink
    D->>S: send(alert_id, report)
    alt Sink accepts
        S-->>D: AlertResponse ok with provider_alert_id
        D-->>P: AlertReceipt
    else Sink declines
        S-->>D: ok false
        D--xP: AlertDeclinedError; clear idempotency slot
    else Sink times out
        S--xD: Timeout
        Note over D: Track _UnknownAlert until external outcome is confirmed
        D--xP: AlertOutcomeUnknownError
        P->>D: reconcile_alert(alert_id, provider_alert_id)
        Note over D: Finalize AlertReceipt or clear failed alert slot
    end
```

**Say while drawing:** Each `_FeatureState` holds its own `Lock` so high-volume ingestion on one feature never blocks another, and `evaluate()` copies the window snapshot before running PSI and KS math outside the lock. Alert delivery uses idempotency keys and `_UnknownAlert` tracking so a timed-out pager webhook is resolved by `reconcile_alert()` without double-paging.

