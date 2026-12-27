# System Design: Distributed Log (Kafka style)

## 1. Requirements & Scope
- **Functional**: producers append records to topics; many consumer groups read at their own pace and can re-read; records are kept for a set time.
- **Non-functional**: high throughput; low-millisecond latency; no loss of committed records while at least one in-sync replica survives; order within a partition; horizontal growth.
- **Out of scope**: per-message priority, delayed delivery, querying by content.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Input | *1M records/s × 1 KB* | 1 GB/s |
| Written with 3 copies | 1 GB/s × 3 | 3 GB/s across the cluster |
| 7 days kept | 1 GB/s × 604,800 s × 3 | ~1.8 PB |
| Brokers, by disk | 1.8 PB ÷ *20 TB usable* | ~90 |
| Partitions, by rate | 1 GB/s ÷ *10 MB/s per partition* | at least 100, *use 300* for growth |

**Reading the numbers**: retention, not throughput, sets the broker count here. Shorter retention or tiered storage (old segments in object storage) changes the answer a lot.

---

## 3. API Contracts & Data Schema
- `Produce(topic, partition, records, acks)` → base offset
- `Fetch(topic, partition, offset, max_bytes)` → records
- `CommitOffset(group, topic, partition, offset)`

```text
topic-orders/partition-7/
  00000000000000000000.log    records
  00000000000000000000.index  sparse offset -> byte position
  00000000000000512000.log    next segment
record: offset, timestamp, key, value, headers
```

---

## 4. High-Level System Architecture
```mermaid
graph LR
    P[Producers] --> L[Partition leader, broker 1]
    L --> F1[Follower, broker 2]
    L --> F2[Follower, broker 3]
    Ctl[Controller quorum: KRaft] -.-> L
    Ctl -.-> F1
    L --> G1[Consumer group A]
    L --> G2[Consumer group B]
```
Cluster metadata and leader changes are handled by a Raft-based controller quorum (KRaft). ZooKeeper was removed in Kafka 4.0.

### Key flow
```mermaid
sequenceDiagram
    actor P as Producer
    participant L as Partition leader
    participant F1 as Follower 1 (ISR)
    participant F2 as Follower 2 (ISR)
    P->>L: produce batch (acks=all, PID + seq)
    Note over L: append to local log segment
    par replicate in parallel
        L->>F1: fetch / append up to offset N
        L->>F2: fetch / append up to offset N
    end
    alt ISR replicas ack (>= min.insync.replicas)
        F1-->>L: ack offset N
        F2-->>L: ack offset N
        Note over L: advance high watermark to N
        L-->>P: ack committed (offset N)
    else follower falls behind or times out
        F2--xL: timeout (KRaft removes F2 from ISR)
        alt remaining ISR >= min.insync.replicas
            L-->>P: ack committed on surviving ISR
        else ISR < min.insync.replicas
            L--xP: NotEnoughReplicasError (producer retries with same PID + seq)
        end
    end
```

**Say while drawing:** Consumers only read up to the high watermark, so a write with `acks=all` is only visible and acknowledged after every in-sync replica has it.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Why it is fast
Records are only appended, so disk writes are sequential. Recent data is served from the operating system's page cache. Records travel in compressed batches. Without TLS the broker can send file data to the network with `sendfile`, avoiding copies through the application.

To find offset N: pick the segment by file name, search the sparse index for the nearest earlier position, then scan forward. Deleting old data means deleting whole segments.

### Replication and what "committed" means
Followers fetch from the leader. The **in-sync replicas (ISR)** are those keeping up. A record is committed when all ISR have it; consumers only see committed records (up to the *high watermark*).
| Setting | Meaning |
| :--- | :--- |
| `acks=0` / `acks=1` | Do not wait / wait for the leader only; data can be lost |
| `acks=all` | Wait for all in-sync replicas |
| `min.insync.replicas=2` | With `acks=all`, refuse writes if fewer than 2 are in sync |

With 3 copies and the minimum at 2, one broker can fail and writes continue. **Unclean leader election** (choosing an out-of-sync replica) restores availability but loses data; keep it off when data matters.

### Duplicates and transactions
A producer retry can write twice. The **idempotent producer** adds a producer id and sequence number so the broker drops repeats. **Transactions** write to several partitions and commit offsets together, giving exactly-once processing *within Kafka*. Effects in other systems still need idempotent writes.

### Consumer groups
Each partition has one owner per group. When members change, partitions are reassigned; cooperative rebalancing moves only what must move. Slow processing can make a consumer look dead, so keep the work per poll small.

### Retention and compaction
Delete by time or size, or **compact**: keep at least the latest record per key, which suits "current state" topics. A record with a null value marks a deletion.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Leader broker dies | Controller elects an in-sync follower; clients refresh metadata |
| Follower falls behind | Removed from ISR; rejoins after catching up |
| Hot partition | Better key, or split that key if order allows |
| Consumer lag near retention | Alert early; add consumers or speed them up |
| Disk filling | Shorten retention, move old data to tiered storage, add brokers |

---

## 6. Interview Checklist
- [ ] Order guaranteed per partition only
- [ ] acks, ISR and min.insync.replicas explained together
- [ ] Offsets and replay explained
- [ ] Delivery guarantee stated honestly
- [ ] Partition count justified
