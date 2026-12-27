"""
Concurrency Drill 5: asyncio vs. Threads (Cooperative vs. Preemptive Concurrency)

Demonstrates key Python 3.11+ asyncio vs. threading mechanics and pitfalls:
1. Single-threaded bounded I/O fan-out with `asyncio.Semaphore` (peak <= limit).
2. Race conditions across `await` points in single-threaded asyncio, and fixing
   them with `asyncio.Lock`.
3. Offloading synchronous blocking work with `asyncio.to_thread()` (Python 3.9+)
   so concurrent coroutines keep making progress instead of freezing the loop.
4. Timeouts (`asyncio.wait_for`), clean cancellation (`CancelledError` cleanup),
   and structured concurrency (`asyncio.TaskGroup`, Python 3.11+).
5. Thread-safe handoff from an OS thread into an event loop via
   `asyncio.run_coroutine_threadsafe()`.
"""

from __future__ import annotations
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from typing import List


# --- 1. Bounded async fan-out on a single thread ------------------------------

async def bounded_async_fanout(total_tasks: int, max_concurrent: int) -> tuple[List[int], int, int]:
    sem = asyncio.Semaphore(max_concurrent)
    active = 0
    peak = 0
    seen_threads: set[int] = set()

    async def fetch(idx: int) -> int:
        nonlocal active, peak
        async with sem:
            seen_threads.add(threading.get_ident())
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.005)
                return idx * 2
            finally:
                active -= 1

    results = await asyncio.gather(*(fetch(i) for i in range(total_tasks)))
    return list(results), peak, len(seen_threads)


# --- 2. Async race condition across `await` vs. `asyncio.Lock` ----------------

class UnsafeAsyncWallet:
    """Even on ONE thread, reading before `await` and writing after loses updates!"""

    def __init__(self, balance: int) -> None:
        self.balance = balance

    async def withdraw(self, amount: int) -> bool:
        if self.balance < amount:
            return False
        current = self.balance
        await asyncio.sleep(0.005)  # Yields control to other coroutines!
        self.balance = current - amount
        return True


class SafeAsyncWallet:
    """`asyncio.Lock` makes check-await-update atomic across coroutines."""

    def __init__(self, balance: int) -> None:
        self.balance = balance
        self._lock = asyncio.Lock()

    async def withdraw(self, amount: int) -> bool:
        async with self._lock:
            if self.balance < amount:
                return False
            current = self.balance
            await asyncio.sleep(0.005)
            self.balance = current - amount
            return True


# --- 3. Offloading blocking calls with `asyncio.to_thread` --------------------

def blocking_legacy_call(finish: threading.Event) -> str:
    """Simulates a synchronous blocking C/file/DB call that ignores asyncio."""
    return "blocking_done" if finish.wait(timeout=5.0) else "event loop was frozen"


async def measure_ticks_during_offload() -> tuple[str, int]:
    ticks = 0
    finish = threading.Event()  # set by the loop itself, so a frozen loop is always noticed
    stop = False

    async def heartbeat() -> None:
        nonlocal ticks
        while not stop:
            ticks += 1
            if ticks == 3:
                finish.set()
            await asyncio.sleep(0.005)

    hb_task = asyncio.create_task(heartbeat())
    try:
        # Offloading to a worker thread keeps the event loop ticking freely.
        result = await asyncio.to_thread(blocking_legacy_call, finish)
    finally:
        stop = True
        await hb_task
    return result, ticks


# --- 4. Timeout, cancellation cleanup & TaskGroup structured concurrency ------

async def verify_timeout_and_cleanup() -> None:
    cleaned_up = False

    async def slow_job() -> str:
        nonlocal cleaned_up
        try:
            await asyncio.sleep(5.0)
            return "never"
        except asyncio.CancelledError:
            cleaned_up = True
            raise  # ALWAYS re-raise CancelledError so cancellation completes!

    try:
        await asyncio.wait_for(slow_job(), timeout=0.02)
        raise AssertionError("slow_job must time out")
    except asyncio.TimeoutError:
        pass
    assert cleaned_up is True


async def verify_taskgroup_cancels_siblings() -> None:
    sibling_cancelled = False

    async def failing_task() -> None:
        await asyncio.sleep(0.01)
        raise ValueError("worker failed")

    async def long_sibling() -> None:
        nonlocal sibling_cancelled
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            sibling_cancelled = True
            raise

    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(failing_task())
            tg.create_task(long_sibling())
        raise AssertionError("TaskGroup must raise ExceptionGroup")
    except* ValueError as eg:
        assert len(eg.exceptions) == 1
    assert sibling_cancelled is True


# --- 5. Cross-thread handoff into an asyncio event loop -----------------------

async def verify_cross_thread_handoff() -> None:
    loop = asyncio.get_running_loop()
    async_queue: asyncio.Queue[str] = asyncio.Queue()
    thread_errors: List[BaseException] = []

    async def enqueue_on_loop(item: str) -> None:
        await async_queue.put(item)

    def producer_thread() -> None:
        try:
            # NEVER call `async_queue.put_nowait()` directly from another OS thread!
            fut = asyncio.run_coroutine_threadsafe(enqueue_on_loop("from-worker-thread"), loop)
            fut.result(timeout=2.0)
        except BaseException as exc:
            thread_errors.append(exc)

    t = threading.Thread(target=producer_thread)
    t.start()
    received = await asyncio.wait_for(async_queue.get(), timeout=2.0)
    # Never call blocking t.join() directly on the event loop thread: it prevents
    # the loop from resolving `fut` that producer_thread is waiting on!
    await asyncio.to_thread(t.join, 2.0)
    assert not t.is_alive() and not thread_errors, f"producer thread failed: {thread_errors}"
    assert received == "from-worker-thread"


# --- 6. ThreadPoolExecutor comparison for blocking I/O ------------------------

def verify_thread_pool_blocking_io() -> None:
    def fake_io(x: int) -> int:
        time.sleep(0.01)
        return x + 1

    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(fake_io, range(8)))
    assert out == [i + 1 for i in range(8)]


async def main() -> None:
    # 1. Bounded concurrency on a single OS thread
    results, peak, thread_count = await bounded_async_fanout(total_tasks=20, max_concurrent=4)
    assert results == [i * 2 for i in range(20)]
    assert peak == 4 and thread_count == 1

    # 2. Prove lost update across `await` vs. exact protection with `asyncio.Lock`
    unsafe = UnsafeAsyncWallet(balance=100)
    outcomes_unsafe = await asyncio.gather(unsafe.withdraw(80), unsafe.withdraw(80))
    assert outcomes_unsafe == [True, True] and unsafe.balance == 20  # overdrew! (both saw 100)

    safe = SafeAsyncWallet(balance=100)
    outcomes_safe = await asyncio.gather(safe.withdraw(80), safe.withdraw(80))
    assert sorted(outcomes_safe) == [False, True] and safe.balance == 20

    # 3. Offloading sync blocking call via asyncio.to_thread keeps event loop responsive
    res, ticks = await measure_ticks_during_offload()
    assert res == "blocking_done" and ticks >= 3

    # 4. Timeouts, cleanup on CancelledError, and TaskGroup sibling cancellation
    await verify_timeout_and_cleanup()
    await verify_taskgroup_cancels_siblings()

    # 5. Safe cross-thread handoff
    await verify_cross_thread_handoff()

    # 6. ThreadPoolExecutor for sync blocking calls
    verify_thread_pool_blocking_io()

    print("asyncio vs. threads concurrency verified!")


if __name__ == "__main__":
    asyncio.run(main())
