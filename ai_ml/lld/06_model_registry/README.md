# AI/ML Machine Coding: Model Registry & Canary Router
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: Testing a new model on a few users, without confusing them and without ever being left with no working model.
- **Picture it**: A bakery with a new bread recipe. Every customer card has a fixed number from 0 to 9,999. This week, numbers below 1,000 get the new bread. Next week it is numbers below 2,000, so nobody who had the new bread goes back to the old one.
- **Key idea**: The number comes from a *hash* of the user and a salt. Only the border moves. Each version has a stage with allowed moves, and one lock makes a change of stage a single step. If the new version has too many errors, it is taken back automatically.
- **Why the simple way fails**: Choose by chance on every request. With 10% on the new version, a user who sends 20 requests has about an 88% chance to see both versions.
- **Remember**: "A stable hash decides who sees it, and raising the percentage only adds users."

---

## 1. Functional Requirements (FR)
- Register immutable model versions with metrics and lineage.
- Stages: `STAGING → CANARY → PRODUCTION → ARCHIVED`, legal moves only.
- Send N% of users to the canary; promote or roll back.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- The same user always gets the same version at a given percentage.
- Raising the percentage only adds users to the canary.
- Promotion and rollback are atomic: never zero or two production versions.
- Automatic rollback when a guardrail is broken.

---

## 3. Recommended Design Patterns
- State: version lifecycle
- Strategy: traffic split and promotion policy
- Observer: audit events

---

## 4. What the Self-Check Must Prove
- Stable assignment, and a split close to the target over 10,000 users.
- Illegal moves raise a domain error.
- Concurrent promotions leave exactly one production version.
- Guardrail breach rolls back.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `ModelVersion` that never changes, stages | Draw the allowed moves first |
| 10–25 | Register, start canary, promote | One lock, so there is never a second production version |
| 25–35 | `HashBucketSplit` | A user keeps their number, only the border moves |
| 35–50 | Results of the canary and automatic rollback | Wait for enough requests before judging |
| 50–60 | Audit events and the two-promotions test | The name of the expected version stops an old click |

| Operation | Cost | Why |
|---|---|---|
| Route a user | O(length of the id) | One hash and one comparison |
| Change a stage | O(1) | Under the lock of the registry |

---

## 6. Interviewer Follow-ups
1. **Why hash the user id with an experiment-specific salt?**
   With one shared salt, the same users would always be first in every rollout, and experiments would influence each other. A separate salt gives an independent but stable choice for each one.
2. **How do 200 servers learn about a rollback within seconds?**
   Push the change to servers that watch the configuration, with short polling as a backup. Keep the previous model loaded so switching is instant, and have each server report the version it serves.
3. **How does this differ from an A/B test?**
   A canary asks "is it safe?": a small share, technical limits, quick rollback. An A/B test asks "is it better?": a planned sample size and a user or business metric. Do the canary first.
4. **What if the new model needs a new feature?**
   Release the feature first and check that it is correct online and in history. The registry should record which features a model needs, and deployment should fail if one is missing. Keep old features while rollback is possible.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/06_model_registry/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ModelRegistry {
        +register(model_name, version, artifact_uri, metrics, lineage) VersionRecord
        +start_canary(model_name, version, percentage, salt) VersionRecord
        +promote_canary(model_name, expected_version) VersionRecord
        +rollback_canary(model_name, reason, expected_version) VersionRecord
        +route(model_name, user_id) RouteDecision
        +record_canary_outcome(model_name, version, latency_ms, failed) Optional
    }
    class VersionRecord {
        +ModelVersion spec
        +ModelStage stage
    }
    class ModelVersion {
        +str model_name
        +str version
        +str artifact_uri
        +Lineage lineage
    }
    class TrafficSplitStrategy {
        <<interface>>
        +in_canary(user_id, salt, percentage) bool
    }
    class HashBucketSplit {
        +in_canary(user_id, salt, percentage) bool
    }
    class GuardrailPolicy {
        <<interface>>
        +check_breach(telemetry) Optional
    }
    class ThresholdGuardrail {
        +check_breach(telemetry) Optional
    }
    class CanaryTelemetry {
        +int requests
        +int errors
        +float max_latency_ms
        +float error_rate
        +float avg_latency_ms
    }
    ModelRegistry "1" *-- "many" VersionRecord
    VersionRecord --> ModelVersion
    ModelRegistry --> TrafficSplitStrategy
    TrafficSplitStrategy <|.. HashBucketSplit
    ModelRegistry --> GuardrailPolicy
    GuardrailPolicy <|.. ThresholdGuardrail
    GuardrailPolicy ..> CanaryTelemetry : inspects
```

### Model version stages
```mermaid
stateDiagram-v2
    [*] --> STAGING: register()
    STAGING --> CANARY: start_canary()
    STAGING --> ARCHIVED: archive_staging()
    CANARY --> PRODUCTION: promote_canary()
    CANARY --> ARCHIVED: rollback_canary(), by hand or after check_breach()
    PRODUCTION --> ARCHIVED: replaced by promoted canary
    ARCHIVED --> [*]
```

**Say while drawing:** Every model has at most one `CANARY` and one `PRODUCTION` version at a time, enforced inside `ModelRegistry`'s lock. `HashBucketSplit` keeps a user sticky to the same version across requests, and `record_canary_outcome()` rolls back automatically the moment `GuardrailPolicy` detects an error-rate or latency breach.

