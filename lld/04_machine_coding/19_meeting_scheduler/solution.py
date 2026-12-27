"""
Meeting Room & Calendar Scheduler - SDE-III Machine Coding Solution

Highlights:
- Half-open intervals [start_s, end_s) with O(log M) conflict detection via bisect.
- Atomic check-and-book, atomic reschedule (allowing self-overlap in the same room),
  and all-or-nothing recurring series booking.
- User-supplied RoomSelectionStrategy runs strictly outside the lock with atomic
  re-validation on commit (optimistic retry if the chosen room was taken concurrently).
- Idempotent booking via idempotency_key (safe retries, payload mismatch detection).
- Decoupled notification channels run outside the lock and never fail a committed booking.
- Sweep-line interval merger for finding common free slots across participants.
"""

from __future__ import annotations

import bisect
import itertools
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class SchedulerError(Exception):
    """Base error for meeting scheduler."""


class InvalidInputError(SchedulerError):
    """Raised on malformed intervals, capacities, or IDs."""


class RoomNotFoundError(SchedulerError):
    """Raised when referencing an unknown room."""


class MeetingNotFoundError(SchedulerError):
    """Raised when referencing an unknown meeting."""


class RoomUnavailableError(SchedulerError):
    """Raised when no eligible room is free for the requested interval(s)."""


class PermissionDeniedError(SchedulerError):
    """Raised when a non-organizer tries to modify/cancel or a non-attendee RSVPs."""


class InvalidStateError(SchedulerError):
    """Raised when mutating a cancelled meeting."""


class IdempotencyConflictError(SchedulerError):
    """Raised when an idempotency_key is reused with different booking details."""


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class MeetingState(Enum):
    CONFIRMED = auto()
    CANCELLED = auto()


class RSVPStatus(Enum):
    PENDING = auto()
    ACCEPTED = auto()
    DECLINED = auto()
    TENTATIVE = auto()


class RecurrenceFrequency(Enum):
    DAILY = 86_400
    WEEKLY = 7 * 86_400


class NotificationKind(Enum):
    BOOKED = auto()
    RESCHEDULED = auto()
    CANCELLED = auto()


@dataclass(frozen=True)
class TimeInterval:
    start_s: int  # Unix epoch seconds (or monotonic logical seconds), inclusive
    end_s: int    # exclusive

    def __post_init__(self) -> None:
        if (
            isinstance(self.start_s, bool)
            or isinstance(self.end_s, bool)
            or self.end_s <= self.start_s
        ):
            raise InvalidInputError(f"invalid interval [{self.start_s}, {self.end_s})")

    @property
    def duration_s(self) -> int:
        return self.end_s - self.start_s

    def overlaps(self, other: TimeInterval) -> bool:
        return self.start_s < other.end_s and other.start_s < self.end_s


@dataclass(frozen=True)
class Room:
    room_id: str
    name: str
    capacity: int
    amenities: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.room_id or not self.name:
            raise InvalidInputError("room_id and name must be non-empty")
        if isinstance(self.capacity, bool) or self.capacity <= 0:
            raise InvalidInputError("room capacity must be > 0")


@dataclass(frozen=True)
class Meeting:
    meeting_id: str
    title: str
    organizer_id: str
    room_id: str
    interval: TimeInterval
    participants: frozenset[str]
    rsvps: Mapping[str, RSVPStatus]
    state: MeetingState


@dataclass(frozen=True)
class NotificationEvent:
    kind: NotificationKind
    meeting: Meeting
    recipients: frozenset[str]


# ---------------------------------------------------------------------------
# Strategies & Notification Channel
# ---------------------------------------------------------------------------


class RoomSelectionStrategy(Protocol):
    def select(self, candidates: Sequence[Room], attendee_count: int) -> Room: ...


class SmallestFitRoomStrategy:
    """Choose the eligible room with the smallest sufficient capacity (tie-break by room_id)."""

    def select(self, candidates: Sequence[Room], attendee_count: int) -> Room:
        del attendee_count
        if not candidates:
            raise RoomUnavailableError("no eligible rooms available")
        return min(candidates, key=lambda r: (r.capacity, r.room_id))


NotificationChannel = Callable[[NotificationEvent], None]
NotificationErrorHook = Callable[[NotificationChannel, Exception], None]


# ---------------------------------------------------------------------------
# Internal Room Calendar (sorted non-overlapping intervals)
# ---------------------------------------------------------------------------


class _RoomCalendar:
    """Maintains non-overlapping intervals sorted by start_s for O(log M) conflict checks."""

    def __init__(self, room: Room) -> None:
        self.room = room
        # Parallel sorted lists: starts[i] == entries[i][0].start_s
        self._starts: list[int] = []
        self._entries: list[tuple[TimeInterval, str]] = []

    def is_free(self, interval: TimeInterval, ignore_meeting_id: str | None = None) -> bool:
        idx = bisect.bisect_left(self._starts, interval.start_s)
        # Check predecessor (if any)
        for neighbor in (idx - 1, idx):
            if 0 <= neighbor < len(self._entries):
                existing_iv, mid = self._entries[neighbor]
                if mid != ignore_meeting_id and existing_iv.overlaps(interval):
                    return False
        # If ignoring one meeting at idx, also check idx + 1 because ignored slot could sit between
        if ignore_meeting_id is not None and 0 <= idx + 1 < len(self._entries):
            existing_iv, mid = self._entries[idx + 1]
            if mid != ignore_meeting_id and existing_iv.overlaps(interval):
                return False
        return True

    def add(self, interval: TimeInterval, meeting_id: str) -> None:
        idx = bisect.bisect_left(self._starts, interval.start_s)
        self._starts.insert(idx, interval.start_s)
        self._entries.insert(idx, (interval, meeting_id))

    def remove(self, interval: TimeInterval, meeting_id: str) -> None:
        idx = bisect.bisect_left(self._starts, interval.start_s)
        while idx < len(self._entries) and self._starts[idx] == interval.start_s:
            if self._entries[idx][1] == meeting_id:
                self._starts.pop(idx)
                self._entries.pop(idx)
                return
            idx += 1

    def intervals(self) -> list[TimeInterval]:
        return [iv for iv, _ in self._entries]


@dataclass
class _MeetingRecord:
    meeting_id: str
    title: str
    organizer_id: str
    room_id: str
    interval: TimeInterval
    participants: frozenset[str]
    rsvps: dict[str, RSVPStatus]
    state: MeetingState = MeetingState.CONFIRMED
    required_amenities: frozenset[str] = frozenset()

    def snapshot(self) -> Meeting:
        return Meeting(
            meeting_id=self.meeting_id,
            title=self.title,
            organizer_id=self.organizer_id,
            room_id=self.room_id,
            interval=self.interval,
            participants=self.participants,
            rsvps=dict(self.rsvps),
            state=self.state,
        )


# ---------------------------------------------------------------------------
# Meeting Scheduler Service
# ---------------------------------------------------------------------------


class MeetingScheduler:
    def __init__(
        self,
        strategy: RoomSelectionStrategy | None = None,
        on_notification_error: NotificationErrorHook | None = None,
    ) -> None:
        self._strategy: RoomSelectionStrategy = strategy or SmallestFitRoomStrategy()
        self._on_notification_error = on_notification_error
        self._rooms: dict[str, _RoomCalendar] = {}
        self._meetings: dict[str, _MeetingRecord] = {}
        self._channels: list[NotificationChannel] = []
        # idempotency_key -> (fingerprint, Meeting)
        self._idempotency: dict[str, tuple[tuple[object, ...], Meeting]] = {}
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_room(self, room: Room) -> None:
        with self._lock:
            if room.room_id in self._rooms:
                raise InvalidInputError(f"room '{room.room_id}' already exists")
            self._rooms[room.room_id] = _RoomCalendar(room)

    def add_notification_channel(self, channel: NotificationChannel) -> None:
        with self._lock:
            self._channels.append(channel)

    def get_meeting(self, meeting_id: str) -> Meeting:
        with self._lock:
            rec = self._meetings.get(meeting_id)
            if rec is None:
                raise MeetingNotFoundError(f"meeting '{meeting_id}' not found")
            return rec.snapshot()

    def _notify(self, event: NotificationEvent, channels: list[NotificationChannel]) -> None:
        for channel in channels:
            try:
                channel(event)
            except Exception as exc:
                if self._on_notification_error is not None:
                    try:
                        self._on_notification_error(channel, exc)
                    except Exception:
                        pass

    def book(
        self,
        title: str,
        organizer_id: str,
        interval: TimeInterval,
        participants: Sequence[str],
        required_amenities: frozenset[str] = frozenset(),
        room_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Meeting:
        if not title or not organizer_id:
            raise InvalidInputError("title and organizer_id must be non-empty")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        all_participants = frozenset(participants) | {organizer_id}
        attendee_count = len(all_participants)
        fingerprint: tuple[object, ...] = (
            title,
            organizer_id,
            interval,
            all_participants,
            required_amenities,
            room_id,
        )

        # Optimistic loop when room_id is None so user RoomSelectionStrategy runs outside lock
        while True:
            candidates: list[Room] = []
            with self._lock:
                if idempotency_key is not None:
                    seen = self._idempotency.get(idempotency_key)
                    if seen is not None:
                        if seen[0] != fingerprint:
                            raise IdempotencyConflictError(
                                f"idempotency_key '{idempotency_key}' reused with different details"
                            )
                        return seen[1]

                if room_id is not None:
                    cal = self._rooms.get(room_id)
                    if cal is None:
                        raise RoomNotFoundError(f"room '{room_id}' not found")
                    if cal.room.capacity < attendee_count or not required_amenities <= cal.room.amenities:
                        raise RoomUnavailableError(f"room '{room_id}' does not meet capacity/amenities")
                    if not cal.is_free(interval):
                        raise RoomUnavailableError(f"room '{room_id}' is busy during {interval}")
                    meeting, channels = self._create_meeting_locked(
                        title, organizer_id, cal, interval, all_participants, idempotency_key, fingerprint
                    )
                    break

                candidates = [
                    cal.room
                    for cal in self._rooms.values()
                    if cal.room.capacity >= attendee_count
                    and required_amenities <= cal.room.amenities
                    and cal.is_free(interval)
                ]
                if not candidates:
                    raise RoomUnavailableError(f"no eligible room free for {interval}")

            # Run potentially user-supplied RoomSelectionStrategy strictly outside self._lock
            chosen = self._strategy.select(tuple(candidates), attendee_count)
            if chosen.room_id not in {r.room_id for r in candidates}:
                raise RoomUnavailableError(f"strategy selected non-candidate room '{chosen.room_id}'")

            # Re-acquire lock to verify availability and commit atomically
            with self._lock:
                if idempotency_key is not None:
                    seen = self._idempotency.get(idempotency_key)
                    if seen is not None:
                        if seen[0] != fingerprint:
                            raise IdempotencyConflictError(
                                f"idempotency_key '{idempotency_key}' reused with different details"
                            )
                        return seen[1]
                cal = self._rooms[chosen.room_id]
                if cal.is_free(interval):
                    meeting, channels = self._create_meeting_locked(
                        title, organizer_id, cal, interval, all_participants, idempotency_key, fingerprint
                    )
                    break
                # Chosen room was claimed concurrently; retry with fresh candidates

        self._notify(NotificationEvent(NotificationKind.BOOKED, meeting, meeting.participants), channels)
        return meeting

    def _create_meeting_locked(
        self,
        title: str,
        organizer_id: str,
        cal: _RoomCalendar,
        interval: TimeInterval,
        participants: frozenset[str],
        idempotency_key: str | None,
        fingerprint: tuple[object, ...],
    ) -> tuple[Meeting, list[NotificationChannel]]:
        mid = f"mtg-{next(self._seq)}"
        rsvps = {
            uid: (RSVPStatus.ACCEPTED if uid == organizer_id else RSVPStatus.PENDING)
            for uid in participants
        }
        rec = _MeetingRecord(
            meeting_id=mid,
            title=title,
            organizer_id=organizer_id,
            room_id=cal.room.room_id,
            interval=interval,
            participants=participants,
            rsvps=rsvps,
        )
        rec.required_amenities = fingerprint[4] if fingerprint else frozenset()
        cal.add(interval, mid)
        self._meetings[mid] = rec
        snap = rec.snapshot()
        if idempotency_key is not None:
            self._idempotency[idempotency_key] = (fingerprint, snap)
        return snap, list(self._channels)

    def book_recurring(
        self,
        title: str,
        organizer_id: str,
        first_interval: TimeInterval,
        frequency: RecurrenceFrequency,
        count: int,
        participants: Sequence[str],
        room_id: str,
    ) -> list[Meeting]:
        """All-or-nothing booking of `count` recurring occurrences in one room."""
        if not title or not organizer_id:
            raise InvalidInputError("title and organizer_id must be non-empty")
        if isinstance(count, bool) or count <= 0:
            raise InvalidInputError("count must be > 0")
        step = frequency.value
        intervals = [
            TimeInterval(first_interval.start_s + i * step, first_interval.end_s + i * step)
            for i in range(count)
        ]
        # Verify occurrences don't overlap each other (e.g. >24h daily meeting)
        for i in range(len(intervals) - 1):
            if intervals[i].overlaps(intervals[i + 1]):
                raise InvalidInputError("recurring occurrences overlap each other")

        all_participants = frozenset(participants) | {organizer_id}
        created: list[Meeting] = []
        with self._lock:
            cal = self._rooms.get(room_id)
            if cal is None:
                raise RoomNotFoundError(f"room '{room_id}' not found")
            if cal.room.capacity < len(all_participants):
                raise RoomUnavailableError(f"room '{room_id}' capacity too small")
            # Validate EVERY occurrence before mutating anything
            for iv in intervals:
                if not cal.is_free(iv):
                    raise RoomUnavailableError(f"room '{room_id}' conflicts on {iv}")
            for iv in intervals:
                snap, channels = self._create_meeting_locked(
                    title, organizer_id, cal, iv, all_participants, None, ()
                )
                created.append(snap)

        for mtg in created:
            self._notify(NotificationEvent(NotificationKind.BOOKED, mtg, mtg.participants), channels)
        return created

    def reschedule(
        self,
        meeting_id: str,
        actor_id: str,
        new_interval: TimeInterval,
        new_room_id: str | None = None,
    ) -> Meeting:
        """Atomically move a meeting to a new slot/room; leaves original booking intact on error."""
        with self._lock:
            rec = self._meetings.get(meeting_id)
            if rec is None:
                raise MeetingNotFoundError(f"meeting '{meeting_id}' not found")
            if rec.state is not MeetingState.CONFIRMED:
                raise InvalidStateError(f"meeting '{meeting_id}' is {rec.state.name}")
            if actor_id != rec.organizer_id:
                raise PermissionDeniedError("only the organizer can reschedule")

            target_room_id = rec.room_id if new_room_id is None else new_room_id
            old_cal = self._rooms[rec.room_id]
            new_cal = self._rooms.get(target_room_id)
            if new_cal is None:
                raise RoomNotFoundError(f"room '{target_room_id}' not found")
            if new_cal.room.capacity < len(rec.participants):
                raise RoomUnavailableError(f"room '{target_room_id}' capacity too small")

            if not rec.required_amenities <= new_cal.room.amenities:
                raise RoomUnavailableError(f"room \'{target_room_id}\' lacks required amenities")
            ignore_id = meeting_id if new_cal is old_cal else None
            if not new_cal.is_free(new_interval, ignore_meeting_id=ignore_id):
                raise RoomUnavailableError(f"room '{target_room_id}' is busy during {new_interval}")

            old_cal.remove(rec.interval, meeting_id)
            new_cal.add(new_interval, meeting_id)
            rec.room_id = target_room_id
            rec.interval = new_interval
            snap = rec.snapshot()
            channels = list(self._channels)

        self._notify(NotificationEvent(NotificationKind.RESCHEDULED, snap, snap.participants), channels)
        return snap

    def cancel(self, meeting_id: str, actor_id: str) -> Meeting:
        with self._lock:
            rec = self._meetings.get(meeting_id)
            if rec is None:
                raise MeetingNotFoundError(f"meeting '{meeting_id}' not found")
            if actor_id != rec.organizer_id:
                raise PermissionDeniedError("only the organizer can cancel")
            if rec.state is MeetingState.CANCELLED:
                return rec.snapshot()  # idempotent cancel
            self._rooms[rec.room_id].remove(rec.interval, meeting_id)
            rec.state = MeetingState.CANCELLED
            snap = rec.snapshot()
            channels = list(self._channels)

        self._notify(NotificationEvent(NotificationKind.CANCELLED, snap, snap.participants), channels)
        return snap

    def rsvp(self, meeting_id: str, participant_id: str, status: RSVPStatus) -> Meeting:
        with self._lock:
            rec = self._meetings.get(meeting_id)
            if rec is None:
                raise MeetingNotFoundError(f"meeting '{meeting_id}' not found")
            if rec.state is not MeetingState.CONFIRMED:
                raise InvalidStateError(f"meeting '{meeting_id}' is {rec.state.name}")
            if participant_id not in rec.participants:
                raise PermissionDeniedError(f"'{participant_id}' is not invited")
            rec.rsvps[participant_id] = status
            return rec.snapshot()

    def find_common_free_slots(
        self,
        participants: Sequence[str],
        window: TimeInterval,
        duration_s: int,
    ) -> list[TimeInterval]:
        """Sweep-line interval merge returning all common free gaps >= duration_s in `window`."""
        if isinstance(duration_s, bool) or duration_s <= 0:
            raise InvalidInputError("duration_s must be > 0")
        target = frozenset(participants)
        busy: list[tuple[int, int]] = []

        with self._lock:
            for rec in self._meetings.values():
                if rec.state is not MeetingState.CONFIRMED:
                    continue
                if not (rec.participants & target):
                    continue
                if rec.interval.overlaps(window):
                    busy.append((max(rec.interval.start_s, window.start_s), min(rec.interval.end_s, window.end_s)))

        busy.sort()
        merged: list[tuple[int, int]] = []
        for s, e in busy:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))

        free: list[TimeInterval] = []
        cursor = window.start_s
        for s, e in merged:
            if s - cursor >= duration_s:
                free.append(TimeInterval(cursor, s))
            cursor = max(cursor, e)
        if window.end_s - cursor >= duration_s:
            free.append(TimeInterval(cursor, window.end_s))
        return free


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    scheduler = MeetingScheduler()
    scheduler.add_room(Room("tv", "T", 4, frozenset({"video"})))
    scheduler.add_room(Room("plain", "P", 4, frozenset()))
    meeting = scheduler.book("t", "o", TimeInterval(0, 10), [], frozenset({"video"}))
    try:
        scheduler.reschedule(meeting.meeting_id, "o", TimeInterval(0, 10), "plain")
        raise AssertionError("moved to a room without video")
    except RoomUnavailableError:
        pass


def _is_held_here(lock: threading.Lock) -> bool:
    """For the checks: does this thread hold `lock`? `lock.locked()` is also true for other threads."""
    if lock.acquire(timeout=1.0):
        lock.release()
        return False
    return True


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    notif_errors: list[Exception] = []
    sent_events: list[NotificationEvent] = []
    scheduler = MeetingScheduler(on_notification_error=lambda _c, e: notif_errors.append(e))
    scheduler.add_room(Room("r-small", "Huddle", capacity=3, amenities=frozenset({"tv"})))
    scheduler.add_room(Room("r-big", "Boardroom", capacity=10, amenities=frozenset({"tv", "whiteboard"})))

    def broken_email(_ev: NotificationEvent) -> None:
        assert not _is_held_here(scheduler._lock), "notification channel must run outside lock"
        raise TimeoutError("SMTP server timed out")

    def slack_channel(ev: NotificationEvent) -> None:
        assert not _is_held_here(scheduler._lock), "notification channel must run outside lock"
        sent_events.append(ev)

    scheduler.add_notification_channel(broken_email)
    scheduler.add_notification_channel(slack_channel)

    print("=== 1. Best-fit room selection, back-to-back intervals, and isolated notification errors ===")
    m1 = scheduler.book(
        "Standup", "alice", TimeInterval(1000, 1600), ["bob"],
        required_amenities=frozenset({"tv"}), idempotency_key="book-1",
    )
    assert m1.room_id == "r-small"  # smallest room with capacity >= 2 and "tv"
    # Back-to-back [1600, 2200) must NOT conflict with [1000, 1600)
    m2 = scheduler.book("1:1", "alice", TimeInterval(1600, 2200), ["bob"], room_id="r-small")
    assert m2.room_id == "r-small"
    assert len(notif_errors) == 2 and len(sent_events) == 2  # broken SMTP did not fail bookings

    print("=== 2. Idempotent booking retries and conflict rejection ===")
    m1_retry = scheduler.book(
        "Standup", "alice", TimeInterval(1000, 1600), ["bob"],
        required_amenities=frozenset({"tv"}), idempotency_key="book-1",
    )
    assert m1_retry == m1  # did NOT book r-big on retry
    rejects(
        IdempotencyConflictError,
        lambda: scheduler.book(
            "Different Title", "alice", TimeInterval(1000, 1600), ["bob"],
            required_amenities=frozenset({"tv"}), idempotency_key="book-1",
        ),
    )

    print("=== 3. Atomic reschedule (including self-overlap) and failed reschedule safety ===")
    # Shifting m1 from [1000, 1600) to [900, 1500) overlaps its own old slot -> must succeed
    m1_shifted = scheduler.reschedule(m1.meeting_id, "alice", TimeInterval(900, 1500))
    assert m1_shifted.interval == TimeInterval(900, 1500)
    # Shifting into m2's [1600, 2200) must fail and preserve m1 at [900, 1500)
    rejects(
        RoomUnavailableError,
        lambda: scheduler.reschedule(m1.meeting_id, "alice", TimeInterval(1500, 1700)),
    )
    assert scheduler.get_meeting(m1.meeting_id).interval == TimeInterval(900, 1500)
    assert scheduler.rsvp(m1.meeting_id, "bob", RSVPStatus.ACCEPTED).rsvps["bob"] is RSVPStatus.ACCEPTED

    print("=== 4. All-or-nothing recurring booking ===")
    # Day 2 (1000 + 86400) conflicts with a pre-existing meeting in r-big
    day = RecurrenceFrequency.DAILY.value
    scheduler.book("Blocker", "carol", TimeInterval(5000 + day, 5600 + day), [], room_id="r-big")
    rejects(
        RoomUnavailableError,
        lambda: scheduler.book_recurring(
            "Daily Sync", "alice", TimeInterval(5000, 5600),
            RecurrenceFrequency.DAILY, count=3, participants=["bob"], room_id="r-big",
        ),
    )
    # Occurrence 0 ([5000, 5600)) must still be free (no partial booking left behind)
    ok_after_fail = scheduler.book("Free Slot", "dave", TimeInterval(5000, 5600), [], room_id="r-big")
    assert ok_after_fail.room_id == "r-big"

    print("=== 5. Common free slot finder ===")
    # Alice & Bob are busy [900, 1500) and [1600, 2200)
    free = scheduler.find_common_free_slots(["alice", "bob"], TimeInterval(800, 2500), duration_s=100)
    assert free == [TimeInterval(800, 900), TimeInterval(1500, 1600), TimeInterval(2200, 2500)]

    print("=== 6. Custom RoomSelectionStrategy runs outside lock; strategy error leaves state intact ===")
    class CheckingStrategy(SmallestFitRoomStrategy):
        def select(self, candidates: Sequence[Room], attendee_count: int) -> Room:
            assert not _is_held_here(s_custom._lock), "RoomSelectionStrategy must run outside lock"
            return super().select(candidates, attendee_count)

    class FailingStrategy:
        def select(self, candidates: Sequence[Room], attendee_count: int) -> Room:
            del candidates, attendee_count
            assert not _is_held_here(s_fail._lock), "RoomSelectionStrategy must run outside lock"
            raise TimeoutError("scoring service timed out")

    s_fail = MeetingScheduler(strategy=FailingStrategy())
    s_fail.add_room(Room("r1", "Alpha", 5))
    rejects(TimeoutError, lambda: s_fail.book("T", "u1", TimeInterval(0, 60), []))
    # Instance remains healthy after strategy timeout: explicit room booking succeeds
    assert s_fail.book("T", "u1", TimeInterval(0, 60), [], room_id="r1").room_id == "r1"

    s_custom = MeetingScheduler(strategy=CheckingStrategy())
    s_custom.add_room(Room("r1", "Alpha", 5))
    assert s_custom.book("T", "u1", TimeInterval(0, 60), []).room_id == "r1"

    print("=== 7. Concurrency: 40 threads race to book the same room/interval; exactly one wins ===")
    s_conc = MeetingScheduler()
    s_conc.add_room(Room("only", "Only Room", 4))
    barrier = threading.Barrier(40)
    winners: list[Meeting] = []
    w_lock = threading.Lock()

    def race(i: int) -> None:
        barrier.wait()
        try:
            m = s_conc.book(f"M{i}", f"u{i}", TimeInterval(100, 200), [])
            with w_lock:
                winners.append(m)
        except RoomUnavailableError:
            pass

    threads = [threading.Thread(target=race, args=(i,)) for i in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1

    print("Meeting Scheduler verified!")
    _check_review_fixes()
