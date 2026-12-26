# AI/ML Machine Coding: Feature Store with Point-in-Time Joins
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.10+` (standard library only)

---

## 1. Functional Requirements (FR)
- Register features with a TTL and default value.
- Serve the latest value per entity online.
- Build training sets using only what was known at each label's timestamp.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- No future leakage, including values that happened earlier but arrived later.
- Late events must not overwrite newer online values.
- Online and offline agree for the same moment.

---

## 3. Recommended Design Patterns
- Facade: `FeatureStore` over two stores
- Value objects: frozen events and rows
- Single write path

---

## 4. What the Self-Check Must Prove
- Boundary cases for time, availability and TTL.
- Late events.
- Replayed serving equals the training set.

---

## 5. Interviewer Follow-ups
1. Why are both `event_time` and `available_time` needed?
2. How would you do this join on 10B rows?
3. The online write succeeds and the offline write fails. Now what?
4. How do you backfill a new feature honestly?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/04_feature_store/solution.py
```
