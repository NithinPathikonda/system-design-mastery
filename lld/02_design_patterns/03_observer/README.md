# Observer / Event-Bus Pattern (Behavioral)

## 1. In one minute
The Observer pattern lets one object (the **Subject** or **Publisher**) notify an open-ended list of dependent objects (**Observers** or **Subscribers**) whenever its state changes, without knowing who those subscribers are or what they do. When a live cricket score updates, the match publisher emits one `ScoreEvent`, and push notifications, caches, and analytics each react independently.

**Picture it**: Think of a local print newsletter that sends every new issue to everyone on its mailing list without knowing what readers do with it: the editor is the subject (publisher), each reader is an observer (subscriber), and each issue is an event. Adding or removing a reader changes only the mailing list, never how the editor writes the news.

**Where the picture stops**: at delivery. One reader taking hours to finish a paper never slows down anyone else's mailbox, whereas in a synchronous in-memory Observer loop a single slow or crashing subscriber delays or disrupts later ones unless you catch errors and push slow work off the caller's thread.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Observer decouples event producers from consumers:
- **Event value object** (`ScoreEvent`, frozen dataclass): immutable payload validated at construction so one observer cannot mutate the event seen by another observer.
- **Subject / Event Bus** (`MatchEventPublisher`): stores subscribers under a `threading.Lock`, scoped by `match_id` (or `None` for wildcard listeners).
- **Snapshot dispatch**: `notify(event)` copies the matching listeners into a snapshot under the lock, **releases the lock**, and calls each observer inside a `try/except`. It returns a `PublishReport` listing how many deliveries succeeded and every `ObserverFailure` that occurred.

```mermaid
flowchart LR
    P[Score Producer] -->|"notify(ScoreEvent)"| Bus[MatchEventPublisher]
    Bus -->|match: IND-AUS| Push[Push Notification Service]
    Bus -->|match: IND-AUS| Cache[Leaderboard Cache]
    Bus -->|wildcard: all matches| Analytics[Analytics Logger]
    Bus -->|PublishReport| P
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/03_observer/pattern.py
```

---

## 3. Use cases
1. **Live scoreboards and market-data feeds**: A single match or ticker update fans out to mobile push notifications, Redis cache invalidators, and historical analytics pipelines without coupling the scoring engine to any of them.
2. **Audit logging and domain events in registries/services**: A `ModelRegistry` emits `AuditEvent` records on every promotion or rollback so Slack alerts, compliance logs, and metrics dashboards can subscribe without editing core registry logic.
3. **UI and reactive state bindings**: Model updates trigger re-renders across multiple independent widgets (charts, tables, counters) subscribed to the same state slice.
4. **Lifecycle hooks in task/pipeline runners**: A DAG runner emits step-started/succeeded/failed events so progress bars, tracing exporters, and SLA monitors attach cleanly.

---

## 4. When not to use it
- **Strict request/response workflow with a single known consumer**: If `OrderService` must call `InventoryService.reserve()` and fail the HTTP request if stock is unavailable, call `InventoryService` directly—hiding required control flow behind an event bus makes debugging and transaction boundaries harder.
- **Cross-service durability or retry guarantees are required**: An in-process Observer loses undelivered events if the process crashes and blocks the publisher if a subscriber is slow. Use a durable message broker (Kafka, SQS, RabbitMQ) with an outbox pattern across service boundaries.
- **Deep cascading event chains**: When Observer A emits Event 2 which triggers Observer B which emits Event 3, execution order becomes opaque and cyclic loops are easy to introduce. Prefer an explicit orchestrator (**Mediator** or state machine).

---

## 5. Trade-offs

| Dimension | Synchronous In-Process Observer | Asynchronous Queue / Broker Pub-Sub | Direct Method Calls |
| :--- | :--- | :--- | :--- |
| Producer-consumer coupling | Low — producer knows only event type | Very low — decoupled in space and time | High — producer imports every consumer |
| Publisher latency impact | Slow subscriber delays `notify()` | Isolated — publisher returns after enqueue | Slow call delays caller |
| Delivery guarantee | In-memory only; lost on crash | Durable with retries / DLQ | Immediate in-call result / exception |
| Debugging & stack traces | Straightforward within one call stack | Harder — needs correlation IDs | Easiest |
| Ordering | Deterministic (registration order) | Partition-ordered only | Deterministic |

---

## 6. What goes wrong
1. **One raising observer aborts notification for all remaining observers**: A plain `for obs in self._observers: obs(event)` stops on the first exception, starving downstream observers—while a bare `except Exception: pass` silently hides a broken subscriber.
   - *Fix*: Catch per-observer exceptions, keep delivering to remaining observers, and return a `PublishReport` (or invoke an error sink/metric) so failures stay visible.
2. **Mutating the subscriber list during iteration (or deadlocking on re-entrancy)**: If a one-shot observer calls `unsubscribe(self)` inside its callback while iterating directly over `self._observers`, Python shifts indices and skips the next observer. If `_lock` is held across callbacks, the re-entrant `unsubscribe()` deadlocks.
   - *Fix*: Copy matching observers into a snapshot under `_lock`, release `_lock`, and iterate over the snapshot.
3. **Memory leaks from forgotten subscriptions ("lapsed listener" problem)**: Long-lived publishers keep strong references to short-lived observer objects that never call `unsubscribe()`, preventing garbage collection.
   - *Fix*: Return a disposable subscription token (or context manager) that unsubscribes on exit, or use `weakref.WeakMethod` / `WeakSet` when lifecycle is owned externally.
4. **Mutable event payloads**: Passing a mutable `dict` to three observers lets Observer 1 mutate fields in place before Observer 2 reads them.
   - *Fix*: Pass immutable value objects (`@dataclass(frozen=True)`).

---

## 7. Interview questions

1. **What happens in your Observer implementation if an observer throws an exception or calls `unsubscribe()` during `notify()`?**
   - *Answer*: `notify()` snapshots the subscriber list under a lock, releases the lock, and wraps each callback in `try/except`. A raising observer is recorded in `PublishReport.failures` without blocking healthy observers, and a re-entrant `unsubscribe()` mutates the live registry safely without deadlocking or skipping the next observer in the current snapshot.
   - *Follow-up*: What if a subscriber that unsubscribes itself must *never* be called again even if another thread already snapshotted it? For strict cancellation, check a thread-safe `cancelled` flag inside the subscriber or serialize delivery per subscriber.

2. **How is the Observer pattern different from Pub-Sub (e.g., Kafka / Redis Pub-Sub)?**
   - *Answer*: Classic GoF Observer has subscribers register directly with the Subject in the same process (usually synchronous). Pub-Sub inserts an intermediary **broker/event bus** between publishers and subscribers so neither knows the other exists, supporting topic filtering, async fan-out, and (with brokers like Kafka) durable replay across processes.
   - *Follow-up*: When would you upgrade an in-process Observer to a distributed broker? When slow consumers shouldn't block request latency, when events must survive process crashes, or when consumers live in separate services.

3. **How do you prevent a single slow observer (e.g., a 5-second webhook) from slowing down the publisher?**
   - *Answer*: Move slow or I/O-bound observers off the publisher's thread onto a bounded `ThreadPoolExecutor` or bounded per-subscriber queue with a backpressure policy (drop oldest, shed load, or spill to a durable queue). Never spawn an unbounded number of threads per event.
   - *Follow-up*: If you dispatch asynchronously on a thread pool, what happens to event ordering? Events for the same `match_id` can arrive out of order unless you route all events for a given `match_id` to the same single-threaded worker shard (keyed partitioning).

4. **Explain the "lapsed listener" memory leak in Observer and how to fix it in Python.**
   - *Answer*: Because the Subject holds strong references to subscribed callbacks (and bound methods hold a strong reference to `self`), short-lived UI/request objects stay alive in memory forever if they forget to `unsubscribe()`. Fix it with explicit unsubscribe tokens (`with bus.subscription(cb): ...`) or `weakref.WeakMethod` (watching out for lambdas/closures, which get collected immediately if weakly referenced).
   - *Follow-up*: Why does `weakref.ref(obj.method)` return a dead reference immediately in Python? Because `obj.method` creates a temporary bound-method wrapper on attribute lookup; you must use `weakref.WeakMethod(obj.method)` instead.

5. **Push vs. Pull Observer: which should you use?**
   - *Answer*: In **push** (shown in `pattern.py`), the Subject passes an immutable `ScoreEvent` snapshot directly to observers, keeping observers decoupled from the Subject's internals and thread-safe. In **pull**, the Subject only signals "changed" and observers query the Subject for what they need—useful when payloads are huge and different observers need different slices, at the cost of tighter coupling and possible read inconsistency if state changes again before the pull.
   - *Follow-up*: What risk appears if you push a mutable object? One observer can silently corrupt the payload seen by downstream observers; always push frozen/immutable snapshots.
