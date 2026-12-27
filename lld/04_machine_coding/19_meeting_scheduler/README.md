# Machine Coding: Meeting Room & Calendar Scheduler
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Manage meeting rooms with capacities and amenities (e.g., whiteboard, projector, video conferencing).
- Book a room for a half-open time interval `[start_s, end_s)` with organizer and participants, either for an explicit `room_id` or automatically chosen by a pluggable `RoomSelectionStrategy`.
- Support all-or-nothing recurring bookings (`DAILY` / `WEEKLY`) where any single conflicting occurrence rejects the entire series.
- Support atomic `reschedule()` (including shifting a meeting into an interval that overlaps its own previous time slot in the same room), `cancel()`, and attendee `rsvp()`.
- Compute `find_common_free_slots()` across a set of participants and available rooms within a search window using interval merging.
- Send booking/reschedule/cancellation notifications to participants via decoupled channels.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic check-and-book**: checking room availability via binary search (`bisect`) and inserting the booking happen inside a single locked step so concurrent callers can never double-book a room.
- **No user code under lock**: custom `RoomSelectionStrategy` selection and `NotificationChannel` delivery execute strictly outside the scheduler lock; if a concurrently chosen room is taken during strategy execution, the scheduler cleanly re-checks and retries with remaining candidates.
- **Idempotent booking**: retrying `book(..., idempotency_key=...)` returns the original `Meeting` without reserving a second room; reusing the key with different details raises `IdempotencyConflictError`.
- **Fault-isolated notifications**: an email/calendar invite failure or timeout never fails or rolls back an already-committed booking.
- **Atomic reschedule & recurring series**: failing mid-operation leaves the previous booking or calendar completely unchanged.

---

## 3. Recommended Design Patterns
- **Strategy Pattern**: `RoomSelectionStrategy` (`SmallestFitRoomStrategy` minimizes wasted capacity) runs outside the lock and is validated atomically on commit.
- **Observer / Notification Channel**: pluggable `NotificationChannel` delivers invites outside the lock with error isolation.
- **Sorted Interval Index (`bisect`)**: per-room sorted intervals give `O(log M)` conflict detection instead of `O(M)` linear scans.

---

## 4. Edge Cases to Cover
- Back-to-back meetings `[10:00, 11:00)` and `[11:00, 12:00)` do NOT conflict (half-open intervals).
- Rescheduling a meeting from `[10:00, 11:00)` to `[10:30, 11:30)` in the same room succeeds without conflicting with its own old slot; rescheduling into a truly conflicting slot leaves the original `[10:00, 11:00)` booking intact.
- Recurring series where occurrence #3 conflicts rolls back cleanly so occurrences #1 and #2 are never booked.
- Retrying `book(..., idempotency_key="req-1")` returns the same `Meeting` without booking a second room; different payload with `"req-1"` raises `IdempotencyConflictError`.
- Custom `RoomSelectionStrategy` throwing `TimeoutError` or `RuntimeError` runs outside the lock and leaves the scheduler healthy for later bookings.
- Failing notification channel does not fail `book()`, `reschedule()`, or `cancel()`.
- 40 concurrent threads racing to book the only eligible room for overlapping slots: exactly one wins.

---

## 5. Follow-Up Interview Questions
1. **Why use half-open intervals `[start, end)` instead of closed `[start, end]`?**
   With half-open intervals, two intervals `[a, b)` and `[c, d)` overlap if and only if `a < d and c < b`, so back-to-back meetings `[9:00, 10:00)` and `[10:00, 11:00)` cleanly share the boundary without off-by-one hacks.
2. **How do you handle race conditions if a `RoomSelectionStrategy` runs outside the lock?**
   Snapshot currently free eligible rooms under lock, invoke the strategy outside the lock to pick a room, then re-acquire the lock and verify the chosen room is still free before inserting. If another thread grabbed that room in the meantime, loop and re-snapshot remaining candidates until one succeeds or none remain.
3. **How would you implement room bookings durably in PostgreSQL?**
   Use a PostgreSQL `tstzrange` column with a GiST `EXCLUDE USING gist (room_id WITH =, slot WITH &&) WHERE (status = 'CONFIRMED')` constraint (with the `btree_gist` extension, needed for `room_id WITH =`) so the database itself enforces zero overlapping active bookings per room even across distributed app servers.
4. **How does `find_common_free_slots()` work at scale?**
   Collect all busy intervals for the target participants (and rooms) clipped to the query window, sort by start time, merge overlapping busy intervals in `O(K log K)`, and emit the complementary gaps whose duration is at least `duration_s`.

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/19_meeting_scheduler/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class MeetingScheduler {
        +add_room(room)
        +book(title, organizer_id, interval, participants) Meeting
        +book_recurring(title, organizer_id, first_interval, frequency, count) list
        +reschedule(meeting_id, actor_id, new_interval) Meeting
        +cancel(meeting_id, actor_id) Meeting
        +rsvp(meeting_id, participant_id, status) Meeting
        +find_common_free_slots(participants, window, duration_s) list
    }
    class RoomSelectionStrategy {
        <<interface>>
        +select(candidates, attendee_count) Room
    }
    class SmallestFitRoomStrategy {
        +select(candidates, attendee_count) Room
    }
    class _RoomCalendar {
        +is_free(interval) bool
        +add(interval, meeting_id)
        +remove(interval, meeting_id)
    }
    class _MeetingRecord {
        +MeetingState state
        +snapshot() Meeting
    }
    class Room {
        +str room_id
        +int capacity
        +frozenset amenities
    }
    class TimeInterval {
        +int start_s
        +int end_s
        +overlaps(other) bool
    }
    class Meeting {
        +str meeting_id
        +str title
    }
    MeetingScheduler --> RoomSelectionStrategy
    RoomSelectionStrategy <|.. SmallestFitRoomStrategy
    MeetingScheduler "1" *-- "many" _RoomCalendar
    MeetingScheduler "1" *-- "many" _MeetingRecord
    _RoomCalendar --> Room
    _RoomCalendar o-- TimeInterval : sorted by start
    _MeetingRecord ..> Meeting : read-only copy
```

### Booking when no room is named
```mermaid
sequenceDiagram
    actor U as Organizer
    participant S as MeetingScheduler
    participant R as RoomSelectionStrategy
    U->>S: book(title, organizer, interval, people)
    loop until a room is taken
        Note over S: lock, list free rooms that fit, unlock
        alt none
            S--xU: RoomUnavailableError
        else some
            S->>R: select(candidates, attendees)
            R-->>S: Room
            Note over S: lock, is it still free? If yes, book it
        end
    end
    S-->>U: Meeting
    Note over S: notifications go out after the lock
```

**Say while drawing:** The strategy is caller code, so it runs without the lock. That is why the room must be checked again before booking it.
