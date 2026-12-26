# AI/ML Machine Coding: Deterministic Experiment Assignment Engine
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Deterministic, stateless user-to-variant bucketing using `SHA-256` across `10,000` basis-point buckets (`0.01%` granularity) with per-layer and per-experiment salts.
- Support **mutual-exclusion layers** (overlapping experiment framework): at most one experiment in a layer matches a user, while experiments in different layers run orthogonally without correlation.
- Support **monotonic traffic ramp-up** (e.g., 10% -> 50% -> 100%) without reshuffling any already-assigned user's variant.
- Support attribute targeting rules (`UserContext`), QA forced overrides, experiment pause/kill-switch, and winner rollout (`conclude_experiment`).
- Record exposure events via an external `ExposureLogger` with deduplication (`idempotency_key`), timeout/decline handling, concurrent duplicate protection, and `UNKNOWN` exposure reconciliation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during targeting evaluation or external exposure logging**: experiment configs are snapshotted under lock; custom targeting predicates and `ExposureLogger.record()` run strictly outside all locks.
- **No variant reshuffling on ramp**: independent layer hashing (traffic allocation) and experiment hashing (variant choice) guarantee 100% sticky variants across traffic increases.
- **Zero Sample Ratio Mismatch (SRM) from retries**: idempotent `log_exposure()` ensures network retries and two simultaneous calls never double-log an exposure.
- **External call resilience**: tested for `ExposureLogger` timeout -> `UNKNOWN` -> `reconcile_exposure()`, decline, retry, and two concurrent requests at once.

---

## 3. Recommended Design Patterns
- **Overlapping Experiment Layers**: separates mutual-exclusion traffic partitioning (`layer_salt`) from variant selection (`exp_salt`).
- **Specification / Predicate**: lock-free targeting filters over immutable `UserContext`.
- **Idempotency & Reconciliation State Machine**: tracks timed-out exposure logs (`unknown_exposures()` / `reconcile_exposure()`).

---

## 4. What the Self-Check Must Prove
- Determinism (same `(unit_id, experiment_id)` always produces the same variant) and uniform distribution across 10,000 users (~50/50 split within tight tolerance).
- Mutual exclusion: two experiments sharing non-overlapping slices of one layer never assign the same user; two experiments in different layers are statistically independent.
- Monotonic ramp-up (10% -> 50%): 100% of users previously assigned at 10% keep their exact same variant at 50%.
- Targeting filter runs outside the lock; QA override and kill-switch (`PAUSED`) / `CONCLUDED` work cleanly.
- External `ExposureLogger` checks: decline releases key, timeout -> `UNKNOWN` -> `reconcile_exposure()`, retry logs once, and two concurrent calls with same key log at most once.
- A concluded experiment cannot be paused or resumed.

---

## 5. Interviewer Follow-ups
1. Why must each experiment use its own salt in `SHA-256(salt + unit_id)` instead of hashing `unit_id` directly?
2. Why does naively using `hash(unit_id) % 100` for both traffic ramp-up and variant selection break when ramping from 10% to 50%?
3. What causes Sample Ratio Mismatch (SRM), and how do idempotent exposure logs and pre-assignment checks help prevent it?
4. When is an overlapping multi-layer design better than putting every experiment in one global mutual-exclusion layer?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/15_experiment_assignment/solution.py
```
