# AI/ML Machine Coding: Model Registry & Canary Router
**Difficulty**: `Hard` | **Language**: `Python 3.10+` (standard library only)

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
1. Why hash the user id with an experiment-specific salt?
2. How do 200 servers learn about a rollback within seconds?
3. How does this differ from an A/B test?
4. What if the new model needs a new feature?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/06_model_registry/solution.py
```
