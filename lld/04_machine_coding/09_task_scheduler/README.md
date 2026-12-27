# Machine Coding: Task Scheduler / Cron Engine
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Sleep until exactly the right moment, but wake up at once if an earlier job arrives.
- **Picture it**: A night guard with a list sorted by time and one alarm clock, set for the first job. If somebody brings a job that is due earlier, they wake the guard, and the alarm is set again.
- **Key idea**: The list is a *heap*, so the next job is always on top. The alarm is a *condition variable* with a time limit: it wakes up when the time is over or when somebody calls. A repeating job is planned again only after it has finished.
- **Why the simple way fails**: Look at all jobs once a second. A job can start almost a second late, and with *100,000* jobs you read the whole list 86,400 times a day, mostly for nothing.
- **Remember**: "Sleep until the first job is due, and let a new earlier job wake the sleeper."

---

## 1. Functional Requirements (FR)
- Schedule one-off tasks with delay `schedule_after(delay, task)`.
- Schedule recurring cron jobs `schedule_cron(expression, task)`.
- Execute tasks using a pool of worker threads.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Thread-safe PriorityQueue ordered by execution timestamp.
- Workers sleep efficiently using Condition Variable without busy waiting.

---

## 3. Recommended Design Patterns
- Heap ordered by due time, with a condition variable instead of polling
- Strategy: a `Schedule` decides the next run (once, interval, cron)
- A job is rescheduled after it finishes, so it never overlaps itself

---

## 4. Edge Cases to Cover
- A worker sleeps until a task in 30 seconds and a new one is due now: it wakes up at once.
- A task raises an error: the worker lives on, and a repeating task runs again.
- A slow repeating task never overlaps itself, and missed times are skipped.
- A cancelled task does not run, even if it is already in the heap.
- Shutdown lets running tasks finish and drops those that have not started.
- Cron: when both day fields are set, a day matches if **either** fits. Sunday is 0 or 7.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Job`, `Schedule`, questions | Ask: may runs overlap, and what about missed ones? |
| 10–30 | Heap, condition and one worker | Sleep until the first due time, never in a loop of short sleeps |
| 30–40 | More workers | A worker that takes a task wakes another one to watch the next |
| 40–50 | `Every`, cancel, shutdown | Plan the next run only after this one ends |
| 50–60 | Cron, if there is time | Explain the fields and write `*` and lists first |

| Operation | Cost | Why |
|---|---|---|
| Add or take a task | O(log n) | For `n` waiting tasks |
| Cancel | O(1) | It is only marked, and skipped when it reaches the top |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/09_task_scheduler/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **How does a sleeping worker notice an earlier task?**
   It waits on a condition with a timeout equal to the time until the earliest task. Adding a task notifies it, and it looks at the top of the heap again.
2. **The process was down for an hour. What happens to missed runs?**
   In memory, everything is lost. With stored schedules you choose a policy per job: skip missed runs, run once, or run all. If a job is only late, this code skips to the next future run instead of running a burst.
3. **How would you run this on several machines?**
   Store jobs in a database. Workers claim due jobs with a lease, renew it while running, and carry a fencing token so a slow worker cannot finish a job that was given to someone else. Make jobs idempotent.
4. **What is difficult about cron and local time?**
   When clocks change, 02:30 can happen twice or not at all. Run in UTC, as here, or store the time zone and define what happens in both cases.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class TaskScheduler {
        +schedule_after(delay_s, task) Job
        +schedule_every(interval_s, task) Job
        +schedule_cron(expression, task) Job
        +shutdown()
    }
    class Job {
        +Task task
        +Schedule schedule
        +cancel()
    }
    class Schedule {
        <<interface>>
        +next_run(after) float
    }
    class Once {
        +next_run(after) float
    }
    class Every {
        +float interval_s
        +next_run(after) float
    }
    class Cron {
        +next_run(after) float
    }
    TaskScheduler "1" o-- "many" Job : heap by due time
    Job --> Schedule
    Schedule <|.. Once
    Schedule <|.. Every
    Schedule <|.. Cron
```

### What each worker thread does
```mermaid
flowchart TD
    A["lock, look at the top of the heap"] --> B{"anything there?"}
    B -->|no| W["wait until notified"] --> A
    B -->|yes| C{"cancelled?"}
    C -->|yes| D["remove it"] --> A
    C -->|no| E{"due now?"}
    E -->|no| F["wait until it is due, or until notified"] --> A
    E -->|yes| G["remove it, wake another worker, unlock"]
    G --> H["run the task"]
    H --> I{"has a next run?"}
    I -->|yes| J["put it back in the heap"] --> A
    I -->|no| A
```

**Say while drawing:** Workers sleep and never poll. A new earlier task wakes one of them. A job goes back into the heap only after it finishes, so it never overlaps itself.
