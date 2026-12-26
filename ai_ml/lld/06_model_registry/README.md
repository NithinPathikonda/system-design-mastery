# AI/ML Machine Coding: Model Registry & Canary Router
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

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

## 5. Interviewer Follow-ups
1. **Why hash the user id with an experiment-specific salt?**
   With one shared salt, the same users would always be first in every rollout, and experiments would influence each other. A separate salt gives an independent but stable choice for each one.
2. **How do 200 servers learn about a rollback within seconds?**
   Push the change to servers that watch the configuration, with short polling as a backup. Keep the previous model loaded so switching is instant, and have each server report the version it serves.
3. **How does this differ from an A/B test?**
   A canary asks "is it safe?": a small share, technical limits, quick rollback. An A/B test asks "is it better?": a planned sample size and a user or business metric. Do the canary first.
4. **What if the new model needs a new feature?**
   Release the feature first and check that it is correct online and in history. The registry should record which features a model needs, and deployment should fail if one is missing. Keep old features while rollback is possible.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/06_model_registry/solution.py
```
