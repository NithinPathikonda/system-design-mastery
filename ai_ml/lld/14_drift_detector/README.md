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
1. Why use **quantile bins** from the reference distribution for PSI instead of equal-width bins?
2. What kind of shift can KS detect that a coarse 10-bin PSI might miss (and vice versa)?
3. Why must `NaN` values be separated into a missing-rate metric before computing KS or quantiles?
4. How do you distinguish harmless seasonal drift from real concept drift before triggering automatic retraining?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/14_drift_detector/solution.py
```
