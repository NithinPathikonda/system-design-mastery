# AI/ML Machine Coding: Feature Store with Point-in-Time Joins
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: Training data must contain only what you really knew at that moment.
- **Picture it**: An exam about the past with one rule: for a question about Tuesday, you may use only newspapers that had been delivered by Tuesday. A report about Monday that was delivered on Wednesday does not count.
- **Key idea**: Each value has two times: when it happened and when you knew it. For each label, search back for the newest value that had happened *and* was known by then. This is a *point-in-time join*. The same write also updates the value used for live predictions.
- **Why the simple way fails**: Join each label with the latest value. A customer had 3 orders when they left, and has 8 today. The model learns from the 8, looks excellent in tests, and fails in real use, because the future is not available there.
- **Remember**: "Two times for each value, and one write path for training and serving."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `FeatureEvent` with its two times | Draw Monday's event that arrives on Wednesday |
| 10–25 | `OfflineStore.as_of()` | Search by event time, then check that it was known |
| 25–35 | `OnlineStore` | An older event never replaces a newer value |
| 35–45 | One `ingest()` for both | Two write paths would drift apart |
| 45–60 | Training set, and the replay test | Serving and training must give the same numbers |

| Operation | Cost | Why |
|---|---|---|
| Online read | O(features) | One lookup for each feature |
| Point-in-time lookup | O(log h + late) | `h` events of one entity, then a step back for each late one |
| Ingest | O(h) at worst | A late event is inserted in the middle of a list |

---

## 6. Interviewer Follow-ups
1. **Why are both `event_time` and `available_time` needed?**
   `event_time` picks the latest value before the label. `available_time` checks that you already knew it. An event from Monday that arrived on Wednesday must not be used for a prediction made on Tuesday.
2. **How would you do this join on 10B rows?**
   Partition both sides by entity, sort by time inside each partition, and join in one pass. Limit how far back you look, and read only the needed dates and columns.
3. **The online write succeeds and the offline write fails. Now what?**
   Do not write to both directly. Write the event to one durable log first and let both stores read from it, with writes that are safe to repeat. A regular comparison finds differences. The online store must ignore an event older than the one it has.
4. **How do you backfill a new feature honestly?**
   Compute it from raw history with the same code, as of each past moment. Set `available_time` to when it would really have been known, including the pipeline's delay. Never fill the past with today's values.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/04_feature_store/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class FeatureStore {
        +register(definition)
        +ingest(event)
        +get_online(entity_id, features, now) Dict
        +build_training_set(labels, features) List
    }
    class OnlineStore {
        +put(event) bool
        +get(feature, entity_id) FeatureEvent
    }
    class OfflineStore {
        +append(event)
        +as_of(feature, entity_id, at, ttl_s) FeatureEvent
    }
    class FeatureDefinition {
        +str name
        +float ttl_s
        +Value default
    }
    class FeatureEvent {
        +str feature
        +str entity_id
        +Value value
        +float event_time
        +float available_time
    }
    class LabelRow {
        +str entity_id
        +float timestamp
        +Value label
    }
    class TrainingRow {
        +str entity_id
        +float timestamp
        +Mapping features
        +Value label
    }
    FeatureStore "1" *-- "1" OnlineStore
    FeatureStore "1" *-- "1" OfflineStore
    FeatureStore "1" *-- "many" FeatureDefinition
    OnlineStore ..> FeatureEvent
    OfflineStore ..> FeatureEvent
    FeatureStore ..> LabelRow
    FeatureStore ..> TrainingRow
```

### Point-in-time ingest and training lookup
```mermaid
sequenceDiagram
    actor P as Producer
    participant FS as FeatureStore
    participant Hot as OnlineStore
    participant Hist as OfflineStore
    actor Tr as Trainer
    P->>FS: ingest(event)
    alt available_time < event_time
        FS--xP: InvalidTimestampError
    else Valid timestamps
        Note over FS: Under RLock update both stores atomically
        FS->>Hist: append(event)
        FS->>Hot: put(event) keeping the newer event_time
    end
    Tr->>FS: build_training_set(labels, features)
    FS->>Hist: as_of(feature, entity_id, at, ttl_s)
    Note over Hist: find the last event_time <= at, then walk back within ttl_s to one with available_time <= at
    Hist-->>FS: Matching FeatureEvent or None
    FS-->>Tr: TrainingRow with value or default
```

**Say while drawing:** One `ingest()` call updates both `OfflineStore` and `OnlineStore` under a shared lock so training and serving read the same definitions and TTL rules. Checking `available_time <= at` in `as_of()` stops late-arriving backfill events from leaking future information into historical training rows.

