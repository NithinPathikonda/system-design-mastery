# System Design: Distributed Key-Value Store (Dynamo / Cassandra Style)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a horizontally scalable, fault-tolerant key-value store supporting `get(k)`, `put(k, v)`, and `delete(k)` across 100 TB of data with tunable consistency."

## Try it first (45 min)
1. How do consistent hashing and virtual nodes keep data balanced when nodes join or fail?
2. Does `R + W > N` guarantee linearizability? Why or why not?
3. How do hinted handoff, read repair, and Merkle-tree anti-entropy work together?
4. Why does an LSM-tree storage engine need tombstones and compaction for deletes?

Then compare with [design.md](./design.md).
