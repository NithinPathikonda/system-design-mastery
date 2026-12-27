# System Design: Distributed Log (Kafka style)

## The idea
- **Hard part**: letting many independent readers use the same stream at their own speed, at 1M records per second, without losing any.
- **Picture it**: a diary that only grows at the end. Every reader has their own bookmark, and reading does not remove a page. When one diary is too slow, use several, but then the order is only certain inside one diary.
- **Key idea**: an *append-only log* split into *partitions*. Each partition is copied to several brokers, and each consumer group stores only an *offset*, which is its bookmark.
- **Why the simple way fails**: a classic queue that marks every message as done must do that for each reader. With *5 groups* and 1M records per second, that is 5M marks per second. With offsets, 5 groups on 300 partitions have only 1,500 bookmarks to move. And a deleted message cannot be read again.
- **Remember**: "It is a log, not a queue: append at the end, copy it, and let each group keep its own bookmark."

---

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
    participant F1 as Follower 1
    participant F2 as Follower 2
    P->>L: Produce(acks=all, producer id + sequence)
    alt fewer in-sync replicas than min.insync.replicas
        L--xP: not enough replicas, producer retries later
    else enough in-sync replicas
        Note over L: append to the local log
        F1->>L: Fetch(next offset)
        L-->>F1: records up to N
        F2->>L: Fetch(next offset)
        L-->>F2: records up to N
        opt Follower 2 falls behind
            Note over L,F2: remove it from the ISR and stop waiting for it
        end
        Note over L: every in-sync replica has N, so the high watermark moves past N
        L-->>P: base offset (committed)
    end
    Note over P,F1: no answer: resend with the same sequence, the broker drops the repeat
```

**Say while drawing:** Followers pull from the leader. With `acks=all` the producer hears back only after every in-sync replica has the record, and consumers read only up to the high watermark.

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
