# Distributed Cache

## In one minute
A distributed cache spreads key-value data in memory over many servers. The design questions are: which server holds a key, what to remove when memory is full, and what happens when a server dies. This page is about **building** the cache; [caching patterns](../../01_fundamentals/03_caching_and_thundering_herd/README.md) are about **using** one.

**Picture it**: a cloakroom with several counters. The number on your ticket decides which counter has your coat, so nobody has to search. If one counter closes, only its coats should move, and not every coat in the building: that is what *consistent hashing* gives you.

**Where the picture stops**: A cloakroom may never throw away a coat. A cache may, and does when it is full, because the original is still in the database.

## How it works
**Finding the server**
- *Consistent hashing*: servers and keys sit on a ring, and a key belongs to the next server clockwise. **Virtual nodes** (many points per server) even out the load.
- *Fixed slots*: Redis Cluster has 16,384 slots, `slot = CRC16(key) mod 16384`. Moving slots is easy to control.

```mermaid
graph LR
    C[Client with slot map] --> A[(Node A: slots 0 to 5460)]
    C --> B[(Node B: slots 5461 to 10922)]
    C --> D[(Node C: slots 10923 to 16383)]
    A -.->|async copy| A2[(Replica of A)]
```

**Inside one server**: a hash map finds the entry, and a second structure tracks what to evict. Exact LRU uses a linked list. Redis samples a few keys and evicts the oldest of them, which is close enough and uses less memory.

**Expiry**: remove when someone reads an expired key, and also check random keys in the background.

**Sizing**: *200 GB of data, 64 GB servers used to 70%* → 200 ÷ 45 ≈ 5 servers, or 10 with one replica each.

Code: [LRU cache](../../../lld/04_machine_coding/04_lru_lfu_cache/README.md).

## Use cases
| Case | Why it fits |
|---|---|
| Database results shared by 100 app servers | One load serves all of them |
| Sessions | Any server can handle any user |
| Counters and leaderboards | Fast atomic operations |
| Computed pages or model features | Costly to compute, cheap to store |

## When not to use it
- **Data fits in each app's memory** and may be slightly old: in-process is faster.
- **The only copy of important data**: copying is usually asynchronous, so a crash can lose writes.
- **Very large values**: they block other requests. Use object storage.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Client knows the map | One network trip | Smarter clients that must refresh the map |
| Proxy in front | Simple clients | Extra trip, another system |
| Replicas | Quick recovery, more reads | Double memory; replicas can lag |

## What goes wrong
- **A server dies without a replica**: its keys all miss, and the database gets that load. Fix: replicas, and limits on database calls.
- **One hot key** cannot be split by adding servers. Fix: copy it to local memory for a few seconds.
- **Slow commands** such as `KEYS *` block a Redis server, because commands run one at a time. Fix: use `SCAN`.
- **Commands on several keys fail** in cluster mode when the keys are in different slots. Fix: hash tags, `{user42}:cart` and `{user42}:profile`.
- **Memory full with a no-eviction policy**: writes fail. Fix: choose the policy on purpose.

## Interview questions
1. **Why virtual nodes?** With one point each, servers get uneven parts of the ring, and a dead server's whole load falls on one neighbour.
2. **How do you add a server without a miss storm?** Move slots gradually, serving from the old place until each is copied.
3. **Redis or Memcached?** Memcached is a simple multi-threaded cache. Redis adds data types, copies, persistence and scripts.
4. **Can a write be lost in failover?** Yes, with asynchronous copying. Treat the cache as something you can rebuild.
5. **How do you implement LRU in O(1)?** A hash map to nodes of a doubly linked list. Move a node to the front when used; evict from the back.
6. **How do you choose the number of servers?** Take the larger of memory needed and requests per second needed, then add room for one failure.
