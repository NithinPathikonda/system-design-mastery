"""
Task Scheduler / Cron Engine - SDE-III Machine Coding Solution

A heap ordered by due time, and workers that sleep on a condition variable until the
earliest task is due or an earlier one arrives. No polling.
Strategy: a Schedule decides the next run, so one-off, interval and cron share one path.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import heapq
import itertools
import logging
import threading
import time
from typing import Callable, FrozenSet, List, Optional, Protocol, Tuple

Task = Callable[[], None]
logger = logging.getLogger(__name__)


class SchedulerError(Exception):
    """Base error for the scheduler."""


class InvalidCronError(SchedulerError):
    pass


class SchedulerClosedError(SchedulerError):
    pass


class Schedule(Protocol):
    def next_run(self, after: float) -> Optional[float]:
        """Next run strictly after this timestamp, or None when finished."""
        ...


class Once:
    def next_run(self, after: float) -> Optional[float]:
        return None


@dataclass(frozen=True)
class Every:
    interval_s: float

    def __post_init__(self) -> None:
        if self.interval_s <= 0:
            raise SchedulerError("interval must be positive")

    def next_run(self, after: float) -> Optional[float]:
        return after + self.interval_s


class Cron:
    """
    'minute hour day-of-month month day-of-week' in UTC. Supports * , - and /.
    Sunday is 0 or 7. As in classic cron, when both day fields are restricted,
    a day matches if EITHER one matches.
    """

    RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))

    def __init__(self, expression: str) -> None:
        parts = expression.split()
        if len(parts) != 5:
            raise InvalidCronError(f"expected 5 fields: '{expression}'")
        self._minutes, self._hours, self._days, self._months, weekdays = (
            self._parse(part, low, high) for part, (low, high) in zip(parts, self.RANGES)
        )
        self._weekdays = frozenset(d % 7 for d in weekdays)
        self._either_day = not parts[2].startswith("*") and not parts[4].startswith("*")

    @staticmethod
    def _parse(text: str, low: int, high: int) -> FrozenSet[int]:
        values = set()
        for item in text.split(","):
            try:
                span, _, step_text = item.partition("/")
                step = int(step_text) if "/" in item else 1
                if span == "*":
                    start, end = low, high
                elif "-" in span:
                    start, end = map(int, span.split("-"))
                else:
                    start = int(span)
                    end = high if "/" in item else start
            except ValueError:
                raise InvalidCronError(f"cannot parse '{item}'") from None
            if step < 1 or not low <= start <= end <= high:
                raise InvalidCronError(f"'{item}' is outside {low}-{high}")
            values.update(range(start, end + 1, step))
        return frozenset(values)

    def _day_matches(self, t: datetime) -> bool:
        by_date, by_weekday = t.day in self._days, t.isoweekday() % 7 in self._weekdays
        return (by_date or by_weekday) if self._either_day else (by_date and by_weekday)

    def next_run(self, after: float) -> Optional[float]:
        t = datetime.fromtimestamp(after, timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 8)  # covers Feb 29 even across a skipped leap year
        while t < limit:  # skip whole months, days and hours instead of testing every minute
            if t.month not in self._months:
                t = (t.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            elif not self._day_matches(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self._hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self._minutes:
                t += timedelta(minutes=1)
            else:
                return t.timestamp()
        raise InvalidCronError("this expression never matches")


@dataclass(eq=False)
class Job:
    task: Task
    schedule: Schedule
    _cancelled: threading.Event = field(default_factory=threading.Event)

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()


class TaskScheduler:
    def __init__(self, workers: int = 4, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._heap: List[Tuple[float, int, Job]] = []
        self._tiebreak = itertools.count()  # equal times run in the order they were added
        self._cond = threading.Condition()
        self._closed = False
        self._threads = [threading.Thread(target=self._work, daemon=True) for _ in range(workers)]
        for thread in self._threads:
            thread.start()

    def schedule_after(self, delay_s: float, task: Task) -> Job:
        return self._add(self._clock() + max(0.0, delay_s), Job(task, Once()))

    def schedule_every(self, interval_s: float, task: Task) -> Job:
        schedule = Every(interval_s)
        return self._add(self._clock() + interval_s, Job(task, schedule))

    def schedule_cron(self, expression: str, task: Task) -> Job:
        schedule = Cron(expression)
        return self._add(schedule.next_run(self._clock()), Job(task, schedule))

    def shutdown(self) -> None:
        """Running tasks finish. Tasks that have not started are dropped."""
        with self._cond:
            self._closed = True
            self._heap.clear()
            self._cond.notify_all()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join()

    def _add(self, due: float, job: Job) -> Job:
        with self._cond:
            if self._closed:
                raise SchedulerClosedError("scheduler is shut down")
            heapq.heappush(self._heap, (due, next(self._tiebreak), job))
            self._cond.notify()  # wake a worker: this task may be the new earliest
        return job

    def _take_due(self) -> Optional[Tuple[float, Job]]:
        with self._cond:
            while not self._closed:
                if not self._heap:
                    self._cond.wait()
                    continue
                due, _, job = self._heap[0]
                if job.is_cancelled:
                    heapq.heappop(self._heap)
                    continue
                delay = due - self._clock()
                if delay > 0:
                    self._cond.wait(min(delay, threading.TIMEOUT_MAX))
                    continue
                heapq.heappop(self._heap)
                if self._heap:
                    self._cond.notify()  # hand over: another worker must watch the next task
                return due, job
            return None

    def _work(self) -> None:
        while (item := self._take_due()) is not None:
            due, job = item
            try:
                job.task()
            except Exception:
                logger.exception("scheduled task failed")  # a bad task must not kill the worker
            # Rescheduled only after it finishes, so a job never overlaps itself.
            upcoming = job.schedule.next_run(due)
            now = self._clock()
            if upcoming is not None and upcoming < now:
                upcoming = job.schedule.next_run(now)  # skip missed runs instead of bursting
            if upcoming is not None and not job.is_cancelled:
                try:
                    self._add(upcoming, job)
                except SchedulerClosedError:
                    return


if __name__ == "__main__":
    logger.disabled = True
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc).timestamp()

    print("=== Cron parser ===")
    for expression, after, expected in (
        ("*/15 * * * *", (2026, 1, 1, 10, 7), (2026, 1, 1, 10, 15)),
        ("0 9 * * 1-5", (2026, 1, 2, 9, 0), (2026, 1, 5, 9, 0)),      # Friday 9:00 -> Monday
        ("30 8 1,15 * *", (2026, 1, 1, 8, 30), (2026, 1, 15, 8, 30)),
        ("0 0 29 2 *", (2026, 1, 1, 0, 0), (2028, 2, 29, 0, 0)),
        ("0 0 13 * 5", (2026, 1, 1, 0, 0), (2026, 1, 2, 0, 0)),       # the 13th OR a Friday
        ("0 0 * * 7", (2026, 1, 1, 0, 0), (2026, 1, 4, 0, 0)),        # 7 is Sunday
        ("59 23 31 12 *", (2026, 12, 31, 23, 59), (2027, 12, 31, 23, 59)),
    ):
        assert Cron(expression).next_run(utc(*after)) == utc(*expected), expression
    for bad in ("* * * *", "60 * * * *", "a * * * *", "*/0 * * * *", "5-1 * * * *", "1/ * * * *"):
        try:
            Cron(bad)
            raise AssertionError(bad)
        except InvalidCronError:
            pass

    print("=== Order follows due time, and an earlier task wakes a sleeping worker ===")
    order: List[str] = []
    done = threading.Event()
    scheduler = TaskScheduler(workers=1)
    scheduler.schedule_after(30, lambda: order.append("much later"))
    time.sleep(0.02)  # the worker now sleeps until the 30 s task
    scheduler.schedule_after(0.10, lambda: (order.append("second"), done.set()))
    scheduler.schedule_after(0.05, lambda: order.append("first"))
    assert done.wait(3) and order == ["first", "second"]

    print("=== A failing task does not kill its worker; cancel works ===")
    done.clear()
    ran: List[int] = []
    scheduler.schedule_after(0, lambda: 1 / 0)
    scheduler.schedule_after(0.02, lambda: ran.append(1)).cancel()
    scheduler.schedule_after(0.05, done.set)
    assert done.wait(3) and ran == []
    scheduler.shutdown()

    print("=== Recurring job repeats without overlapping itself ===")
    scheduler, active, peak, runs = TaskScheduler(workers=4), [0], [0], []
    enough = threading.Event()

    def slow_job() -> None:
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        time.sleep(0.02)
        active[0] -= 1
        runs.append(1)
        if len(runs) >= 4:
            enough.set()

    job = scheduler.schedule_every(0.005, slow_job)
    assert enough.wait(3) and peak[0] == 1
    job.cancel()

    print("=== Shutdown finishes running work and drops the rest ===")
    started, finished = threading.Event(), []
    scheduler.schedule_after(0, lambda: (started.set(), time.sleep(0.05), finished.append(1)))
    scheduler.schedule_after(10, lambda: finished.append(2))
    assert started.wait(3)
    scheduler.shutdown()
    assert finished == [1]
    try:
        scheduler.schedule_after(0, lambda: None)
        raise AssertionError("should be closed")
    except SchedulerClosedError:
        pass
    print("Task scheduler verified!")
