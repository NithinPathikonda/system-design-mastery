# Thread Safety, Locks & Deadlock Avoidance

## 1. In one minute
When two threads read and modify shared state at the same time (`balance -= amount`), their instructions can interleave and lose updates—a **race condition**. A **mutex lock** (`threading.Lock`) forces only one thread into a critical section at a time, while **global lock ordering** prevents **deadlocks** (two threads waiting forever on each other's locks). Even in standard CPython with the GIL, compound read-modify-write steps are **not** atomic and still require locks.

---

## 2. How it works
Four conditions—known as the **Coffman conditions** (Coffman, Elphick & Shoshani, 1971)—must *all* hold simultaneously for a deadlock to occur:
1. **Mutual exclusion**: locks cannot be shared concurrently.
2. **Hold and wait**: a thread holds one lock while waiting for another.
3. **No preemption**: locks cannot be forcibly taken away.
4. **Circular wait**: Thread 1 waits on Thread 2's lock while Thread 2 waits on Thread 1's lock.

Breaking *any one* breaks deadlocks. In [demo.py](./demo.py):
- **Mutex (`threading.Lock`)**: `ThreadSafeCounter` guards reads and increments under one lock.
- **Breaking Circular Wait (Global Lock Ordering)**: `safe_transfer(from_acc, to_acc, amount_cents)` always acquires locks in canonical `(acc.id, id(acc))` order, and explicitly handles self-transfers (`from_acc is to_acc`) so a thread never acquires the same non-reentrant `Lock` twice.
- **Breaking Hold-and-Wait with Timeouts**: `try_transfer_with_timeout()` tracks a shared deadline and releases the first lock in `finally` if acquiring the second lock times out.
- **Reentrant Lock (`threading.RLock`)**: `ReentrantDataStore.set_multiple()` calls `self.set_value()` while already holding `_lock`. An `RLock` tracks owner thread + recursion count so the same thread does not self-deadlock (unlike `threading.Lock`).

```mermaid
flowchart LR
    subgraph Deadlock["Without Lock Ordering (Circular Wait)"]
        T1[Thread 1: holds Acc-1] -->|waits for| L2[Acc-2 Lock]
        T2[Thread 2: holds Acc-2] -->|waits for| L1[Acc-1 Lock]
    end
    subgraph Safe["With Global Ordering (min id first)"]
        S1[Thread 1] -->|1st| O1[Acc-1 Lock] --> O2[Acc-2 Lock]
        S2[Thread 2] -->|1st| O1
    end
```

### Python GIL & Version Accuracy
- **Standard CPython (default builds, including 3.13, 3.14 and 3.15)**: the Global Interpreter Lock (GIL) allows only one OS thread to execute Python bytecode at a time (switching periodically, default `sys.getswitchinterval() == 0.005` s, or on I/O). **The GIL does NOT protect your invariants**: `x += 1`, check-then-act (`if k not in d: d[k] = v`), and two-account transfers span multiple bytecodes and still suffer race conditions without locks.
- **Free-threaded CPython**: introduced as an **experimental** optional build in **Python 3.13** (PEP 703) and promoted to an **officially supported optional build** in **Python 3.14** (PEP 779, e.g., `python3.14t`). Removing the GIL enables true multi-core Python thread execution—and makes missing locks break even faster under real parallel execution.

Run the reference demo:
```bash
python3 lld/03_concurrency/01_locks_and_deadlocks/demo.py
```

---

## 3. Use cases
1. **In-memory ledger / wallet transfers**: Acquiring locks on two accounts in deterministic `(account_id, object_id)` order guarantees money conservation (`sum(balances) == constant`) and zero deadlocks under opposite-direction transfers.
2. **Thread-safe caches, rate limiters, and registries**: Protecting internal dicts/deques (`OrderedDict`, token buckets, model stage tables) with a short-held `threading.Lock`, releasing it before calling downstream I/O or callbacks.
3. **Composable methods inside one class (`threading.RLock`)**: Allowing a public batch method (`set_multiple`) to hold one atomic lock across multiple calls to a single-item method (`set_value`) without duplicating unlocked helper code.

---

## 4. When not to use it
- **Holding a lock across network calls, disk I/O, or user callbacks**: Holding a mutex while calling an HTTP API or unknown listener serializes all unrelated threads and invites lock-order inversion deadlocks. Release the lock before I/O (or use per-key coordination).
- **Preferring immutability or message passing**: If data is frozen (`@dataclass(frozen=True)`) or owned by one thread communicating via `queue.Queue`, you eliminate shared mutable state and need no manual locks at all.
- **Read-heavy workloads with slow reads**: A plain mutex blocks concurrent readers from running together; use a **Read-Write Lock** or copy-on-write immutable snapshots when reads vastly outnumber writes.

---

## 5. Trade-offs

| Primitive | Reentrant (same thread)? | Ownership enforced on `release()`? | Overhead | Best fit |
| :--- | :--- | :--- | :--- | :--- |
| `threading.Lock` | No (self-deadlocks) | No (any thread can release) | Lowest | Short, non-nested critical sections |
| `threading.RLock` | Yes (tracks owner + depth) | Yes (only owner can release) | Slightly higher | Nested/recursive methods inside one class |
| Lock ordering + `Lock` | No | No | Low | Multi-resource atomic updates (transfers) |
| Lock-free / immutable snapshots | N/A | N/A | Extra copies on write | Read-heavy configs & routing tables |

---

## 6. What goes wrong
1. **Self-transfer deadlock (`safe_transfer(acc1, acc1, 100)`)**: Comparing `from_acc.id < to_acc.id` picks `acc1.lock` for *both* `first_lock` and `second_lock`. Acquiring a non-reentrant `threading.Lock` twice on the same thread hangs forever.
   - *Fix*: Explicitly short-circuit `if from_acc is to_acc:` (and break ties with `(acc.id, id(acc))` for distinct objects).
2. **Leaking locks on exceptions or partial timeout**: Calling `lock.acquire()` manually without `try/finally`—or timing out on `second.lock` without releasing `first.lock`—permanently freezes the system.
   - *Fix*: Always use `with lock:` or nested `try/finally` blocks around `acquire(timeout=...)`.
3. **Forgetting to lock readers**: Locking `increment()` but reading `self.value` directly works only by accident for trivial ints and returns torn/inconsistent multi-field snapshots for larger objects.
   - *Fix*: Guard both reads and writes with the same lock, and return defensive copies (`dict(self._data)`) from snapshot getters so callers cannot mutate internal state.
4. **Assuming `RLock` protects invariants during callbacks**: Because `RLock` lets the same thread re-enter, calling an external callback while holding an `RLock` allows that callback to re-enter your object *while invariants are half-updated*!
   - *Fix*: Never invoke external callbacks while holding *either* a `Lock` or an `RLock`.

---

## 7. Interview questions

1. **Doesn't Python's GIL already make `self.value += 1` thread-safe?**
   - *Answer*: No. `self.value += 1` compiles to multiple bytecode instructions (load attribute, load `1`, binary add, store attribute). CPython can switch threads between those instructions, causing lost updates—even with the GIL enabled. And on free-threaded builds (experimental in Python 3.13 via PEP 703, officially supported optional build in Python 3.14 via PEP 779), threads execute bytecode in true parallel, making locks even more essential.
   - *Follow-up*: Are single operations like `list.append()` safe to rely on without locks? In standard GIL CPython some built-in container mutations appear atomic as an implementation detail, but relying on that is fragile (especially for multi-step checks like `if k not in d: d[k] = v` and in free-threaded Python). Always protect shared mutable state with an explicit lock or `queue.Queue`.

2. **What are the four Coffman conditions for deadlock, and which one does global lock ordering break?**
   - *Answer*: Mutual exclusion, hold and wait, no preemption, and circular wait. Ordering locks by a global total key `(acc.id, id(acc))` makes it mathematically impossible to form a cycle of waiting threads, breaking **circular wait**.
   - *Follow-up*: What edge case breaks naive `if a.id < b.id:` lock ordering? `a is b` (self-transfer) or two distinct objects sharing the same `id`—both try to acquire the same lock twice or pick inconsistent order. Always guard `a is b` and tie-break by object identity `id(a)`.

3. **When should you use `threading.RLock` instead of `threading.Lock`, and why not use `RLock` everywhere?**
   - *Answer*: Use `RLock` only when a locked method legitimately calls another method on the same object that also acquires the same lock (`set_multiple -> set_value`). Avoid using `RLock` everywhere because it hides accidental re-entrancy (including callbacks re-entering half-mutated state), has slightly higher overhead, and often signals that splitting internal `_unlocked` helpers with a plain `Lock` would be cleaner.
   - *Follow-up*: Can `threading.Lock` be released by a different thread than the one that acquired it? Yes (`Lock` is a binary semaphore with no thread ownership), whereas `RLock` raises `RuntimeError` if a non-owner thread calls `release()`.

4. **What is the difference between Deadlock, Livelock, and Starvation?**
   - *Answer*: In **deadlock**, threads are blocked forever waiting on each other (`0%` CPU, zero progress). In **livelock**, threads stay active—repeatedly backing off and retrying in lockstep (e.g., two threads both acquiring lock 1, failing `try_acquire` on lock 2, releasing lock 1, and retrying synchronously)—burning CPU while making zero progress. In **starvation**, some threads make progress while one thread waits indefinitely (e.g., a writer starved by continuous readers).
   - *Follow-up*: How do you prevent livelock when using `acquire(timeout=...)` retries? Add **randomized exponential backoff** before retrying so competing threads break symmetry.

5. **How does lock granularity affect throughput in a real service (like a bank or cache)?**
   - *Answer*: A single global lock (`bank_lock`) makes deadlock impossible but serializes transfers between completely unrelated accounts (`A -> B` blocks `C -> D`). Per-account locks (or **lock striping**—a fixed array of `N` locks indexed by `hash(key) % N`) allow unrelated accounts to proceed in parallel while keeping memory bounded, as long as multi-key operations acquire locks in strict stripe/ID order.
   - *Follow-up*: What happens if two threads lock different accounts whose keys hash to the *same* stripe in lock striping? You must deduplicate identical stripe indices (`if stripe_a == stripe_b: acquire once`), otherwise you hit the exact same self-deadlock bug!
