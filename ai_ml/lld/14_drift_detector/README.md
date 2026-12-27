# AI/ML Machine Coding: ML Data & Prediction Drift Detector
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: catching shifts in live feature distributions accurately over rolling windows without choking on `NaN` values, duplicate events, tiny samples, or noisy alert storms.
- **Picture it**: a factory quality inspector comparing today's rolling tray of widget widths against last month's baseline histogram, counting broken gauges separately so empty readings never distort the chart.
- **Key idea**: bin numeric features by reference *quantiles* for *PSI*, run exact two-sample *KS* over sorted arrays, keep a bounded per-feature window and dedup set under per-feature locks, and send alerts lock-free with idempotency and timeout reconciliation.
- **Why the simple way fails**: equal-width bins can put 95% of skewed values into 1 of 10 bins, `NaN` breaks `<` and sorting silently, and alerting on 3 samples triggers false alarms from normal noise.
- **Remember**: "Separate missing/`NaN` rates first, combine quantile-binned PSI with KS over a bounded window, suppress tiny samples, and reconcile timed-out alerts."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `DriftThresholds`, `DriftReport`, `_FeatureState` with bounded `deque(maxlen)` + per-feature `lock` | Ask: how should `None`, `NaN`, and `Inf` be treated, and what is the minimum sample count? |
| 10–25 | `register_numeric()` (quantile bin edges + sorted ref) and `register_categorical()` | Pre-sort reference values once on registration for fast KS merges |
| 25–40 | `observe()` with bounded FIFO dedup set + `evaluate()` running stats outside locks | Snapshot `list(st.window)` under `st.lock`, then compute PSI and two-sample KS lock-free |
| 40–50 | `dispatch_alert()` calling `AlertSink` outside lock + `reconcile_alert()` | Hold idempotency key in `UNKNOWN` on timeout so alerts never duplicate |
| 50–60 | Missing-rate spikes, unseen categories, concurrency and timeout tests | Verify `NaN`/`Inf` isolation, `INSUFFICIENT_DATA` guard, and dedup bounds |

| Operation | Cost | Why |
|---|---|---|
| `register_numeric()` | O(R log R + R log B) | Sorts `R` valid reference values outside lock and bins them into `B` quantile buckets via `bisect_right` |
| `register_categorical()` | O(R) | Counts `R` reference observations outside lock |
| `observe()` | O(1) amortized | Lookup under registry lock, then bounded `deque`/`set` dedup and `deque(maxlen)` append under `st.lock` |
| `evaluate()` (numeric) | O(n log n + n log B + R) | Copies `n <= window_size` samples under lock, then sorts `n`, bins into `B` buckets, and runs two-pointer KS over `R` + `n` outside lock |
| `evaluate()` (categorical) | O(n + C_ref log C_ref) | Counts `n` samples and sorts `C_ref` reference categories for deterministic PSI |
| `dispatch_alert()` / `reconcile_alert()` | O(1) + alert sink I/O | Idempotency check under lock; `AlertSink.send()` runs outside lock |
| Memory | O(sum(R + W + dedup_capacity) + alert_idem) | Per-feature windows and dedup sets are bounded; `ref_sorted` keeps `R` floats and `_alert_idem` stays in memory |

---

## 6. Interviewer Follow-ups
1. **Why use quantile bins from the reference distribution for PSI instead of equal-width bins?**
   Real data is often uneven. With equal widths, most values land in one bin and the others are nearly empty and noisy. Quantile bins start with about the same share each.
2. **What kind of shift can KS detect that a coarse 10-bin PSI might miss (and vice versa)?**
   KS compares the full distributions, so it sees a shift inside one wide bin. It reports only the largest gap and is weak in the tails. PSI adds up changes over all bins and also works for categories.
3. **Why must `NaN` values be separated into a missing-rate metric before computing KS or quantiles?**
   `<`, `>` and `==` with `NaN` are always false (only `!=` is true), so sorting and binning give wrong results. A jump in missing values is also a signal of its own, often a broken pipeline.
4. **How do you distinguish harmless seasonal drift from real concept drift before triggering automatic retraining?**
   Compare with the same period last week or last year. Concept drift means the link between input and result changed, and input data alone cannot show it, so check quality once labels arrive. Rule out a data bug before retraining.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/14_drift_detector/solution.py
```

---

## 8. Diagrams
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
        +unknown_alerts() list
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
        +Optional psi
        +Optional ks_stat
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
    D->>F: under the feature lock: skip a repeated event_id, add to the window
    P->>D: evaluate(feature_name)
    D->>F: copy the window under the feature lock
    Note over D: compute PSI, KS and the missing rate with no lock held
    D-->>P: DriftReport
    P->>D: dispatch_alert(report, idempotency_key)
    Note over D: reserve the key under the lock, then release it
    D->>S: send(alert_id, report)
    alt accepted
        S-->>D: ok + provider_alert_id
        D-->>P: AlertReceipt
    else declined
        S-->>D: not ok
        D--xP: AlertDeclinedError, key freed
    else no answer
        S--xD: timeout
        Note over D: save _UnknownAlert, key becomes UNKNOWN
        D--xP: AlertOutcomeUnknownError
        P->>D: reconcile_alert(alert_id, provider_alert_id)
        Note over D: store the receipt, or free the key so the caller can retry
    end
```

**Say while drawing:** Each `_FeatureState` holds its own `Lock` so high-volume ingestion on one feature never blocks another, and `evaluate()` copies the window snapshot before running PSI and KS math outside the lock. Alert delivery uses idempotency keys and `_UnknownAlert` tracking so a timed-out pager webhook is resolved by `reconcile_alert()` without double-paging.

