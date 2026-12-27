# Producer-Consumer with Condition Variables

## 1. In one minute
The Producer-Consumer pattern puts a **bounded queue** between threads that generate work (producers) and threads that process it (consumers). When the queue is full, producers sleep instead of burning memory (**backpressure**); when it is empty, consumers sleep instead of busy-spinning CPU. Using `threading.Condition` lets threads wait efficiently and wake up the moment the queue state changes.

**Picture it**: Think of a restaurant pass-through counter with space for only five plates between the kitchen and the dining room: the cooks are producers, the waiters are consumers, the counter is the bounded queue, and the service bell is the condition variable. When the counter is full the cooks pause instead of piling plates on the floor (backpressure), and when it is empty the waiters rest until the bell rings.

**Where the picture stops**: at waking up. Unlike a waiter who glances at the counter once, a thread can wake up spuriously or after another consumer already took the item, so code must always re-check the queue state in a `while` loop under the lock.

---

## 2. How it works
In [demo.py](./demo.py), `BoundedBlockingQueue` is built from scratch with the exact structure used inside Python's standard library `queue.Queue`:
- **One shared `threading.Lock`** protects `_buffer` (`collections.deque` for O(1) `append`/`popleft`) and `_closed`.
- **Two `threading.Condition` variables sharing that same lock**:
  - `_not_full`: producers wait here when `len(_buffer) >= _capacity`; consumers call `_not_full.notify()` after popping an item.
  - `_not_empty`: consumers wait here when `_buffer` is empty; producers call `_not_empty.notify()` after pushing an item.
- **`while` loop (never `if`)**: Every `wait()` re-checks its predicate in a `while` loop to handle **spurious wakeups** and another thread stealing the item/slot between `notify()` and lock re-acquisition.
- **Monotonic deadline timeouts & graceful `close()`**: `deadline = time.monotonic() + timeout` recomputes remaining time across wakeups so repeated wakeups cannot stretch a timeout forever; `close()` sets `_closed = True` and calls `notify_all()` on both conditions so blocked producers exit with `QueueClosedError` while consumers drain buffered items before exiting cleanly.

```mermaid
flowchart LR
    P1[Producer 1] -->|"put() / wait on _not_full"| Q["BoundedBlockingQueue (deque + Lock)"]
    P2[Producer 2] --> Q
    Q -->|"get() / wait on _not_empty"| C1[Consumer 1]
    Q --> C2[Consumer 2]
```

Run the reference demo:
```bash
python3 lld/03_concurrency/02_producer_consumer/demo.py
```

---

## 3. Use cases
1. **Dynamic inference batching (ML serving)**: HTTP handler threads enqueue incoming prompts into a bounded queue while a GPU worker thread drains batches up to `max_batch_size` or `max_wait_ms`—shedding load immediately when the queue fills instead of OOMing.
2. **Async logging, telemetry, and audit pipelines**: Request threads push log records into a bounded in-memory buffer and return quickly while background flusher threads batch-write to disk or network sinks.
3. **Web crawlers and ETL stage pipelines**: Fetcher threads produce downloaded pages into a bounded queue consumed by parser/indexer threads, automatically throttling fetch speed to match parsing throughput.

---

## 4. When not to use it
- **Just use `queue.Queue` in production Python**: Unless you need custom semantics (like `close()` draining, priority batching, or custom eviction), Python's built-in `queue.Queue(maxsize=N)` (or `asyncio.Queue(maxsize=N)` in async code) already implements this exact lock + two-condition pattern cleanly.
- **Synchronous request-response where the caller needs an immediate return value with zero queuing**: If no batching or decoupling is needed, a direct call or `ThreadPoolExecutor.submit()` is simpler than hand-rolling a queue + worker loop.
- **Work must survive process crashes**: An in-memory queue loses buffered items on crash or OOM kill—use a durable broker (Kafka, SQS, RabbitMQ) or a DB-backed job table when durability matters.

---

## 5. Trade-offs

| Dimension | Bounded Queue (`capacity=N`) | Unbounded Queue (`maxsize=0`) | Busy-Wait Polling (`while empty: sleep(0.01)`) |
| :--- | :--- | :--- | :--- |
| Memory safety under traffic spikes | Guaranteed — producers block or shed load | Unbounded RAM growth -> OOM crash | Bounded if checked, wastes CPU |
| Wakeup latency | Immediate on `notify()` | Immediate on `notify()` | Up to polling interval (e.g., 10 ms) |
| CPU usage when idle | Zero (OS thread sleeps) | Zero | Continuous wakeups waste CPU |
| Shutdown complexity | Must unblock both full-waiting producers and empty-waiting consumers | Must unblock consumers only | Simple flag check |

---

## 6. What goes wrong
1. **Lost-wakeup deadlock from ONE `Condition` + `notify()`**: With a single `Condition`, a consumer calling `notify()` after popping an item can wake *another consumer* instead of a waiting producer. That consumer sees an empty queue and goes back to sleep, while the producer stays asleep forever—total deadlock!
   - *Fix*: Use **two `Condition` variables sharing one `Lock`** (`_not_full` and `_not_empty`), or call `notify_all()` (at the cost of thundering-herd wakeups).
2. **Using `if` instead of `while` around `wait()`**: Between `notify()` and the woken thread re-acquiring `_lock`, another consumer may already have taken the item (or an OS spurious wakeup may occur). With `if`, `popleft()` crashes with `IndexError`.
   - *Fix*: Always guard `wait()` with `while <condition_not_met>:`.
3. **Resetting `timeout` on each loop iteration**: Calling `cond.wait(timeout=timeout)` inside a `while` loop without tracking a fixed `deadline = time.monotonic() + timeout` lets repeated spurious or stolen wakeups extend a 1-second timeout indefinitely.
   - *Fix*: Compute `deadline = time.monotonic() + timeout` once and pass `remaining = deadline - time.monotonic()` on every wait.
4. **Forgetting graceful shutdown (hanging consumer threads)**: Putting `None` as a single poison pill fails when there are 4 consumers (3 stay blocked forever), or fails when a consumer crashes before consuming its pill, or blocks producers on a full queue.
   - *Fix*: Either send exactly `N` unique sentinel objects (one per consumer) when producer count is known, or implement explicit `close()` with `notify_all()` on both conditions so all consumers drain buffered items and exit cleanly.

---

## 7. Interview questions

1. **Why did a single `Condition` with `notify()` deadlock in Producer-Consumer, and how do two `Condition` variables fix it?**
   - *Answer*: On a single `Condition`, producers and consumers share one wait queue. When `capacity == 1`, a consumer popping an item and calling `notify()` can wake another waiting consumer instead of the waiting producer; that consumer re-checks `not buffer` and sleeps again, leaving everyone asleep. Using `_not_empty` (only consumers wait) and `_not_full` (only producers wait) on the same `Lock` guarantees `put()` wakes a consumer and `get()` wakes a producer.
   - *Follow-up*: Why must both `Condition` objects share the *exact same* underlying `Lock`? Because they guard the same shared state (`_buffer` and `_closed`); separate locks would create race conditions between `put()`, `get()`, and `close()`.

2. **Why must you always use `while` instead of `if` around `condition.wait()`?**
   - *Answer*: Two reasons: (1) **Mesa semantics**: after `notify()`, the woken thread must re-acquire the lock, and another thread can jump ahead and consume the item before the woken thread runs; (2) **Spurious wakeups**: OS primitives (`pthread_cond_wait`) can occasionally wake a thread even when no `notify()` was called. Re-checking in a `while` loop handles both.
   - *Follow-up*: Why use `time.monotonic()` instead of `time.time()` for computing the wait deadline? `time.time()` is wall-clock time and can jump backwards or forwards during NTP adjustments, breaking timeouts; `time.monotonic()` never moves backward.

3. **Compare the Poison Pill pattern vs. `queue.close()` for shutting down multiple consumers.**
   - *Answer*: A **poison pill** (a unique sentinel object `_SENTINEL = object()`, never `None` if `None` is a valid payload) works with unmodified `queue.Queue`: after all producers finish, enqueue one sentinel per consumer, and each consumer exits when it sees `_SENTINEL`. Explicit **`close()`** (as in Go channels and `BoundedBlockingQueue.close()`) is cleaner when consumer count is dynamic or producers might be blocked on a full queue, because `close()` wakes every blocked producer and consumer via `notify_all()` while still draining buffered items.
   - *Follow-up*: What happens if a consumer re-enqueues the poison pill before exiting? That trick works with 1 sentinel instead of `N` *only* if the queue is guaranteed not full (otherwise re-putting the sentinel can block forever on a full queue!).

4. **Why is `collections.deque` preferred over Python `list` for the internal queue buffer?**
   - *Answer*: `list.pop(0)` shifts every remaining element left in O(n) time, whereas `deque.popleft()` and `deque.append()` are both O(1) — critical when the lock is held during every `put()` and `get()`.
   - *Follow-up*: Does `queue.Queue` in Python's standard library use `collections.deque`? Yes—`queue.Queue` uses `collections.deque` protected by a `threading.Lock` and two `Condition` variables (`not_empty` and `not_full`), plus a third `all_tasks_done` condition for `join()`.

5. **How does a bounded queue provide backpressure, and what should an API server do when `put(timeout=...)` raises `QueueFullError`?**
   - *Answer*: When consumers slow down, the bounded buffer fills up and refuses further unbounded memory growth. In an online API server, you should **fail fast** (short `timeout` or non-blocking `put`, returning HTTP `429 Too Many Requests` or `503 Service Unavailable` with `Retry-After`) rather than letting request threads pile up indefinitely waiting on a full queue.
   - *Follow-up*: What if the workload is a batch ETL pipeline rather than an interactive API? Then blocking the producer (`timeout=None` or a long timeout) is desirable because it naturally paces upstream reads to match downstream write speed.
