# Decorator Pattern (Structural)

## 1. In one minute
The Decorator pattern wraps an object inside another object that implements the **exact same interface**, adding behavior before or after forwarding each call. You can stack independent layers—such as caching, metrics, retries, or compression—at runtime in any combination, instead of creating a subclass for every permutation (`CachedTimedCompressedDataService`).

**Picture it**: Think of sliding a letter into a waterproof pouch and then into a tamper-evident tracking envelope before mailing it: the letter is the core object, each outer sleeve is a decorator that adds one capability, and the post office still handles the wrapped result through the exact same "mailable parcel" interface. You can mix and match sleeves at send time instead of stocking a separate custom envelope for every combination.

**Where the picture stops**: at ordering and inspection. In software, wrapping order changes the actual behavior (such as caching before versus after compression), and peeling through many nested wrappers makes stack traces and type checks harder to follow.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Decorator relies on composition rather than inheritance:
- **Component interface** (`DataService` `Protocol`): defines `fetch_data(request: DataRequest) -> str`.
- **Concrete component** (`SlowDatabaseService`): performs the core work.
- **Concrete decorators** (`CachingDecorator`, `MetricsTimingDecorator`): each holds a `self._wrapped: DataService` reference, conforms to `DataService`, and adds one cross-cutting concern before/after delegating to `self._wrapped.fetch_data(request)`.

```mermaid
flowchart LR
    C[Caller] --> M[MetricsTimingDecorator]
    M --> Cache[CachingDecorator]
    Cache -->|cache miss| DB[SlowDatabaseService]
    Cache -.->|cache hit| M
```

**Wrapping order matters**:
- `MetricsTimingDecorator(CachingDecorator(db))` records latency for **every** call (both cache hits and cache misses).
- `CachingDecorator(MetricsTimingDecorator(db))` records metrics **only on cache misses** (measuring upstream DB latency).

Note the distinction in Python: **Python's `@decorator` syntax** wraps functions or classes at definition time (`functools.lru_cache`, `@login_required`), whereas the **GoF Decorator pattern** wraps object instances at runtime behind a shared interface. Both share the same core idea—transparently adding behavior without altering the wrapped target.

Run the reference implementation:
```bash
python3 lld/02_design_patterns/04_decorator/pattern.py
```

---

## 3. Use cases
1. **Cross-cutting service layers (caching, metrics, retries, circuit breaking)**: Wrapping a `DataService` or `HTTPClient` with `MetricsTimingDecorator` and `CachingDecorator` keeps business logic free of observability and caching boilerplate.
2. **Stream and I/O pipelines**: Python's `io` module (`io.BufferedReader(io.FileIO(...))`, `gzip.GzipFile(fileobj=...)`) and Java's `BufferedInputStream(GZIPInputStream(FileInputStream(...)))` compose buffering, compression, and encryption over one stream interface.
3. **HTTP / gRPC client and server middleware**: Adding authentication headers, request IDs, timeouts, and structured logging around a core transport interface.
4. **Composable pricing / text formatting rules**: Stacking add-ons (e.g., gift wrap + express insurance on an order, or bold + italic renderers) when multiple features apply simultaneously.

---

## 4. When not to use it
- **You want to pick *one* algorithm, not layer several**: If only one pricing rule runs at a time, use **Strategy** instead of wrapping objects.
- **You need to control access, lazy-load, or represent a remote object with a fixed policy**: While structurally similar to Decorator, **Proxy** usually manages the target's lifecycle or enforces access control rather than letting callers freely stack arbitrary layers.
- **Deep stacks obscure debugging or identity**: Wrapping 7+ layers makes stack traces noisy, breaks `isinstance(svc, SlowDatabaseService)` checks, and causes subtle ordering bugs if layers interact implicitly. For complex HTTP pipelines, an ordered middleware list (**Chain of Responsibility**) is often easier to inspect.

---

## 5. Trade-offs

| Dimension | Decorator Composition | Inheritance (`CachedTimedDB`) | Hardcoded inside `SlowDatabaseService` |
| :--- | :--- | :--- | :--- |
| Adding N independent features | N classes, composable at runtime | Up to 2^N subclasses (combinatorial explosion) | 1 bloated class violating SRP |
| Wrapping order control | Explicit at wiring time | Frozen in MRO | Hardcoded in method body |
| Debugging & stack depth | Deeper stack traces; order mistakes possible | Shallow call stack | Easiest to step through |
| Runtime toggle (feature flags) | Wrap or omit layer at startup/per tenant | Cannot toggle without new class | Requires `if` flags throughout core code |

---

## 6. What goes wrong
1. **Swallowing or skipping telemetry on exceptions**: Writing `res = wrapped.fetch_data(req); record_metric(...)` without `try/finally` means failed requests disappear from latency and error dashboards—a broken upstream looks healthy.
   - *Fix*: Record elapsed time and `ok=False` inside a `finally` block while letting the exception propagate.
2. **Unbounded cache growth and cross-tenant collisions**: A plain `dict` inside `CachingDecorator` grows until OOM, and concatenating strings (`f"{tenant}{key}"`) causes `("a", "bc")` to collide with `("ab", "c")`.
   - *Fix*: Bound the cache (LRU + TTL), key by structured tuples `(tenant_id, key)`, and never cache exceptions.
3. **Holding the cache lock during the upstream call**: Wrapping `self._wrapped.fetch_data(req)` inside `with self._lock:` serializes every cache miss across all keys behind one slow database call.
   - *Fix*: Acquire `_lock` to check the cache, release `_lock` during `self._wrapped.fetch_data(req)`, then re-acquire `_lock` to store the result.
4. **Wrong layer order**: Placing `RetryDecorator` outside `CachingDecorator` is redundant on hits, while placing `TimeoutDecorator` inside vs. outside `RetryDecorator` changes whether the timeout applies per attempt or across all retries.
   - *Fix*: Document the intended stack from outermost to innermost and assert the order in tests.

---

## 7. Interview questions

1. **How are Decorator, Proxy, and Adapter different when all three wrap another object?**
   - *Answer*: **Adapter** changes the interface (makes A look like B). **Decorator** keeps the same interface and lets callers stack additional responsibilities dynamically. **Proxy** keeps the same interface too, but controls access to or manages the lifecycle of the subject (lazy init, auth, remote RPC, rate limiting) rather than arbitrary caller-driven layering.
   - *Follow-up*: Could you combine Adapter and Decorator? Yes—adapt a third-party SDK to your `DataService` Protocol first, then wrap the adapter with `CachingDecorator` and `MetricsTimingDecorator`.

2. **Why does Decorator wrapping order matter? Give a concrete production bug caused by reversing two decorators.**
   - *Answer*: Reversing `TimeoutDecorator(RetryDecorator(client))` vs. `RetryDecorator(TimeoutDecorator(client))` changes the failure budget completely: the first enforces one total deadline across all retries, while the second gives each retry its own full timeout (multiplying tail latency by `max_attempts`). Similarly, `Metrics(Cache(DB))` measures total caller latency including cache hits, while `Cache(Metrics(DB))` measures only DB misses.
   - *Follow-up*: How do you prevent engineers from wiring decorators in the wrong order? Provide a single builder/factory helper at the composition root that assembles the standard stack in a tested order.

3. **How is Python's `@decorator` syntax related to the GoF Decorator pattern?**
   - *Answer*: Python's `@dec` syntax is syntactic sugar for `fn = dec(fn)` applied to functions or classes at definition time (for example, `functools.wraps` around a function). GoF Decorator wraps object instances at runtime using a shared interface (`DataService`), allowing different instances of the same class to have different layers (e.g., tenant A gets caching, tenant B does not).
   - *Follow-up*: Why should function decorators in Python use `@functools.wraps(func)`? Without it, `__name__`, `__doc__`, `__annotations__`, and `__wrapped__` are overwritten by the inner wrapper function, breaking introspection, logging, and documentation tools.

4. **In `CachingDecorator`, if two threads miss the cache for the exact same key at the exact same millisecond, what happens?**
   - *Answer*: Because we release `_lock` before calling the wrapped DB (to avoid blocking unrelated keys), both threads will call the upstream DB simultaneously—a **cache stampede** (thundering herd) on that key.
   - *Follow-up*: How do you fix single-key stampedes without blocking other keys? Use **single-flight (request coalescing)**: store a per-key `threading.Event` (or `Future`) in an `_in_flight` dict under `_lock`; only the first thread fetches from the DB while concurrent callers for the same key wait on that key's event outside the global lock.

5. **Why does `isinstance(instrumented_service, SlowDatabaseService)` fail with Decorator, and why is that usually a good sign?**
   - *Answer*: `instrumented_service` is a `MetricsTimingDecorator`, not a `SlowDatabaseService`. Code that checks concrete types breaks polymorphism; callers should depend only on the `DataService` `Protocol`.
   - *Follow-up*: What if a framework legitimately needs to inspect the underlying component? Expose an explicit read-only property or metadata interface on the `Protocol` rather than unwrapping internals via `isinstance`.
