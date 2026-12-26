# Singleton Pattern (Creational)

## 1. In one minute
The Singleton pattern ensures a class has **at most one instance** in a process and provides a global access point to it. While famous from the Gang of Four book, in modern backend engineering and Python specifically, a **global Singleton is often an anti-pattern** because it hides dependencies and leaks mutable state between tests; in most cases, you should create one instance at startup and pass it via **Dependency Injection** (or use a Python module directly).

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Singleton controls instantiation itself. In Python, there are three idiomatic ways to achieve a single instance—and one major trap to avoid:

1. **Module-level instance (most Pythonic)**: Python caches imported modules in `sys.modules`, so a module-level object (`default_registry = MetricsRegistry()`) is naturally initialized once on first import (protected by Python's per-module import lock).
2. **Metaclass Singleton (`SingletonMeta` in [pattern.py](./pattern.py))**: Overrides `__call__` with double-checked locking and a per-class `threading.Lock` so:
   - `super().__call__(*args, **kwargs)` runs `__new__` and `__init__` **exactly once**.
   - Instances are stored in `_instances[cls]` so separate singleton classes (`AppConfig` vs. `MetricsRegistry`) never collide.
   - If `__init__` raises (`SingletonInitError`), nothing is stored in `_instances`, so a transient failure never poisons the process with a half-built singleton.
3. **Avoid naive `__new__`-only Singleton**: If you override `__new__` without guarding `__init__`, Python **calls `__init__` on every `AppConfig(...)` call**, silently overwriting fields on the existing singleton!

```mermaid
flowchart TD
    Call["AppConfig(settings)"] --> Fast{"In _instances[cls]?"}
    Fast -->|Yes| Ret[Return existing instance]
    Fast -->|No| Lock[Acquire per-class Lock]
    Lock --> Check{"Still absent?"}
    Check -->|No| Ret
    Check -->|Yes| Init["super().__call__() -> __new__ + __init__"]
    Init -->|raises| Unlock[Release lock; nothing cached]
    Init -->|ok| Save["Store in _instances[cls]"] --> Ret
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/09_singleton/pattern.py
```

---

## 3. Use cases
1. **Immutable process-wide configuration (`AppConfig`)**: Loading environment configuration once at startup and exposing a read-only `MappingProxyType` across modules.
2. **Hardware or OS-level single resources**: Managing a single logging sink (`logging.getLogger()`), process-wide metrics exporter, or driver handle to a unique local hardware device.
3. **Shared connection / thread pools (preferably injected as a "singleton lifetime")**: Creating one database connection pool per process at the composition root and injecting that same instance into every repository—getting the memory benefits of a single instance without global state.

---

## 4. When not to use it
- **Mutable business/domain state (shopping carts, user sessions, per-tenant caches)**: Global mutable singletons bleed User A's state into User B's request and break parallel unit tests.
- **Anywhere you want Dependency Inversion (DIP)**: Calling `DatabasePool.instance()` deep inside `OrderService` hides the dependency from `OrderService.__init__`, forcing ugly `reset_for_testing()` or monkey-patching in tests. Prefer **constructor injection** of a single shared instance created in `main()`.
- **Multi-process deployments (e.g., Gunicorn / Uvicorn workers)**: A Python Singleton is only single *per OS process*, not across processes or machines! For cluster-wide uniqueness (leader election, distributed locks), use an external coordinator (PostgreSQL advisory lock, Redis, etcd/ZooKeeper).

---

## 5. Trade-offs

| Approach | Thread-safe init | Test isolation | Hidden coupling | Fits Python best when |
| :--- | :--- | :--- | :--- | :--- |
| Composition Root + Constructor DI | Yes (created on main thread before serving) | Excellent (pass fresh fakes per test) | None | Default choice for services, DB pools, caches |
| Python module-level object | Yes (import lock) | Medium (requires monkey-patching or override) | Moderate | Read-only constants, stdlib loggers |
| `SingletonMeta` (lazy, locked) | Yes (double-checked per-class lock) | Poor unless `reset_for_testing()` is exposed | High | Lazy resource initialization when DI isn't feasible |
| Naive `__new__` without `__init__` guard | Broken (races + re-runs `__init__`) | Poor | High | Never — buggy pattern |

---

## 6. What goes wrong
1. **The `__new__` + `__init__` re-initialization trap**: Overriding only `__new__` returns the cached instance, and Python then immediately calls `__init__` on it again—wiping out counters or replacing configuration with a second caller's arguments!
   - *Fix*: Intercept creation in a metaclass `__call__` (so `super().__call__` runs only once) or skip `__init__` explicitly.
2. **One `_instance` attribute shared across subclasses**: Putting `_instance = None` on a base `Singleton` class without keying by `cls` causes `MetricsRegistry()` to return the cached `AppConfig` instance (or vice versa).
   - *Fix*: Store instances in a dict keyed by class (`_instances[cls]`).
3. **Caching a half-initialized object when `__init__` raises**: Storing `_instance` inside `__new__` *before* `__init__` finishes leaves a broken object permanently cached if `__init__` raises `SingletonInitError`!
   - *Fix*: Only assign `_instances[cls] = instance` *after* `super().__call__()` completes without raising.
4. **Confusing "single instance" with "thread-safe methods"**: Making `MetricsRegistry` a Singleton only makes *construction* thread-safe—its methods (`inc()`, `get()`) still race unless guarded by their own lock!
   - *Fix*: Either make the singleton's state deeply immutable (`MappingProxyType`, frozen dataclasses) or protect every mutating/reading method with an instance lock.

---

## 7. Interview questions

1. **Why do many senior engineers call Singleton an anti-pattern, and what do they use instead?**
   - *Answer*: Global Singletons are disguised global variables: they hide dependencies from constructor signatures, violate DIP, couple unrelated code, and leak mutable state across unit tests (causing order-dependent test failures). Instead, use **singleton lifetime via Dependency Injection**: construct one instance at the application's **Composition Root** (`main.py`) and pass it explicitly into constructors.
   - *Follow-up*: Is there any case where a process-wide singleton *is* appropriate? Yes—truly process-global, stateless or append-only infrastructure like Python's `logging` registry or immutable startup config.

2. **In Python, what subtle bug happens if you implement Singleton only in `__new__`?**
   - *Answer*: Whenever `MySingleton(arg)` is called and `__new__` returns an instance of `MySingleton`, Python automatically calls `__init__(instance, arg)` afterward—even if `__new__` returned an *already existing* instance! That silently re-runs `__init__` and overwrites fields on every call. Using `SingletonMeta.__call__` avoids this because `super().__call__()` runs only on the first creation.
   - *Follow-up*: What happens if the first call passes `AppConfig({"env": "prod"})` and a later call passes `AppConfig({"env": "staging"})`? In `SingletonMeta`, the later arguments are ignored and the original `"prod"` instance is returned—which can itself surprise callers! Documenting zero-arg `get_instance()` or failing on conflicting args avoids silent confusion.

3. **Why does `SingletonMeta` use a per-class lock instead of one global lock during `super().__call__()`?**
   - *Answer*: If `ClassA.__init__()` takes time or instantiates `ClassB()` internally, holding one global `SingletonMeta._lock` across `super().__call__()` would **deadlock** when `ClassA` constructs `ClassB`! Using `_meta_lock` only to fetch/create a per-class lock lets unrelated singletons initialize concurrently without deadlocking.
   - *Follow-up*: What if `ClassA.__init__()` creates `ClassB()` and `ClassB.__init__()` creates `ClassA()`? That is a circular dependency and will still deadlock—fix the architecture by breaking the cycle.

4. **Is a Python Singleton still unique when you deploy a FastAPI/Django app with 4 Gunicorn workers?**
   - *Answer*: No! Each Gunicorn worker is a separate OS process with its own memory space and its own Singleton instance. Relying on an in-memory Singleton for rate limits, distributed locks, or shared caches will silently fail to coordinate across the 4 workers—use Redis, PostgreSQL, or another external store for cross-process state.
   - *Follow-up*: What about `pickle` or `copy.deepcopy` on a Singleton? By default, unpickling or `deepcopy` can create a second instance unless you implement `__copy__`, `__deepcopy__`, and `__reduce__` to return the singleton.

5. **Does double-checked locking work in Python the way it broke in pre-Java-5 memory models?**
   - *Answer*: In standard GIL CPython, dict lookups (`_instances.get(cls)`) and object publication are serialized by the GIL, and in free-threaded CPython (3.13t/3.14t), built-in `dict` operations use internal locking/safe publication so reading `_instances.get(cls)` after `instance` is fully initialized (`super().__call__()` completed *before* dict assignment) never exposes a half-constructed object. Even so, keeping the fast-path read only *after* complete initialization is essential.
   - *Follow-up*: Why did we still test 20 threads behind a `threading.Barrier`? To prove that under maximum simultaneous contention, `__init__` executes strictly once and every thread observes the exact same object identity.
