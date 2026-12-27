# Read-Write Lock (RWLock)

## 1. In one minute
A Read-Write Lock separates **shared read access** from **exclusive write access**: any number of reader threads can enter at the same time (boosting throughput for read-heavy data), while a writer thread requires **exclusive access** (zero active readers and zero other writers). Because Python's standard library `threading` module does not ship an `RWLock`, building a **writer-preference** RWLock cleanly with `Lock` and `Condition` is a frequent SDE-III concurrency question.

**Picture it**: Think of a team whiteboard in a hallway: any number of people can read it together without getting in each other's way, but someone who wants to erase and rewrite it needs the board to themselves so nobody sees half-finished edits. The readers hold the shared read lock, the editor holds the exclusive write lock, and pausing newly arriving readers when an editor is waiting is writer preference so the editor is not starved forever.

**Where the picture stops**: at switching roles. A person reading a whiteboard can step up with a marker, whereas a thread holding a read lock cannot safely upgrade in place to a write lock—if two readers both try to upgrade while waiting for each other to release, they deadlock.

---

## 2. How it works
In [demo.py](./demo.py), `ReadWriteLock` maintains four state fields under one `threading.Lock` + `threading.Condition`:
- `_active_readers`: count of threads currently inside `read_lock()`.
- `_reader_holds`: per-thread hold counts (`dict[thread_id, int]`) to validate `release_read()` and detect read→write upgrade deadlocks.
- `_active_writer`: `thread_id` of the exclusive writer (or `None`).
- `_waiting_writers`: count of writers currently waiting to enter.

**Writer-preference scheduling**:
- `acquire_read()` waits while `_active_writer is not None or _waiting_writers > 0`. Blocking newly arriving readers when a writer is waiting stops a continuous stream of readers from **starving** writers forever.
- `acquire_write()` increments `_waiting_writers`, waits until `_active_writer is None and _active_readers == 0`, and decrements `_waiting_writers` in a `finally` block (notifying queued readers if the writer timed out!).

```mermaid
flowchart TD
    R[Reader arrives] --> RCheck{"_active_writer != None OR _waiting_writers > 0?"}
    RCheck -->|Yes| RWait[Wait on Condition]
    RCheck -->|No| RRun["Enter read_lock (concurrent with other readers)"]

    W[Writer arrives] --> WInc["_waiting_writers += 1"]
    WInc --> WCheck{"_active_writer != None OR _active_readers > 0?"}
    WCheck -->|Yes| WWait[Wait on Condition]
    WCheck -->|No| WRun["Enter write_lock (strictly exclusive)"]
```

Run the reference demo:
```bash
python3 lld/03_concurrency/04_read_write_lock/demo.py
```

---

## 3. Use cases
1. **In-memory routing tables, feature flags, and config caches**: 99.9% of requests read routing rules concurrently while a background refresher acquires `write_lock()` once per minute to swap in updated rules.
2. **In-memory search / graph / B-tree indexes**: Concurrent query threads traverse read-only tree structures simultaneously while periodic index updates take an exclusive write lock.
3. **Database page and catalog metadata latches**: Allowing parallel readers to inspect cached schema metadata while DDL changes acquire exclusive access.

---

## 4. When not to use it
- **Critical section is very short (a few dict lookups)**: Acquiring a pure-Python `ReadWriteLock` takes an internal `Lock` on *both* `acquire_read()` and `release_read()` (2 mutex operations + dict bookkeeping!). For microsecond dict lookups, a plain `threading.Lock` is **faster and simpler**.
- **Read-mostly immutable data where copy-on-write (RCU / pointer swap) works**: If you can replace the entire routing table with a new frozen `MappingProxyType` in one atomic reference swap (`self._table = new_table`), readers need **zero locks** at all!
- **Write-heavy workloads**: When writes are frequent, RWLock overhead and writer-preference queuing degrade to worse throughput than a plain mutex.

---

## 5. Trade-offs

| Policy / Primitive | Reader concurrency | Writer starvation risk | Reader starvation risk | Overhead per read |
| :--- | :--- | :--- | :--- | :--- |
| Plain `threading.Lock` | 1 at a time | Low (OS-scheduled) | Low | Lowest (1 C-level lock) |
| Reader-preference RWLock | Unlimited | **High** (continuous readers starve writers) | None | Higher (Condition + counters) |
| Writer-preference RWLock (`demo.py`) | Unlimited when no writer waits | None | Possible under nonstop writers | Higher (Condition + counters) |
| Fair (FIFO queue) RWLock | Batched between writers | None | None | Highest (explicit FIFO queue) |
| Immutable copy-on-write swap | Unlimited (lock-free reads) | None | None | Near-zero reads; O(N) copy on write |

---

## 6. What goes wrong
1. **Writer starvation in a naive reader-preference RWLock**: If `acquire_read()` checks only `while self._active_writer is not None:`, overlapping readers keep `_active_readers >= 1` indefinitely and a waiting writer never runs.
   - *Fix*: Track `_waiting_writers` and block new readers while `_waiting_writers > 0` (or use a strict FIFO turnstile queue for fairness).
2. **Read-to-write lock upgrade deadlock**: Thread A holds `read_lock()` (`_active_readers == 1`) and calls `acquire_write()` waiting for `_active_readers == 0`—deadlocking against itself! Even if you tried allowing upgrade when `_active_readers == 1`, two threads both holding read locks and both trying to upgrade deadlock against each other.
   - *Fix*: Track per-thread `_reader_holds` and immediately raise `RWLockDeadlockError` on upgrade attempts; callers must release the read lock, acquire the write lock, and re-verify the condition.
3. **Timed-out writer leaving queued readers stuck forever**: If Writer 1 increments `_waiting_writers += 1`, Reader 2 blocks because `_waiting_writers > 0`, and Writer 1 then times out without calling `_cond.notify_all()`, Reader 2 stays asleep forever even though `_waiting_writers` dropped back to `0`!
   - *Fix*: In `acquire_write()`'s `finally` block, if acquisition failed and `_waiting_writers == 0 and _active_writer is None`, call `_cond.notify_all()`.
4. **Misusing RWLock in standard GIL CPython expecting CPU speedup**: In standard CPython with the GIL, multiple pure-Python reader threads still serialize bytecode execution on the GIL—RWLock helps primarily when readers perform **I/O or GIL-releasing C work** inside the read critical section, or on free-threaded Python (3.14t via PEP 779).

---

## 7. Interview questions

1. **Why doesn't a naive `ReadWriteLock` (`while active_writer: wait()`) work well under heavy read traffic, and how do you fix it?**
   - *Answer*: Under continuous read traffic, Reader 2 enters before Reader 1 exits, keeping `_active_readers > 0` forever—so a waiting writer suffers **writer starvation**. Adding `_waiting_writers` and blocking newly arriving readers whenever `_waiting_writers > 0` guarantees active readers drain and the writer runs next.
   - *Follow-up*: What is the flip side of writer preference, and how do you eliminate starvation for *both* sides? Continuous writers can starve readers; to guarantee fairness for both, place every arriving reader and writer into a single **FIFO queue** (so a batch of consecutive readers runs together, then the queued writer, then the next batch of readers).

2. **Why is upgrading a read lock to a write lock (`acquire_read()` -> `acquire_write()`) fundamentally prone to deadlock?**
   - *Answer*: If Thread 1 and Thread 2 *both* hold a read lock and *both* attempt to upgrade to a write lock without releasing their read locks first, Thread 1 waits for Thread 2's read lock to drop and Thread 2 waits for Thread 1's read lock to drop—a guaranteed two-thread deadlock! That is why safe RWLocks reject upgrades (`RWLockDeadlockError`) and require releasing the read lock first, acquiring the write lock, and re-checking the state.
   - *Follow-up*: What about **downgrading** a write lock to a read lock? Downgrading *is* deadlock-free because the thread holds exclusive ownership (`_active_writer == tid`, `_active_readers == 0`): atomically set `_active_writer = None`, `_active_readers = 1`, and notify waiting readers!

3. **When is a plain `threading.Lock` actually *faster* than a `ReadWriteLock` even when 95% of operations are reads?**
   - *Answer*: When each read takes only nanoseconds/microseconds (like looking up a key in a `dict`). In Python, `ReadWriteLock.acquire_read()` + `release_read()` acquires an internal `Lock` *twice* plus Python-level dict/int updates, whereas `with plain_lock: return d.get(k)` acquires one C-implemented lock once. RWLock pays off only when read critical sections are long enough (e.g., scanning a structure, deserializing, or releasing the GIL) that true reader overlap outweighs lock overhead.
   - *Follow-up*: What is even faster than *both* `Lock` and `RWLock` for 99.9% read-mostly configs? Building a new immutable snapshot (`MappingProxyType` or frozen dataclass) on write and swapping the reference atomically—giving lock-free reads.

4. **Walk through what happens in `demo.py` when a writer times out inside `acquire_write(timeout=0.03)` while a reader is waiting behind it.**
   - *Answer*: While Writer 1 was waiting, `_waiting_writers` was `1`, causing Reader 2 to block inside `acquire_read()`. When Writer 1's deadline expires, the `finally` block decrements `_waiting_writers` back to `0` and sees `not acquired and _waiting_writers == 0 and _active_writer is None`, so it calls `_cond.notify_all()`—immediately waking Reader 2 instead of leaving it stranded!
   - *Follow-up*: Why did `demo.py` use `_cond.notify_all()` instead of `_cond.notify()` on writer release? Because multiple readers may be waiting and *all* of them can enter concurrently when the writer leaves; `notify()` would wake only one reader!

5. **Does Python's `threading` standard library include a Read-Write Lock? How does the GIL affect an RWLock in Python 3.12 vs. Python 3.14t?**
   - *Answer*: No—Python's stdlib `threading` module has `Lock`, `RLock`, `Semaphore`, `BoundedSemaphore`, `Event`, `Condition`, and `Barrier`, but no `RWLock`. In standard GIL CPython (3.12 and default 3.13/3.14 builds), pure-Python readers holding `read_lock()` still share one GIL unless they release it (for I/O or C extensions like NumPy/zlib); on the optional free-threaded build (officially supported in Python 3.14 per PEP 779), concurrent readers execute Python bytecode across multiple CPU cores simultaneously.
   - *Follow-up*: Why did `demo.py` still prove true concurrent reader overlap using `threading.Barrier(4)` even on standard GIL CPython? Because `Barrier.wait()` blocks while holding `read_lock()`—all 4 threads are inside `read_lock()` simultaneously (whereas a plain mutex would deadlock on the barrier).
