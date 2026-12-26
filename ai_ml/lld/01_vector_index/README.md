# AI/ML Machine Coding: Vector Index (HNSW)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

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
1. **Why keep deleted nodes in the graph, and when do you rebuild?**
   Deleted nodes still connect other nodes, so removing them could cut paths and lower recall. They are skipped in results only. Rebuild when measured latency or recall gets worse as deleted nodes add up.
2. **A filter matches only 0.1% of items. Why is brute force over the matches better?**
   Of 1 million items, 0.1% is 1,000. Comparing 1,000 vectors is fast and exact. A graph search would walk mostly through items that do not match and might return too few.
3. **One lock serializes all searches. How would you allow parallel reads?**
   Let readers use an immutable copy of the graph and need no lock. New items go to a small separate segment that is searched as well, and a background job merges it and swaps the reference.
4. **How would you shard this over 20 machines?**
   Spread items by ID, send each query to all 20 machines, take the top k from each and merge. The slowest machine sets the latency, so add replicas. Grouping similar items on one machine lets you ask fewer machines, but it can miss results.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/01_vector_index/solution.py
```
