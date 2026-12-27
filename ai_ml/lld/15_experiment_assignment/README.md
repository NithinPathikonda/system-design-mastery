# AI/ML Machine Coding: Deterministic Experiment Assignment Engine
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: assigning users deterministically across many experiments so ramping traffic from 10% to 50% never flips existing users between variants and never double-counts exposures.
- **Picture it**: two separate lottery wheels for a clinical trial. The first wheel decides whether a volunteer enters the trial; the second wheel decides which treatment they receive, so expanding the trial only adds volunteers without switching anyone's group.
- **Key idea**: use *two-stage salted SHA-256 hashing* (`layer_salt` for disjoint `BucketRange`s across mutually exclusive experiments, `exp_salt` for variant weights), run targeting rules and exposure logging outside the lock, and track timed-out exposures for reconciliation.
- **Why the simple way fails**: using one `hash(user) % 100` for both ramp and split puts buckets 0–9 all in variant A at 10% (zero users in B), or reshuffles buckets 5–9 from B to A when ramping to 50%.
- **Remember**: "Hash twice with separate salts—layer salt for enrollment, experiment salt for variant—and log exposures idempotently outside the lock."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `BucketRange`, `VariantSpec`, `UserContext`, `Assignment`, SHA-256 bucket helper | Ask: must ramping traffic from 10% to 50% keep existing users in the same variant? |
| 10–25 | `create_layer()`, `create_experiment()` (overlap check), `assign()` with two-stage hashing | Use `layer_salt` for traffic range and `exp_salt` for variant split |
| 25–40 | `assign_layer()`, `TargetingRule` outside lock, `set_override()`, `update_traffic_range()` | Copy-on-write immutable `_ExperimentConfig` lets hashing and targeting run lock-free |
| 40–50 | `pause_experiment()`, `resume_experiment()`, `conclude_experiment()`, `log_exposure()` + `reconcile_exposure()` | Keep `ExposureLogger.record()` outside lock and guard retries with idempotency |
| 50–60 | Sticky ramp tests, orthogonality checks, and exposure timeout/concurrency tests | Verify 0% variant flips when ramping and orthogonal splits across two layers |

| Operation | Cost | Why |
|---|---|---|
| `create_layer()`, `pause_experiment()` | O(1) | Direct dictionary lookup/update under lock |
| `create_experiment()`, `update_traffic_range()`, `resume_experiment()` | O(E_L + V) | Checks `V` variant weights and scans `E_L` experiments in the layer for overlapping bucket ranges |
| `assign()` | O(V + T_target) | O(1) snapshot under lock, then `TargetingRule`, 1–2 SHA-256 hashes, and walking `V` variant weights outside lock |
| `assign_layer()` | O(E_L log E_L + V + T_target) | Snapshots `E_L` layer configs under lock, sorts them by `experiment_id` outside lock, scans for matching range, and picks variant |
| `log_exposure()` / `reconcile_exposure()` | O(1) + logger I/O | Idempotency reserve under lock; `ExposureLogger.record()` runs outside lock |
| Memory | O(layers + experiments + overrides + exposure_idem) | `_exp_idem` and `_overrides` stay in memory |

---

## 6. Interviewer Follow-ups
1. **Why must each experiment use its own salt in `SHA-256(salt + unit_id)` instead of hashing `unit_id` directly?**
   Without a salt, a user has the same number in every experiment, so the same people always get the new version. The experiments then influence each other.
2. **Why does naively using `hash(unit_id) % 100` for both traffic ramp-up and variant selection break when ramping from 10% to 50%?**
   At 10% you enrol buckets 0–9. If variant A is "bucket below 50", all of them get A and B is empty, and at 50% it is the same. If you split the enrolled range in half instead, buckets 5–9 move from B to A during the ramp. Use separate salts for enrolment and variant.
3. **What causes Sample Ratio Mismatch (SRM), and how do idempotent exposure logs and pre-assignment checks help prevent it?**
   Typical causes: one variant crashes before logging, bots are filtered unevenly, or events are counted twice. Idempotent logging removes the last one. Compare the counts with the planned split using a chi-squared test, and do not trust the result if it fails.
4. **When is an overlapping multi-layer design better than putting every experiment in one global mutual-exclusion layer?**
   When many teams run tests on unrelated parts. With one global layer each user is in only one test, so traffic runs out. Put tests in the same layer only if their changes could affect each other.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/15_experiment_assignment/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ExperimentEngine {
        +create_layer(layer_id, salt)
        +create_experiment(experiment_id, layer_id, layer_range, variants, salt, targeting)
        +update_traffic_range(experiment_id, new_range)
        +pause_experiment(experiment_id)
        +resume_experiment(experiment_id)
        +conclude_experiment(experiment_id, winner_variant)
        +assign(experiment_id, user) Optional
        +assign_layer(layer_id, user) Optional
        +log_exposure(assignment, idempotency_key) ExposureReceipt
        +reconcile_exposure(exposure_id, event_ack_id) Optional
    }
    class _LayerState {
        +str layer_id
        +str layer_salt
    }
    class _ExperimentConfig {
        +str experiment_id
        +str exp_salt
        +BucketRange layer_range
        +ExperimentState state
        +str winner_variant
    }
    class BucketRange {
        +int start
        +int end
        +contains(bucket) bool
        +overlaps(other) bool
    }
    class VariantSpec {
        +str name
        +int weight_bps
    }
    class Assignment {
        +str experiment_id
        +str layer_id
        +str unit_id
        +str variant
        +str reason
    }
    class ExposureLogger {
        <<interface>>
        +record(exposure_id, assignment) ExposureResponse
    }
    ExperimentEngine "1" *-- "many" _LayerState
    _LayerState "1" *-- "many" _ExperimentConfig : running ranges never overlap
    _ExperimentConfig --> BucketRange
    _ExperimentConfig "1" *-- "many" VariantSpec
    ExperimentEngine --> ExposureLogger
    ExperimentEngine ..> Assignment : returns
```

### Experiment lifecycle states
```mermaid
stateDiagram-v2
    [*] --> RUNNING: create_experiment()
    RUNNING --> PAUSED: pause_experiment()
    PAUSED --> RUNNING: resume_experiment()
    RUNNING --> CONCLUDED: conclude_experiment()
    PAUSED --> CONCLUDED: conclude_experiment()
    CONCLUDED --> [*]
```

**Say while drawing:** Running experiments inside one `_LayerState` own disjoint `BucketRange` slices checked via `overlaps()`, while separate layers hash with distinct `layer_salt` values for orthogonal assignment. Exposure logging runs `ExposureLogger.record()` outside locks with idempotency keys and `reconcile_exposure()` for timeouts so a retried exposure is not counted twice and a timed-out one is settled instead of guessed.

