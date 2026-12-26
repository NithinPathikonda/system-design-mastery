# Classic Concurrency Problems

## 1. In one minute
SDE-III concurrency interviews test whether you can combine basic primitives (`Lock`, `Semaphore`, `Barrier`, `Event`) into deadlock-free, leak-free coordination under contention. This guide walks through four canonical problems you will recognize across both interviews and real production services: **Dining Philosophers** (resource ordering), **H2O Molecule Barrier** (group synchronization), **Token Bucket Rate Limiter** (atomic quota enforcement), and **Single-Flight Request Coalescing** (preventing cache stampedes).

---

## 2. How it works
All four implementations live in [demo.py](./demo.py):
1. **Dining Philosophers (Edsger Dijkstra, 1965)**: `N` philosophers sit around `N` forks. Picking up left-then-right deadlocks if everyone grabs their left fork simultaneously. Acquiring `min(left, right)` first breaks **Circular Wait** so all 5 philosophers complete 30 meals each with zero deadlocks and verified fork mutual exclusion.
2. **H2O Molecule Barrier**: `Semaphore(2)` caps Hydrogen arrivals and `Semaphore(1)` caps Oxygen arrivals per wave; a cyclic `threading.Barrier(3, action=_commit_molecule)` waits until 2 H and 1 O arrive, runs `_commit_molecule()` on **exactly one thread before releasing the wave**, and then lets each thread release its semaphore in `finally`.
3. **Multi-Tenant Token Bucket Rate Limiter**: Stores `(available_tokens, last_ts)` per `tenant_id` under `_lock`, lazily refilling `elapsed * refill_per_sec` capped at `capacity` using an injectable `time.monotonic` clock. Under 50 simultaneous threads behind a `Barrier`, strictly `capacity` requests succeed and unrelated tenants remain isolated.
4. **Single-Flight Request Coalescer**: Stores `_in_flight[key] = _InFlightCall(done=Event())` under `_lock`. The first thread (leader) releases `_lock`, runs `loader()`, records `value` or `error`, removes the key from `_in_flight`, and sets `done`. All concurrent followers for the same key wait on `done.wait()` outside `_lock`—so unrelated keys (`"cold-key"`) never block!

```mermaid
flowchart LR
    subgraph SF["Single-Flight Request Coalescer"]
        T1["15 Threads ('hot-key')"] --> Lock[Check _in_flight under Lock]
        Lock -->|1st thread = Leader| Load["loader() outside Lock"]
        Lock -->|14 Followers| Wait["flight.done.wait() outside Lock"]
        Load -->|"set value/error + done.set()"| Wait
    end
```

Run the reference demo:
```bash
python3 lld/03_concurrency/06_classic_problems/demo.py
```

---

## 3. Use cases
1. **Dining Philosophers → Multi-resource locking in databases & ledgers**: Locking two bank accounts (`transfer(a, b)`) or multiple inventory SKUs in one checkout order in canonical sorted ID order to eliminate deadlocks.
2. **H2O Barrier → Phased parallel computation & distributed gang steps**: Synchronizing `K` workers at the end of each training epoch or map/reduce superstep (`threading.Barrier`) before starting the next phase.
3. **Token Bucket → API gateway & LLM tenant throttling**: Allowing short traffic bursts up to `capacity` while enforcing a steady long-term `refill_per_sec` average per tenant or API key.
4. **Single-Flight → Cache stampede (thundering herd) protection**: When a hot cache entry expires under 10,000 QPS, coalescing concurrent misses on the same key into **1** upstream database or LLM call instead of 10,000 identical misses crashing the database (famous from Go's `golang.org/x/sync/singleflight` and groupcache).

---

## 4. When not to use it
- **Token Bucket in memory across multiple web server replicas**: An in-process `TokenBucketRateLimiter` only tracks calls hitting *one* process; across 20 stateless pods, use Redis (with an atomic Lua script) or an API gateway / Envoy rate-limit service.
- **Single-Flight for non-idempotent mutations or user-private data without scoping the key**: Never coalesce `POST /charge` calls or share a single-flight key across different tenants/users without putting `(tenant_id, user_id, resource_key)` in the coalescing key!
- **Busy-waiting or ad-hoc `time.sleep` loops instead of `Barrier`/`Semaphore`/`Condition`**: Polling loops burn CPU and cause flaky tests under load.

---

## 5. Trade-offs

| Problem | Chosen Mechanism | Alternative | Trade-off |
| :--- | :--- | :--- | :--- |
| Dining Philosophers | Global fork ID ordering | Waiter `Semaphore(N - 1)` | Ordering needs no extra central lock; Waiter limits max simultaneous diners to `N - 1` |
| H2O Barrier | `Semaphore(2)` + `Semaphore(1)` + `Barrier(3)` | Single `Condition` with manual counters | Semaphores + `Barrier` are cleaner & less bug-prone; manual `Condition` handles custom abort/reset policies more flexibly |
| Rate Limiter | Lazy Token Bucket (O(1) memory/tenant) | Sliding-window log (`deque` of timestamps) | Token Bucket uses O(1) memory and allows controlled bursts; sliding-window log is exact per window but uses O(requests) memory |
| Stampede Protection | Single-Flight (`_in_flight` + per-key `Event`) | Holding global cache lock during DB read | Single-Flight never blocks unrelated keys; slightly more bookkeeping and must handle leader exceptions carefully |

---

## 6. What goes wrong
1. **Single-Flight leader crashes without calling `done.set()`**: If `loader()` raises an exception and `done.set()` is not inside `finally`, all 14 follower threads hang **forever** waiting on `flight.done.wait()`!
   - *Fix*: Store `flight.error = exc` in `except BaseException`, remove the key from `_in_flight`, and unconditionally call `flight.done.set()` in `finally`.
2. **Naive H2O barrier releasing semaphores before committing the molecule**: Releasing `h_sem` while the wave is still writing into `_current_wave` lets the next wave's H atoms mix with the current wave.
   - *Fix*: Commit `_current_wave` inside `Barrier(3, action=_commit_molecule)` (guaranteed to run on one thread before *any* thread exits `barrier.wait()`), and release semaphores only after `barrier.wait()` returns.
3. **Token Bucket using wall-clock `time.time()` instead of `time.monotonic()`**: An NTP clock adjustment moving `time.time()` backward makes `elapsed` negative (draining tokens!) or moving forward refills an unearned burst.
   - *Fix*: Always use `time.monotonic()` and clamp `elapsed = max(0.0, now - last_ts)`.
4. **Unbounded tenant map growth in `TokenBucketRateLimiter`**: Storing a dict entry forever for every unique IP or ephemeral tenant eventually leaks memory.
   - *Fix*: In long-running servers, store buckets in a bounded LRU or sweep idle buckets whose tokens have already refilled to `capacity`.

---

## 7. Interview questions

1. **In Dining Philosophers, compare the Resource Ordering solution vs. the Arbitrator (`Semaphore(N - 1)`) solution.**
   - *Answer*: **Resource Ordering** breaks *Circular Wait* by having philosopher `N - 1` pick up fork `0` before fork `N - 1` (lowest ID first)—requiring zero extra locks and allowing maximum concurrency (`floor(N / 2)` simultaneous diners). The **Waiter / `Semaphore(N - 1)`** breaks *Hold-and-Wait* / circular saturation by ensuring at most `N - 1` philosophers reach for forks at once so at least one philosopher always gets both forks.
   - *Follow-up*: Does Resource Ordering guarantee **starvation freedom**? It prevents **deadlock**, but under adversarial OS scheduling a philosopher could theoretically be starved by faster neighbors; strict starvation freedom requires FIFO/fair locks or a turn-taking queue.

2. **In `SingleFlight`, what happens if the leader thread cancels or times out while 10 followers are still waiting for the result?**
   - *Answer*: If a single caller's cancellation aborts the shared `loader()`, the other 10 healthy callers fail needlessly! In production systems (like Go's `singleflight` or `Cache` request coalescing), either detach the leader fetch with its own backend timeout (so one impatient follower timing out simply stops waiting without aborting the leader), or cancel the leader only when *all* waiters have left.
   - *Follow-up*: What if `loader()` succeeds for `"hot-key"`, and immediately after `done.set()` a new caller arrives? Because the leader removes `"hot-key"` from `_in_flight` in `finally`, the new caller starts a fresh load—unless Single-Flight is paired with a short-TTL cache that stores the result *before* popping `_in_flight`!

3. **Compare Token Bucket vs. Leaky Bucket vs. Fixed Window Counter rate limiters.**
   - *Answer*: **Fixed Window** (`count` per minute) is simple but allows **2× burst** right across a minute boundary (`00:59` + `01:00`). **Token Bucket** refills continuously up to `capacity`, smoothing boundary spikes while deliberately permitting controlled bursts up to `capacity`. **Leaky Bucket** drains at a strict constant output rate (smoothing traffic completely, no output bursts).
   - *Follow-up*: Why did `TokenBucketRateLimiter.allow()` check `if tokens > self._capacity: return False`? Without that check, a request asking for 15 tokens on a `capacity=10` bucket could never succeed, and if someone built a blocking `acquire(15)` it would wait forever!

4. **In `H2OBarrier`, what happens if `orphan_h2o.hydrogen(timeout=0.03)` times out because no Oxygen thread ever arrives?**
   - *Answer*: `threading.Barrier.wait(timeout=0.03)` puts the barrier into a **broken** state and raises `threading.BrokenBarrierError` to all waiting threads (preventing permanent hangs). In `finally`, `_h_sem.release()` ensures the semaphore permit is never leaked. To reuse a broken `threading.Barrier`, the caller must explicitly call `barrier.reset()`.
   - *Follow-up*: Why is `threading.Barrier(3, action=...)` strictly safer than having all 3 threads race to append to `_molecules` after `wait()`? Because Python's `Barrier` guarantees `action` runs exactly once on a single thread *while the other two threads are still held at the barrier*, eliminating race windows between wave N and wave N+1.

5. **Why does `TokenBucketRateLimiter` use lazy refill math on `allow()` instead of a background timer thread adding tokens every 200 ms?**
   - *Answer*: A background timer thread waking up to refill 100,000 tenant buckets wastes CPU even when tenants are idle, drifts under thread-scheduling jitter, and creates unnecessary lock contention. Lazy refill (`avail = min(capacity, avail + elapsed * refill_per_sec)`) is O(1), exact to floating-point/monotonic precision, and costs **zero CPU** for idle tenants.
   - *Follow-up*: How would you implement that exact lazy Token Bucket atomically in Redis across 20 app servers? Store `(tokens, last_ts)` in a Redis hash and run the read-refill-deduct-write inside a single Redis **Lua script** (using Redis server time `TIME` so clock skew across app servers never corrupts refills).
