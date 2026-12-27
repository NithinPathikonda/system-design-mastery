# `asyncio` vs. Threads (and Multiprocessing) in Python

## 1. In one minute
**Threads** (`threading`) use **preemptive** OS scheduling—the OS can switch threads at almost any moment, and each thread needs its own stack. **`asyncio`** uses **cooperative** single-threaded scheduling—one event loop multiplexes thousands of coroutines over OS non-blocking I/O (`epoll`/`kqueue`), switching *only* at `await` points. Pick `asyncio` for high-concurrency network I/O, threads for synchronous blocking libraries (like legacy DB drivers), and processes (or free-threaded Python 3.14t) for CPU-bound Python work.

**Picture it**: Compare one chess grandmaster walking down a row of twenty boards—making a fast move and moving on while each opponent thinks (**`asyncio`**)—against assigning twenty separate players, one seated at each board (**threads**). The grandmaster is the single event loop, each board is a coroutine, stepping away while an opponent thinks is `await` on non-blocking I/O, and separate players being switched by a referee at any moment mirrors preemptive OS thread scheduling.

**Where the picture stops**: when thinking gets heavy. If the grandmaster pauses for five minutes on one hard board, all twenty games freeze (just as blocking I/O or CPU work stalls an event loop), and in standard CPython even separate threads take turns on pure Python CPU work under the GIL—needing multiple processes (or free-threaded Python) for true CPU parallelism.

---

## 2. How it works
In [demo.py](./demo.py), we contrast cooperative vs. preemptive execution and prove the five rules every Python backend engineer must get right:
1. **Single-threaded multiplexing + backpressure**: `asyncio.Semaphore(max_concurrent)` caps in-flight coroutines while running all 20 tasks on **1 OS thread**.
2. **Async races STILL exist across `await`**: `UnsafeAsyncWallet` proves two coroutines on the same thread both see `balance == 100` across `await asyncio.sleep(...)` and both withdraw `80`! `SafeAsyncWallet` fixes this with `asyncio.Lock`.
3. **Never block the event loop**: Calling `time.sleep()` or a sync DB query inside `async def` freezes *every* coroutine on the loop. Wrapping it with `await asyncio.to_thread(...)` (added in **Python 3.9**) offloads blocking code to a thread pool while heartbeats and other requests keep ticking.
4. **Structured concurrency (`asyncio.TaskGroup`, added in Python 3.11)**: When one task inside a `TaskGroup` raises, sibling tasks are automatically canceled (preventing leaked orphan tasks) and errors surface as an `ExceptionGroup`.
5. **Cross-thread boundary**: `asyncio` primitives (`asyncio.Queue`, `asyncio.Lock`, `Event`) are **not** thread-safe; external OS threads must hand work to the loop via `asyncio.run_coroutine_threadsafe()` or `loop.call_soon_threadsafe()`.

```mermaid
flowchart LR
    subgraph Loop["asyncio (1 OS Thread, Cooperative)"]
        EL[Event Loop / epoll] --> C1[Coroutine 1]
        EL --> C2[Coroutine 2]
        EL --> C3[Coroutine 3]
        C2 -->|"await asyncio.to_thread()"| Pool[ThreadPoolExecutor for Sync Blocking Calls]
    end
```

### Exact Python Version & GIL Facts
- **Standard CPython (default builds, including 3.13, 3.14 and 3.15)**: The GIL allows only one thread to execute Python bytecode at a time, but is released during blocking I/O syscalls and GIL-releasing C extensions (`hashlib`, `zlib`, NumPy).
- **Free-threaded CPython**: Shipped as an **experimental** optional build in **Python 3.13** (PEP 703) and promoted to an **officially supported optional build** in **Python 3.14** (PEP 779, `python3.14t`; the standard GIL build remains default). Note that importing a C extension that does not declare free-threading support re-enables the GIL at runtime (`sys._is_gil_enabled()`).
- **`asyncio` version milestones**: `asyncio.CancelledError` changed from `Exception` to `BaseException` in **Python 3.8**; `asyncio.to_thread()` was added in **Python 3.9**; `asyncio.TaskGroup` and `asyncio.timeout()` were added in **Python 3.11**.

Run the reference demo:
```bash
python3 lld/03_concurrency/05_asyncio_vs_threads/demo.py
```

---

## 3. Use cases
1. **`asyncio` — High-fan-out API gateways, WebSockets, SSE streams, and LLM streaming proxies**: Holding 10,000+ concurrent open HTTP/WebSocket connections with a small memory footprint and clean per-request timeouts (`asyncio.timeout` / `asyncio.wait_for`).
2. **Threads (`ThreadPoolExecutor`) — Synchronous SDKs and modest I/O concurrency (tens of workers)**: Integrating blocking libraries (`sqlite3`, synchronous `psycopg2`, boto3, local filesystem I/O) without rewriting the entire codebase into `async`/`await`.
3. **Hybrid (`asyncio` + `asyncio.to_thread` / `ProcessPoolExecutor`)**: Serving HTTP/SSE with FastAPI/Starlette on `asyncio`, offloading occasional blocking sync calls to `to_thread`, and offloading CPU-heavy parsing/tokenization to a `ProcessPoolExecutor`.

---

## 4. When not to use it
- **Using `asyncio` when your dependencies are synchronous**: Calling `requests.get()` or a sync ORM inside `async def` gives you **worse** throughput than synchronous threads—it serializes every request on one thread! Either use true async drivers (`httpx`, `asyncpg`, `aiohttp`) or stick to threads.
- **Using `asyncio` for CPU-bound Python loops**: An event loop runs on a single thread; a 200 ms pure-Python loop inside `async def` stalls every other connection for 200 ms. Use `ProcessPoolExecutor` (or C extensions / free-threaded Python 3.14t).
- **Using 10,000 OS threads for idle connections**: Thousands of OS threads waste gigabytes of stack memory and trigger heavy kernel context-switching; use `asyncio`.

---

## 5. Trade-offs

| Dimension | `asyncio` (Event Loop) | `threading` (`ThreadPoolExecutor`) | `multiprocessing` (`ProcessPoolExecutor`) |
| :--- | :--- | :--- | :--- |
| Scheduling | Cooperative (switches only at `await`) | Preemptive (OS switches anytime) | Preemptive across CPU cores |
| Concurrency ceiling (I/O) | Tens of thousands of coroutines | Tens to hundreds of OS threads | Limited by RAM & CPU cores |
| Pure-Python CPU parallelism (default CPython) | No (1 thread) | No (GIL in default builds; yes in opt-in 3.14t) | Yes (separate GIL per process) |
| Ecosystem requirement | Requires `async`-compatible I/O libraries | Works with any standard sync library | Arguments & results must be picklable |
| Race condition surface | Only across `await` boundaries | Between any two bytecode/memory ops | None in memory (explicit IPC/shared memory) |

---

## 6. What goes wrong
1. **Assuming "single-threaded `asyncio` needs no locks"**: Checking `if self.balance >= amount:` before an `await` and writing `self.balance = ...` afterward lets another coroutine interleave at the `await` and overdraw the account!
   - *Fix*: Protect multi-step `await` critical sections with `asyncio.Lock` (or make the check-and-update synchronous with zero `await` between read and write).
2. **Blocking the event loop with sync I/O or `threading.Lock`**: Calling `time.sleep()`, `requests.get()`, or `threading.Lock.acquire()` inside `async def` freezes the entire event loop—and if two coroutines wait on a `threading.Lock`, they can **deadlock the single event-loop thread**!
   - *Fix*: Use `asyncio.Lock` inside coroutines and offload unavoidable sync calls via `await asyncio.to_thread(...)`.
3. **Swallowing `asyncio.CancelledError` or forgetting background task references**: Catching `BaseException` and returning normally breaks `asyncio.wait_for()` and `TaskGroup` cancellation. Separately, calling `asyncio.create_task(coro())` without keeping a strong reference (per Python's official `asyncio` docs) risks the garbage collector destroying the task mid-flight!
   - *Fix*: Only catch `CancelledError` to clean up and **always `raise`**, and prefer `asyncio.TaskGroup` (or store task references in a `set` with `add_done_callback(tasks.discard)`).
4. **Calling `asyncio.Queue` / `asyncio.Event` directly from another OS thread**: `asyncio` primitives are not thread-safe and can silently miss wakeups or corrupt internal deques when touched from outside the loop thread.
   - *Fix*: Always bridge threads using `loop.call_soon_threadsafe(...)` or `asyncio.run_coroutine_threadsafe(coro, loop)`.

---

## 7. Interview questions

1. **If `asyncio` runs on a single thread, how can a race condition still happen?**
   - *Answer*: Every `await` is a preemption point where the event loop suspends the current coroutine and runs others. If Coroutine A reads `balance = 100`, awaits a DB/network call, and then writes `balance = 100 - 80`, Coroutine B can run during that `await`, also read `100`, and both withdrawals succeed (as proven by `UnsafeAsyncWallet` in `demo.py`). Guarding the check-await-update with `asyncio.Lock` prevents interleaving.
   - *Follow-up*: What if there is NO `await` between reading and writing `self.balance` in `asyncio`? Then no other coroutine on that event loop can interleave during those synchronous lines—though if you share state with a `to_thread` worker, you still need thread-safe coordination!

2. **Why is `asyncio.TaskGroup` (Python 3.11+) usually safer than `asyncio.gather()`?**
   - *Answer*: With `asyncio.gather(t1, t2)`, if `t1` raises an exception, `gather` immediately re-raises to the caller while `t2` **keeps running unawaited in the background** (leaking resources or raising "Task exception was never retrieved" warnings). `asyncio.TaskGroup` enforces **structured concurrency**: when any task fails, it automatically cancels all remaining sibling tasks, waits for them to finish cleaning up, and raises an `ExceptionGroup`.
   - *Follow-up*: What if you want partial results even when one call fails (like fanning out to 3 optional caches)? Use `asyncio.gather(..., return_exceptions=True)` or catch expected transient errors inside each task before returning a typed result object.

3. **What happens if you use a `threading.Lock` inside an `async def` coroutine?**
   - *Answer*: Two bad things: (1) while Thread/Coroutine A waits on `threading.Lock.acquire()`, it blocks the **entire event loop thread**, freezing every other coroutine; (2) if Coroutine A holds the `threading.Lock`, yields at an `await`, and Coroutine B on the *same event loop thread* tries to acquire that same `threading.Lock`, the thread blocks waiting for Coroutine A—which can never resume because the loop thread is blocked—causing an **instant self-deadlock**!
   - *Follow-up*: How do you share state between an `asyncio` coroutine and a real background OS thread? Either keep the `threading.Lock` critical section strictly non-`await` (microseconds, never yielding while holding it) or pass messages across the boundary with `loop.call_soon_threadsafe` / `asyncio.run_coroutine_threadsafe`.

4. **How do you choose between `asyncio`, `ThreadPoolExecutor`, and `ProcessPoolExecutor` in Python 3.12 vs. Python 3.14?**
   - *Answer*:
     - **High-concurrency network I/O (1,000+ connections, streaming, proxies)** -> `asyncio` with async I/O drivers.
     - **Moderate blocking I/O with synchronous libraries** -> `ThreadPoolExecutor` (bounded workers).
     - **Pure-Python CPU-bound work** -> on default GIL builds (3.12, default 3.13/3.14), use `ProcessPoolExecutor` (or native C/Rust extensions that release the GIL). On the **opt-in free-threaded build** (officially supported in Python 3.14 via PEP 779, `python3.14t`), `ThreadPoolExecutor` can scale pure-Python CPU work across cores—provided you verify `sys._is_gil_enabled() is False` after importing all third-party C extensions.
   - *Follow-up*: Why not always use `ProcessPoolExecutor`? Spawning processes is slow, memory isn't shared (higher RAM footprint), and every argument/return value must be serialized via `pickle`.

5. **Why did Python 3.8 change `asyncio.CancelledError` to inherit from `BaseException` instead of `Exception`?**
   - *Answer*: Because user code commonly writes `except Exception:` to log/retry application errors. When `CancelledError` inherited from `Exception`, those broad `except` blocks accidentally swallowed task cancellation, breaking `asyncio.wait_for()` timeouts and graceful server shutdown. As a `BaseException`, `except Exception:` lets cancellation propagate cleanly; if you need cleanup on cancellation, use `finally:` or catch `asyncio.CancelledError`, clean up, and **always re-raise**.
   - *Follow-up*: When might you call `asyncio.shield(coro)`? Only when a critical short cleanup/commit step must finish even if the outer caller cancels—and remember `shield` only protects the inner task from cancellation while the outer `await` still raises `CancelledError`!
