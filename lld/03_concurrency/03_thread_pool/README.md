# Custom Thread Pool & Worker Queues

## 1. In one minute
Creating a new OS thread for every incoming task wastes memory (each thread reserves a stack, often megabytes on Linux) and CPU time—and under traffic spikes it crashes the process with thread exhaustion. A **Thread Pool** pre-creates a fixed set of `N` reusable worker threads that pull tasks from a shared queue, return results and exceptions via `Future` objects, shed load when the queue fills, and drain cleanly on shutdown.

**Picture it**: Think of a bank branch with a fixed row of open teller windows behind one waiting line instead of hiring and training a new teller for every customer who walks in: the tellers are reusable worker threads, customers are tasks, the velvet-rope line is the bounded queue, and a pickup receipt for a finished request is a `Future`. If the lobby fills up, the branch turns new arrivals away rather than collapsing under the crowd.

**Where the picture stops**: when tasks depend on each other. Unlike independent bank customers, if every worker thread pauses to wait for a child task stuck behind it in the same queue, the whole pool deadlocks permanently.

---

## 2. How it works
In [demo.py](./demo.py), `CustomThreadPool` mirrors the core design of Python's `concurrent.futures.ThreadPoolExecutor` with one extra production safeguard (optional queue backpressure):
- **Fixed worker threads**: `num_workers` threads run `_worker_loop`, pulling `(fn, args, kwargs, future)` tuples from `queue.Queue`.
- **Futures for results, errors & cancellation**: `submit(fn, *args)` creates a `concurrent.futures.Future`, enqueues the work, and returns the `Future` immediately. A worker calls `fut.set_running_or_notify_cancel()` (skipping canceled tasks), executes `fn`, and stores either `set_result(res)` or `set_exception(exc)`—so a failing task never kills its worker thread *and* never disappears silently.
- **Race-free shutdown + backpressure**: `_state_lock` serializes checking `_is_shutdown` and `_pending_tasks` against enqueuing tasks or `_SHUTDOWN_SENTINEL` poison pills. Because `internal_max = max_queue_size + num_workers`, poison pills never block even when the user queue is full, and no task can ever sneak in *after* the poison pills.

```mermaid
flowchart LR
    C1[Caller 1] -->|"submit(fn) -> Future"| Gate["State Lock (shutdown & bound check)"]
    C2[Caller 2] --> Gate
    Gate -->|full| Err[PoolOverloadedError]
    Gate -->|ok| Q[Task Queue]
    Q --> W1[Worker 1]
    Q --> W2[Worker 2]
    Q --> W3[Worker 3]
    W1 -.->|set_result / set_exception| F[Future]
```

### Python Standard Library Note (`ThreadPoolExecutor`)
In real Python applications, use `concurrent.futures.ThreadPoolExecutor`—remembering two subtle behaviors verified in Python's official `concurrent.futures` documentation:
1. **`ThreadPoolExecutor` uses an unbounded internal work queue**: submitting 1,000,000 tasks does not block `submit()` and can exhaust RAM unless you bound in-flight submissions yourself (e.g., with a `threading.Semaphore`).
2. **CPU-bound vs. I/O-bound**: Under standard CPython with the GIL (default build, including Python 3.13, 3.14 and 3.15), `ThreadPoolExecutor` speeds up **I/O-bound** work and GIL-releasing C extensions, not pure-Python CPU loops—for CPU-bound pure Python on standard builds, use `ProcessPoolExecutor` (or test the optional free-threaded build officially supported in Python 3.14 via PEP 779).

Run the reference demo:
```bash
python3 lld/03_concurrency/03_thread_pool/demo.py
```

---

## 3. Use cases
1. **Fan-out I/O requests (HTTP, DB, LLM evaluation harness)**: Running 100 test cases or calling 5 downstream microservices in parallel while capping concurrency to `max_workers=8` so you don't overwhelm downstream connection pools.
2. **DAG pipeline step execution**: Executing independent pipeline branches concurrently with a hard bound on active workers while keeping scheduling state on the coordinator thread.
3. **Offloading blocking calls from an `asyncio` event loop**: `asyncio.to_thread()` / `loop.run_in_executor()` runs blocking file I/O or sync database drivers on a `ThreadPoolExecutor` so the event loop stays responsive.

---

## 4. When not to use it
- **Pure-Python CPU-bound work under standard GIL CPython**: Adding more threads just adds GIL contention and context-switch overhead; use `ProcessPoolExecutor` (or native extensions / free-threaded Python 3.14t).
- **Tens of thousands of mostly-idle network connections (chat servers, SSE streams, high-fan-out proxies)**: 10,000 OS threads consume gigabytes of stack memory and scheduler overhead; use **`asyncio`** (single-threaded event loop) instead.
- **Tasks that depend on submitting and waiting on *other* tasks in the same pool**: Submitting a parent task that blocks on `child_future.result()` in the same fixed-size pool causes **thread-pool starvation deadlock** once all `N` workers are filled with parents waiting for queued children!

---

## 5. Trade-offs

| Dimension | Thread Pool (`N` workers, bounded queue) | Thread-per-Request | `ProcessPoolExecutor` |
| :--- | :--- | :--- | :--- |
| Memory footprint | Fixed & predictable (`N` thread stacks + bounded queue) | Unbounded under traffic spikes | High (separate OS process + interpreter per worker) |
| Task startup latency | Microseconds (reuse warm thread) | Thread creation overhead per task | High (process spawn + pickling args/results) |
| Pure-Python CPU scaling (standard GIL CPython) | No (serialized by GIL) | No | Yes (separate GIL per process) |
| Sharing in-memory state | Direct shared memory (requires locks) | Direct shared memory | Requires IPC / serialization (`pickle`) |

---

## 6. What goes wrong
1. **Submit-vs-Shutdown race strands accepted tasks forever**: Checking `if self._is_shutdown:` without a lock lets Thread A pass the check, Thread B call `shutdown()` and enqueue all poison pills, and Thread A then enqueue its task *behind* the poison pills—where no worker will ever read it.
   - *Fix*: Acquire `_state_lock` around both the shutdown check + enqueue in `submit()` and setting `_is_shutdown` + enqueueing poison pills in `shutdown()`.
2. **Swallowing task exceptions inside workers**: Catching `except Exception as e: print(e)` hides failures from callers, making broken jobs look healthy.
   - *Fix*: Return a `Future` and attach the exception via `future.set_exception(exc)` so `future.result()` re-raises it in the caller.
3. **Nested task submission deadlock (pool starvation)**: With `num_workers=2`, if 2 parent tasks each submit a child task to the *same* pool and block on `child.result()`, both workers are blocked forever and the queued children never run.
   - *Fix*: Never block a worker waiting on a task in the same bounded pool; either use separate pools per layer, use `asyncio` coroutines, or restructure into a non-blocking DAG coordinator.
4. **Unbounded queue OOM & non-idempotent `shutdown()`**: Accepting unlimited tasks exhausts RAM during downstream slowdowns; calling `shutdown()` twice without guarding `_sentinels_sent` can block on a bounded queue.
   - *Fix*: Bound pending tasks (`max_queue_size`), reserve sentinel headroom so shutdown never blocks, and make `shutdown()` idempotent.

---

## 7. Interview questions

1. **Why can submitting a task that waits on another task in the *same* thread pool cause a deadlock?**
   - *Answer*: Suppose the pool has 4 workers and 4 parent tasks arrive simultaneously. Each parent occupies a worker, submits a child task to the same pool's queue, and blocks on `child_future.result()`. All 4 workers are now blocked, so zero workers are free to pull the child tasks from the queue—classic thread-pool starvation deadlock.
   - *Follow-up*: How do you solve this cleanly? Either separate parent/child workloads into distinct pools, avoid blocking workers by using an event-driven DAG scheduler (`concurrent.futures.wait(..., FIRST_COMPLETED)` on the coordinator thread), or use `asyncio` tasks.

2. **How do you size `num_workers` for an I/O-bound thread pool vs. a CPU-bound pool?**
   - *Answer*: For **CPU-bound** work (in `ProcessPoolExecutor` or free-threaded Python), size close to the number of physical/logical CPU cores (`os.cpu_count()`), because extra runnable threads only add context-switching overhead. For **I/O-bound** work, threads spend most of their time waiting on sockets/disks, so `num_workers` can exceed core count—bounded by downstream limits (such as DB connection pool size, rate limits, and memory per thread) rather than an arbitrary huge number like 1,000.
   - *Follow-up*: What is the danger of setting `max_workers=500` in front of a Postgres database with `max_connections=100`? You exhaust database connections and trigger connection-wait timeouts; pool size must be coordinated with downstream capacity.

3. **How do you add backpressure to Python's `concurrent.futures.ThreadPoolExecutor` since its internal queue is unbounded?**
   - *Answer*: Wrap `submit()` with a `threading.BoundedSemaphore(max_in_flight)`: acquire it (optionally with a timeout or non-blocking) before `executor.submit()`, and release it inside a `future.add_done_callback(lambda _f: sem.release())` (or in a `try/finally` wrapper around the task). When `max_in_flight` is reached, callers either block or fail fast with HTTP 429/503 instead of exhausting RAM.
   - *Follow-up*: What if `executor.submit()` itself raises `RuntimeError` (pool already shut down)? Release the semaphore in `except` so you don't leak permits.

4. **What happens if a worker thread calls `pool.shutdown(wait=True)` on its own pool?**
   - *Answer*: Without a guard (`if w is not threading.current_thread(): w.join()`), Python raises `RuntimeError: cannot join current thread` (or deadlocks in other languages).
   - *Follow-up*: What is the difference between `shutdown(wait=True)` and `shutdown(wait=False, cancel_futures=True)` in Python 3.9+'s `ThreadPoolExecutor`? `wait=True` drains all queued tasks and joins workers; `cancel_futures=True` cancels pending tasks that haven't started yet so shutdown finishes as soon as *currently running* tasks complete (Python threads cannot be forcibly killed safely mid-execution).

5. **Why can't you safely "force-kill" a stuck Python thread inside a thread pool?**
   - *Answer*: Killing a thread mid-execution can leave shared locks permanently held, corrupt C-level data structures, or skip `finally` cleanup blocks (leaking file descriptors/connections). Instead, use **cooperative cancellation** (`threading.Event`), pass **timeouts** to all blocking I/O (`socket`, `urllib`, DB queries), or run untrusted/hung code in a separate **process/sandbox** that the OS can terminate cleanly.
   - *Follow-up*: If a worker thread is stuck on an infinite socket read without a timeout, what happens to your pool? That worker slot is permanently lost, reducing effective concurrency until every worker is stuck and the whole pool hangs—which is why every I/O call inside a pool must carry a timeout.
