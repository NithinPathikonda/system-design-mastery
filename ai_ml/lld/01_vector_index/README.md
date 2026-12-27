# AI/ML Machine Coding: Vector Index (HNSW)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: Finding the most similar vectors without comparing the query with all of them.
- **Picture it**: Looking for a person in a foreign city by asking around. Each person sends you to a friend who lives closer to the target. The first ones know people far away, and the last ones know the neighbours.
- **Key idea**: This is a graph search called *HNSW*. The upper layers have few points and make long jumps, and the bottom layer has all points and makes small steps. A filter does not stop the walk: you may pass through somebody who does not match, but you do not return them.
- **Why the simple way fails**: Compare the query with every vector. With *1 million* vectors of 768 numbers, that is 768 million multiplications for one query. It is always right, so keep it to measure the fast version.
- **Remember**: "The graph is fast but can miss some results, so I measure recall against exact search."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | The interface and unit-length vectors | Then a cosine is only a dot product |
| 10–20 | `ExactIndex` | Always write this first. It is the truth you compare with |
| 20–45 | One graph layer: search and connect | Add the upper layers only if time is left |
| 45–55 | Filter and delete | Walk through rejected items, but do not return them |
| 55–60 | Measure recall and visited items | Without this number nobody can trust the index |

| Operation | Cost | Why |
|---|---|---|
| Exact search | O(n × d) | `n` vectors with `d` numbers each |
| Graph search | O(visited × (d + links + log visited)) | One comparison for each visited vector, plus reading links and keeping the heaps. Visited is a small part of `n`. There is no guarantee, so measure it |
| Memory | O(n × (d + links)) | The vectors are normally the larger part |

---

## 6. Interviewer Follow-ups
1. **Why keep deleted nodes in the graph, and when do you rebuild?**
   Deleted nodes still connect other nodes, so removing them could cut paths and lower recall. They are skipped in results only. Rebuild when measured latency or recall gets worse as deleted nodes add up.
2. **A filter matches only 0.1% of items. Why is brute force over the matches better?**
   Of 1 million items, 0.1% is 1,000. Comparing 1,000 vectors is fast and exact. A graph search would walk mostly through items that do not match and might return too few.
3. **One lock serializes all searches. How would you allow parallel reads?**
   Let readers use an immutable copy of the graph and need no lock. New items go to a small separate segment that is searched as well, and a background job merges it and swaps the reference.
4. **How would you shard this over 20 machines?**
   Spread items by ID, send each query to all 20 machines, take the top k from each and merge. The slowest machine sets the latency, so add replicas. Grouping similar items on one machine lets you ask fewer machines, but it can miss results.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/01_vector_index/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class VectorIndex {
        <<interface>>
        +add(item_id, vector, metadata)
        +delete(item_id) bool
        +search(query, k, where) List
    }
    class ExactIndex {
        +add(item_id, vector, metadata)
        +delete(item_id) bool
        +search(query, k, where) List
    }
    class HNSWIndex {
        +add(item_id, vector, metadata)
        +delete(item_id) bool
        +search(query, k, where) List
    }
    class _Node {
        +str item_id
        +Vector vector
        +Metadata metadata
        +List neighbors
        +bool deleted
    }
    class SearchHit {
        +str item_id
        +float score
    }
    VectorIndex <|.. ExactIndex
    VectorIndex <|.. HNSWIndex
    HNSWIndex "1" *-- "many" _Node : layered graph
    VectorIndex ..> SearchHit : returns
```

### Filtered HNSW search
```mermaid
flowchart TD
    Q["search(query, k, where)"] --> N["normalize(query, dim) to unit length"]
    N --> Top["Upper layers: _beam() of width 1 finds one good entry point"]
    Top --> L0["Layer 0: _beam() as wide as ef_search or k, whichever is larger"]
    L0 --> Next{"Can an unvisited neighbor still improve the results?"}
    Next -->|yes| Skip{"Is it deleted, or does it fail where?"}
    Skip -->|yes| Hop["Walk through it, but do not return it"]
    Skip -->|no| Keep["Walk through it and keep it as a result"]
    Hop --> Next
    Keep --> Next
    Next -->|no| Out["Return the best k as SearchHit"]
```

**Say while drawing:** Both `ExactIndex` and `HNSWIndex` sit behind `VectorIndex` so recall is measured directly against brute force. Deleted `_Node` entries stay in the graph as tombstones so neighbor paths stay connected, and the `where` predicate filters output candidates without halting graph traversal.

