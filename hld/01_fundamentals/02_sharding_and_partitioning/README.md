# Sharding and Partitioning

## In one minute
Sharding splits one large dataset across many servers, so each holds a part. It is how you scale **writes and storage** beyond one machine. The most important decision is the **shard key**: it decides whether load is even and whether common queries touch one shard or all of them.

*Partitioning* means splitting data, even inside one server. *Sharding* means the parts live on different servers.

**Picture it**: a library that has outgrown its building and now uses ten, sorted by the author's name. If you know the author, you visit one building. If you want every book about cooking, you visit all ten. If one author is a sensation, that building is crowded while the others are empty. The building is a shard, and the author's name is the shard key.

**Where the picture stops**: A library can close for a week to move its books. A database must move data to a new shard while people keep reading and writing it.

## How it works
| Strategy | How a key finds its shard | Strength | Weakness |
|---|---|---|---|
| Range | `A–F` → shard 1 | Range scans are cheap | New data piles up on the last shard if the key is time |
| Hash | `hash(key)` | Even spread | Range scans touch every shard |
| Directory | A lookup table | Move any key anywhere | The table must be fast and highly available |

**Avoid `hash(key) % number_of_servers`.** Going from 4 to 5 servers moves about 80% of keys. Two better ways:
- **Fixed logical partitions**: create many up front, such as 1,024, and map partitions to servers. Growing means moving whole partitions.
- **Consistent hashing**: adding a server to `N` moves only about `1/(N+1)` of the keys.

```mermaid
graph LR
    App[Service] --> R[Router: hash user_id to partition]
    R --> M[(Partition map)]
    R --> S1[(Shard 1: p0 to p341)]
    R --> S2[(Shard 2: p342 to p682)]
    R --> S3[(Shard 3: p683 to p1023)]
```

**Choosing a key**: it should have many values, spread load evenly, and appear in your most common queries.

**Moving data without downtime**: copy a snapshot → stream new changes → compare both sides → switch reads → switch writes → keep the old copy for rollback.

## Use cases
| System | Shard key | Why |
|---|---|---|
| Chat messages | `conversation_id` | Opening a chat reads one shard, in order |
| Orders for shoppers | `user_id` | "My orders" is one shard. Sellers need a second view |
| B2B software | `tenant_id` | Isolation, and most queries belong to one tenant |
| Metrics | `(series_id, time bucket)` | Spreads writes and limits partition size |

## When not to use it
- One server still copes. First try indexes, caching, read replicas, archiving old rows, and a bigger machine.
- The bottleneck is **reads**: replicas or caching are simpler.
- You need many joins and transactions across all data. Consider a distributed SQL database, which shards for you.

## Trade-offs
| You gain | You give up |
|---|---|
| Write and storage capacity | Simple joins and unique constraints across shards |
| A failure affects only some users | More servers to operate, back up and upgrade |
| Smaller indexes | Cheap transactions between shards |

## What goes wrong
- **Hot key**: one celebrity gets most of the traffic. Fix: cache it, or split it into `key#0..key#15` and combine on read. Split only hot keys, because reads get more expensive.
- **Hot shard from time-ordered keys**: all new rows go to the last range. Fix: put a well-spread field first.
- **Queries that touch every shard**: the slowest shard sets the latency. Fix: keep a second copy of the data keyed for that query.
- **Large tenant** outgrows a shard. Fix: give it its own shard through the directory.

## Interview questions
1. **How do you pick a shard key?** List the top queries, choose a field found in most of them, then check for even spread and hot values.
2. **Orders are sharded by user. How does a seller see their orders?** Publish order events and build a second table keyed by seller. It is slightly behind, which is fine for a dashboard.
3. **How do you keep an email unique across shards?** Use a separate table sharded by email and reserve the email there first. The user row can then live on its own shard.
4. **Why more logical partitions than servers?** You can rebalance by moving partitions without changing how keys map to them.
5. **How do you support a transaction across two shards?** Avoid it through key design. If unavoidable, use a saga, or two-phase commit when you truly need atomicity.
6. **What is the difference between a local and a global secondary index?** A local one sits with its shard: cheap to write, but a search asks all shards. A global one is sharded by the indexed value: cheap to read, but a write touches another shard.
