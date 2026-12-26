# AI/ML Machine Coding: Vector Index (HNSW)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.10+` (standard library only)

---

## 1. Functional Requirements (FR)
- Add, delete and search vectors by cosine similarity, returning the top k.
- Filter results by metadata (for example, tenant).
- Offer an exact index and an approximate one behind the same interface.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Approximate search checks a small part of the data with recall@10 of at least 0.95.
- A filter must not cause fewer than k results when matches exist nearby.
- Safe under concurrent reads and writes.

---

## 3. Recommended Design Patterns
- Strategy: `ExactIndex` and `HNSWIndex` behind a `VectorIndex` protocol
- Dependency inversion: recall is measured against the interface
- Tombstone deletes

---

## 4. What the Self-Check Must Prove
- Recall against brute force, and the number of distance checks.
- Filtered search returns k results from the right tenant.
- Deleted ids disappear and can be added again.

---

## 5. Interviewer Follow-ups
1. Why keep deleted nodes in the graph, and when do you rebuild?
2. A filter matches only 0.1% of items. Why is brute force over the matches better?
3. One lock serializes all searches. How would you allow parallel reads?
4. How would you shard this over 20 machines?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/01_vector_index/solution.py
```
