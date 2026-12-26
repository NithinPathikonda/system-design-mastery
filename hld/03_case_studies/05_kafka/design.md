# System Design Architecture: Design Distributed Append-Only Log (Kafka-lite)

## 1. Requirements & Scope
- **Functional Requirements**: Core user workflows and contracts.
- **Non-Functional Requirements**: High availability, P99 latency goals, consistency trade-offs.

---

## 2. Scale & Back-of-the-Envelope Estimation
- **THROUGHPUT**: Millions of events/sec per cluster, multi-gigabyte/sec write & read throughput
- **LATENCY**: *Low-millisecond* produce latency; batching raises throughput but adds a little waiting time
- **DURABILITY**: No loss of committed records while at least one in-sync replica survives

---

## 3. API Contracts & Data Schema
### API Endpoints
- `Produce(topic, partition, key, value, acks=-1)`
- `Fetch(topic, partition, offset, max_bytes)`
- `OffsetCommit(group_id, topic, partition, offset)`

### Data Schema
```sql
Log Segment on Disk:
- {topic}-{partition}/0000000000.log (Binary records appended)
- {topic}-{partition}/0000000000.index (Sparse index: Offset -> Physical Byte Position)
- {topic}-{partition}/0000000000.timeindex (Timestamp -> Offset)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Producer[Event Producers] -->|Batch Produce| Leader[Partition Leader Broker]
    Leader -->|Sequential Append| PageCache[OS Page Cache]
    Leader -->|Replication Fetch| Follower1[Follower Broker 1]
    Leader -->|Replication Fetch| Follower2[Follower Broker 2]

    Consumer[Consumer Group] -->|Zero-Copy Fetch| Leader
```

---

## 5. SDE-III Deep Dives & Bottlenecks
### **Sequential Disk I/O & Page Cache**: Kafka relies on OS page cache and linear disk appending. Sequential disk writes are far faster than random ones because the disk does not have to seek. They are still slower than RAM; most reads of recent data are fast because they come from the page cache.

### **Zero-Copy Read via `sendfile()`**: Traditional servers read from disk to OS cache, copy to user-space buffer, then write to socket buffer. Kafka issues Linux `sendfile()` system call, streaming bytes directly from OS Page Cache to NIC (Network Card) with zero CPU buffer copies.

### **Partitioning & In-Sync Replicas (ISR)**: Producers write to Partition Leader. Followers fetch log entries. When Leader crashes, the Controller promotes an in-sync follower. **Committed** records (those copied to every in-sync replica) survive. Records that were not yet committed can be lost, so producers that need durability use `acks=all` with `min.insync.replicas=2` or more.

---

## 6. Interview Checklist
- [ ] Explained tradeoffs between SQL vs NoSQL for this specific data access pattern
- [ ] Addressed single points of failure (SPOF) with redundancy
- [ ] Solved caching stampede / hot partition challenges
- [ ] Defined metric observability and disaster recovery plan
