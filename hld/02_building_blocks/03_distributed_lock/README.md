# Distributed Lock

## In one minute
A distributed lock lets one worker at a time do something across many servers. Because a worker can crash, the lock must **expire**. Because it expires, a slow worker may still believe it holds the lock. So first ask why you need it:
- **Efficiency** (avoid doing work twice): a simple Redis lock is fine.
- **Correctness** (twice causes damage): the *storage* must also check, with a **fencing token** or a unique constraint.

**Picture it**: a meeting room key that you may keep for 30 minutes. After that, the desk gives a new key to the next person. You fell asleep inside, wake up, and go on writing on the whiteboard over their work. The desk is the lock service, your nap is a long pause of the program, and the whiteboard is the storage. The cure is a number on each key that always goes up, and a whiteboard that refuses any number lower than the highest it has seen (*fencing token*).

**Where the picture stops**: You would notice another person in the room. A program that wakes up notices nothing, which is why the storage has to check.

## How it works
**Take the lock in one command**: `SET lock:report <random id> NX PX 30000`. `NX` means only if free; `PX` sets the expiry in milliseconds.

**Release only your own lock.** A plain `DEL` could remove someone else's.
```lua
-- KEYS[1]=lock  ARGV[1]=my random id
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
```

**Why expiry alone is unsafe, and how fencing helps**
```mermaid
sequenceDiagram
    participant A as Worker A
    participant L as Lock service
    participant B as Worker B
    participant S as Storage
    A->>L: lock
    L-->>A: OK, token 33
    Note over A: long pause, lock expires
    B->>L: lock
    L-->>B: OK, token 34
    B->>S: write with token 34
    S-->>B: accepted
    A->>S: write with token 33
    S-->>A: rejected, 33 is older than 34
```

| Tool | Notes |
|---|---|
| Redis, one primary | Fast. After failover two workers may hold the lock |
| Redlock | Majority of independent Redis servers. [Its safety is disputed](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html) because it relies on timing |
| ZooKeeper, etcd | Built on consensus; give increasing numbers usable as fencing tokens |
| Your SQL database | Row lock or advisory lock. Often enough, with nothing new to run |

## Use cases
| Case | Choice | Why |
|---|---|---|
| Only one server refreshes a cache entry | Redis lock | A rare double refresh is harmless |
| Nightly job on 10 servers | Database row or etcd lease | Also make the job safe to repeat |
| Seat held for 10 minutes | A database row with `held_until` | Business data, not a technical lock |
| One writer per partition | Leader election with fencing | Two writers would corrupt data |

## When not to use it
- **One conditional update does it**: `UPDATE seats SET owner = ? WHERE id = ? AND owner IS NULL`.
- **A queue partitioned by key** already gives one worker per key.
- **Long human steps**: use a status and an expiry time in the database.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Short expiry | Quick recovery after a crash | May expire during slow work |
| Renewing in the background | Suits long work | A stuck worker may renew forever |
| Consensus-based lock | Stronger safety | Slower, more to operate |

## What goes wrong
- **Expiry set in a second command**: a crash in between leaves the lock forever. Fix: a single `SET ... NX PX`.
- **Work takes longer than the lock**. Fix: renew it, and check tokens at the storage.
- **All waiters retry together** on release. Fix: random delay, or a queue such as ZooKeeper's ordered nodes.
- **One lock for everything**: no parallel work. Fix: lock per item.

## Interview questions
1. **Why a random id in the value?** So a worker whose lock expired cannot delete the next owner's lock.
2. **Does renewing remove the need for fencing?** No. The worker can pause just before writing, after its last renewal.
3. **What if the storage cannot check tokens?** Make the action idempotent, or use a unique constraint. Otherwise accept a small risk and say so.
4. **How do you prevent two people booking one seat?** A conditional update or unique constraint in the database. A Redis lock can reduce contention but is not the guarantee.
5. **Redlock or etcd?** For correctness, a consensus system with fencing. For efficiency, one Redis is simpler than Redlock.
6. **How do you avoid deadlock with two locks?** Always take them in the same order, and rely on expiry as the last resort.
