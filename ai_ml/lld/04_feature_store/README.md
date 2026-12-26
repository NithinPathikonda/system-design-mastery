# AI/ML Machine Coding: Feature Store with Point-in-Time Joins
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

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
1. **Why are both `event_time` and `available_time` needed?**
   `event_time` picks the latest value before the label. `available_time` checks that you already knew it. An event from Monday that arrived on Wednesday must not be used for a prediction made on Tuesday.
2. **How would you do this join on 10B rows?**
   Partition both sides by entity, sort by time inside each partition, and join in one pass. Limit how far back you look, and read only the needed dates and columns.
3. **The online write succeeds and the offline write fails. Now what?**
   Do not write to both directly. Write the event to one durable log first and let both stores read from it, with writes that are safe to repeat. A regular comparison finds differences. The online store must ignore an event older than the one it has.
4. **How do you backfill a new feature honestly?**
   Compute it from raw history with the same code, as of each past moment. Set `available_time` to when it would really have been known, including the pipeline's delay. Never fill the past with today's values.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/04_feature_store/solution.py
```
