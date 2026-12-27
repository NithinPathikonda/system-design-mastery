# System Design: Distributed Key-Value Store (Dynamo / Cassandra Style)

## The idea
- **Hard part**: storing 100 TB of keys and answering in under 15 ms, even when a machine or a whole rack fails.
- **Picture it**: three photo albums in the houses of three relatives. Every new photo goes to all three, and it is safe when two have confirmed it. To see the newest one, you call two houses. At least one of them has it.
- **Key idea**: *consistent hashing* puts each key on 3 machines in different racks. Writes wait for 2 and reads ask 2 (`W = 2`, `R = 2`), so they always share one. *Version vectors* find changes that happened together, and an *LSM-tree* makes writes fast.
- **Why the simple way fails**: choose the machine with `hash(key) % 50`. When machine 51 joins, 50/51 of the keys must move, about 98 TB instead of about 2 TB. And if you wait for all 3 replicas, one restarting machine blocks every key it holds, about 3 in 50.
- **Remember**: "Consistent hashing over racks, and `R + W > N`, so reads meet the newest write. But a quorum alone is not linearizable."

---

## 1. Requirements & Scope
- **Functional**: `get(key)`, `put(key, value, context?)`, `delete(key, context?)`; keys up to *256 B*, values up to *100 KB*; tunable per-request consistency (`ONE`, `QUORUM`, `ALL`).
- **Non-functional**: P99 < 15 ms for single-key quorum reads/writes within one region; high availability under node/rack failures; horizontal scaling without cluster downtime; durable writes survive sudden power loss.
- **Out of scope**: multi-key ACID transactions, secondary SQL joins, full-text search.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Logical dataset | *100 TB* (average *1 KB* per item → ~100B keys) | 100 TB logical |
| Replicated storage | 100 TB × *N = 3 replicas* × *1.5×* compaction/headroom | ~450 TB disk |
| Node count | 450 TB ÷ *10 TB NVMe per node* | 45 nodes (*provision 50* for failure margin) |
| Client throughput | *100,000 reads/s + 50,000 writes/s* | 150,000 client ops/s |
| Internal replica ops | `100k × 2 (R=2)` + `50k × 3 (all N replicas written)` | 350,000 replica ops/s (~7,000/s per node) |
| Replica network I/O | `(200k + 150k) × 1 KB` | ~350 MB/s cluster (~7 MB/s per node) |

**Reading the numbers**: disk capacity and tail latency during compaction/node-rebuild drive node count, not raw CPU or NIC bandwidth per node.

---

## 3. API Contracts & Data Schema
- `GET /v1/kv/{key}?consistency=QUORUM` → `200 {value, version_vector}` (or `200 {siblings[]}` if concurrent conflict exists) / `404`
- `PUT /v1/kv/{key}?consistency=QUORUM` `{value, context_vector}` → `200 {version_vector}`
- `DELETE /v1/kv/{key}?consistency=QUORUM` `{context_vector}` → `204` (writes a versioned tombstone)

```text
-- On-disk per-node LSM-Tree record
WAL entry:     (lsn, key_len, val_len, key, value_or_tombstone, version_vector, crc32)
Memtable:      in-memory sorted map (Red-Black / SkipList) flushed to immutable SSTables
SSTable:       sorted data blocks + sparse key index + Bloom filter (bits/key ~ 10 for ~1% FP)
Ring metadata: gossip-replicated map[vnode_token -> (node_id, rack_id, status)]
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Client[Client SDK] --> Coord[Coordinator Node: any healthy node]
    Coord -->|Consistent Hash Ring| R1[Replica 1 - Rack A]
    Coord -->|Consistent Hash Ring| R2[Replica 2 - Rack B]
    Coord -->|Consistent Hash Ring| R3[Replica 3 - Rack C]
    R1 <-->|Gossip: membership & ring| R2
    R2 <-->|Gossip: membership & ring| R3
    R1 <-->|Merkle Tree Anti-Entropy| R3
    subgraph Storage Engine per Node
        W[Append-Only WAL] --> M[Memtable] --> SS[Immutable SSTables + Bloom Filter]
    end
```

### Key flow
```mermaid
sequenceDiagram
    actor C as Client SDK
    participant Coord as Coordinator Node
    participant R1 as Replica 1 (Rack A)
    participant R2 as Replica 2 (Rack B)
    participant R3 as Replica 3 (Rack C)
    C->>Coord: PUT /v1/kv/{key} (value, context_vector), QUORUM
    Note over Coord: hash key -> preference list [R1, R2, R3] across racks
    par replicate to N=3 nodes
        Coord->>R1: write to WAL + memtable
        Coord->>R2: write to WAL + memtable
        Coord->>R3: write to WAL + memtable
    end
    alt at least W=2 replicas ack
        R1-->>Coord: ack
        R2-->>Coord: ack
        R3--xCoord: no answer (a hint or Merkle repair catches it up)
        Coord-->>C: 200 (version_vector)
    else fewer than W=2 ack before timeout
        R1-->>Coord: ack
        R2--xCoord: timeout
        R3--xCoord: timeout
        Coord--xC: error, outcome unknown
        Note over C,R1: R1 kept the write, so a later read may still return it
    end
```

**Say while drawing:** With `N=3, W=2, R=2`, a single replica or rack failure still meets quorum, while an error after a write timeout means "unknown", not "failed": one replica may have kept the value, and read repair can spread it.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Consistent hashing with virtual nodes & rack awareness
Hash keys onto a 64-bit token ring (e.g., Murmur3). Assign each physical node *128–256 virtual nodes (vnodes)* spread around the ring so data and load stay uniform even with heterogeneous hardware, and when a node fails its load splits evenly across all surviving nodes rather than overwhelming one neighbor. To survive rack outages, the preference list walks clockwise and selects the first `N = 3` **distinct racks** (skipping additional vnodes on already-chosen nodes/racks).

### Tunable quorum (`R + W > N`) and why quorum alone is not linearizable
The coordinator sends writes to all `N` replicas and succeeds once `W` acknowledge; reads query `R` replicas and return the newest version.
- `W = 2, R = 2, N = 3` guarantees the read and write quorums overlap in at least 1 replica (`2 + 2 > 3`).
- **Critical SDE-III caveat**: `R + W > N` alone does **not** guarantee linearizability! If a write succeeds on only 1 of 3 replicas (failing to reach `W = 2` and returning an error to the client), a subsequent read hitting that 1 replica sees the new value while a later read hitting the other 2 sees the old value (non-monotonic reads) unless read-repair writes back the winning value *before* returning to the client (as in ABD quorum consensus). For strict linearizable compare-and-set, use single-partition Paxos/Raft (e.g., Cassandra LWT or etcd/Spanner).

### Conflict resolution: Vector Clocks vs. LWW
In leaderless replication, concurrent writes to the same key on different replicas can diverge:
- **Version vectors / vector clocks** track `(coordinator_node, counter)` pairs to distinguish causal updates (`v2` supersedes `v1`) from true concurrent conflicts (siblings returned to the client or merged via CRDTs like a shopping-cart OR-Set).
- **Last-Write-Wins (LWW)** picks the highest wall-clock timestamp—simpler and avoids siblings, but silently drops concurrent writes under NTP clock skew. Choose LWW only when rare lost updates are acceptable; use vector clocks or Paxos/Raft when losing an update is unacceptable.

### Handling failures: Gossip, Hinted Handoff, Read Repair, and Merkle Trees
- **Failure detection**: nodes exchange membership and heartbeat counters via **Gossip** (using a phi-accrual detector to adapt to network jitter rather than a fixed timeout).
- **Temporary outage (sloppy quorum + hinted handoff)**: if a home replica is unreachable and availability is prioritized, a standby node stores the write with a hint header and replays it once the home node recovers (note: sloppy quorum weakens `R + W > N` overlap until hints replay).
- **Permanent drift (anti-entropy)**: background jobs compare **Merkle trees** (hash trees over key-range buckets) between replicas; only mismatched subtrees are streamed, minimizing network sync traffic.
- **Read repair**: when a quorum read spots a stale replica, the coordinator asynchronously (or synchronously for stronger consistency) pushes the newest version back to the lagging replica.

### Local storage engine: LSM-Tree, Bloom filters, and tombstones
Writes append sequentially to a **WAL** (fsynced per batch/policy) and insert into an in-memory **Memtable**. When full, the Memtable flushes into an immutable sorted **SSTable**. Reads check the Memtable, then SSTables newest-to-oldest, using per-SSTable **Bloom filters** to skip SSTables that definitely do not contain the key. Because SSTables are immutable, `delete(key)` writes a **tombstone** marker; compaction later drops tombstones only after a grace period (`gc_grace_seconds`, e.g., *10 days*) longer than max node-repair time so a long-down node cannot resurrect deleted keys ("zombie deletes").

### Failure modes
| Failure | Response |
| :--- | :--- |
| Single replica crashes or restarts | Remaining 2 replicas still satisfy `W=2, R=2`; hinted handoff / Merkle anti-entropy catches up the recovered node |
| Entire rack loses power | Rack-aware preference list ensures 2 replicas live in other racks, preserving quorum |
| Long-down node rejoins after `gc_grace_seconds` | Do NOT blindly rejoin with stale data (risks zombie deletes); wipe and bootstrap fresh from live replicas |
| Write amplification / compaction storm | Throttle background compaction I/O, use tiered/leveled compaction suited to workload, and reserve *50%* disk headroom |
| Hot key overwhelms one replica set | Detect hot keys via coordinator metrics; add read-through cache with short TTL or key-salting for read-heavy hot keys |

---

## 6. Interview Checklist
- [ ] Storage, replication, compaction headroom, and per-node replica op arithmetic shown
- [ ] Consistent hashing + vnodes + rack-aware replica placement
- [ ] `R + W > N` overlap explained, including why naive quorum is not linearizable
- [ ] Vector clocks vs. LWW trade-offs clearly contrasted
- [ ] Gossip, hinted handoff, read repair, and Merkle-tree anti-entropy roles separated
- [ ] LSM-tree WAL/Memtable/SSTable/Bloom filter + tombstone GC grace period explained
