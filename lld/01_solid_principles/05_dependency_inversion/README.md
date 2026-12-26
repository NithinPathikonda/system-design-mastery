# Dependency Inversion Principle (DIP)

## 1. In one minute
Formulated by Robert C. Martin (1996, *The Dependency Inversion Principle* / *Clean Architecture*), DIP has two rules:
1. **High-level business policy should not depend on low-level infrastructure details**; both should depend on abstractions (`Protocol`s).
2. **Abstractions should not depend on details**; details should depend on abstractions (owned by the high-level domain).

Instead of `OrderProcessor` directly instantiating `MySQLDatabase()` and `TwilioSMSGateway()` inside `__init__`, `OrderProcessor` defines the `OrderRepository`, `NotificationService`, and `Clock` contracts it needs, and concrete implementations are injected from a single **composition root** at startup.

---

## 2. How it works
Compare [bad_example.py](./bad_example.py) with [good_example.py](./good_example.py):
- **Violation (`bad_example.py`)**: High-level `OrderProcessor` imports and calls `MySQLDatabase()` and `TwilioSMSGateway()` directly. You cannot unit-test checkout without a live database and SMS API, and migrating MySQL → PostgreSQL forces edits inside core business logic.
- **Refactored (`good_example.py`)**: The dependency arrow is **inverted**:
  - The domain owns `OrderRepository`, `NotificationService`, `Clock`, `OrderRecord`, and domain errors (`DuplicateOrderError`, `PersistenceError`).
  - Low-level adapters (`SimulatedPostgresOrderRepository`, `InMemoryOrderRepository`, `RecordingNotificationService`) conform to those Protocols and translate driver errors into domain errors.
  - `build_processor(env)` acts as the **Composition Root**, wiring concrete details at the boundary of the app.

```mermaid
flowchart TD
    Root[Composition Root] --> Proc[OrderProcessor]
    Root --> Pg[SimulatedPostgresOrderRepository]
    Root --> Mail[RecordingNotificationService]
    Proc -->|depends on| RepoProto["OrderRepository (Protocol)"]
    Proc -->|depends on| NotifProto["NotificationService (Protocol)"]
    Pg -.->|implements| RepoProto
    Mail -.->|implements| NotifProto
```

Run both examples:
```bash
python3 lld/01_solid_principles/05_dependency_inversion/bad_example.py
python3 lld/01_solid_principles/05_dependency_inversion/good_example.py
```

---

## 3. Use cases
1. **Fast, deterministic unit testing of business logic**: Injecting `InMemoryOrderRepository`, `RecordingNotificationService`, and a fake `clock` lets thousands of tests run in milliseconds with zero Docker containers, zero sleeps, and zero flaky network calls.
2. **Hexagonal (Ports & Adapters) architecture**: Core domain services define "ports" (`OrderRepository`, `PaymentGateway`) while database drivers, queues, and third-party SDKs live in outer "adapters"—making storage migrations (e.g., MySQL -> PostgreSQL, SendGrid -> SES) localized to adapter modules.
3. **Time, randomness, and external LLM providers**: Injecting `clock: Callable[[], float]`, `random.Random(seed)`, or an `AgentModel` `Protocol` turns non-deterministic logic (rate limiters, circuit breakers, eval harnesses, agent executors) into repeatable, verifiable code.

---

## 4. When not to use it
- **Stable standard-library primitives or pure utility functions**: Do not inject a `MathProtocol` or `JsonSerializerProtocol` around `json.dumps` or `hashlib`—standard library pure functions are already fast, deterministic, and stable.
- **Simple CRUD scripts with no complex policy**: If an endpoint literally runs one SQL query and returns JSON with zero business rules, wrapping it in three layers of repositories and protocols adds indirection without helping tests or evolution.
- **Heavy DI frameworks when constructor injection suffices**: In Python, plain constructor arguments (`OrderProcessor(repo=..., notifier=...)`) wired in one `main.py` composition root are clearer and easier to debug than reflection-heavy auto-wiring containers.

---

## 5. Trade-offs

| Dimension | DIP + Constructor Injection | Hardcoded `self.db = MySQLDatabase()` |
| :--- | :--- | :--- |
| Unit testing speed & isolation | Milliseconds with in-memory fakes & fake clock | Requires live DB/network or fragile monkey-patching (`unittest.mock.patch`) |
| Swapping infrastructure | Change one line in Composition Root | Edit high-level domain classes |
| Traceability ("go to definition") | Jumps to `Protocol`; must look up wiring at Composition Root | Jumps straight to concrete class |
| Constructor ergonomics | Requires explicit wiring (can grow if class violates SRP) | Zero constructor args, hidden dependencies |

---

## 6. What goes wrong
1. **Confusing DIP with Dependency Injection (DI) or Inversion of Control (IoC)**: Injecting a concrete `MySQLDatabase` instance into `OrderProcessor.__init__(self, db: MySQLDatabase)` is *Dependency Injection*, **not** DIP—`OrderProcessor` still depends on the concrete low-level MySQL class!
   - *Fix*: Inject an **abstraction** (`OrderRepository` `Protocol`) owned by the high-level domain.
2. **Leaky abstractions ("Abstractions depending on details")**: Putting `def execute_sql(self, query: str)` or raising `psycopg2.errors.UniqueViolation` from `OrderRepository` violates DIP's second half—the abstraction still exposes PostgreSQL details.
   - *Fix*: Express the `Protocol` in domain terms (`save(order: OrderRecord)`, `get(order_id)`) and translate DB-specific exceptions into domain errors (`DuplicateOrderError`, `PersistenceError`).
3. **Hidden dependencies via global singletons / Service Locator**: Replacing `self.db = MySQLDatabase()` with `ServiceLocator.get("db")` inside `checkout()` hides dependencies from the constructor signature and breaks test isolation.
   - *Fix*: Declare every dependency explicitly in `__init__` and assemble the graph once in the Composition Root.
4. **Monkey-patching internals (`@patch("module.MySQLDatabase")`) instead of injecting dependencies**: Tests tied to private import paths break whenever you refactor files, even when behavior is unchanged.
   - *Fix*: Inject fakes through constructor parameters.

---

## 7. Interview questions

1. **What is the exact difference between Dependency Inversion (DIP), Dependency Injection (DI), and Inversion of Control (IoC)?**
   - *Answer*: **DIP** is the design *principle*: high-level policy and low-level details both depend on domain-owned abstractions. **DI** is the *technique* of passing dependencies into an object (via constructor, method, or property) instead of constructing them inside. **IoC** is the broader architectural *mechanism* where an outer framework or composition root controls wiring and lifecycle rather than the inner module pulling its own dependencies.
   - *Follow-up*: Can you do DI without DIP? Yes—injecting concrete `MySQLDatabase` is DI without DIP.

2. **Who should "own" the `OrderRepository` interface—the database package or the `OrderProcessor` domain package?**
   - *Answer*: The **high-level domain package** (`OrderProcessor`). If the database package owns the interface, every DB refactor ripples into the domain. When the domain owns the `Protocol`, the dependency arrow points *inward* from infrastructure adapters toward the domain—which is the "inversion" in Dependency Inversion.
   - *Follow-up*: Why is this effortless in Python? Because `typing.Protocol` is structural: `SimulatedPostgresOrderRepository` does not even need to inherit from `OrderRepository` to satisfy it cleanly.

3. **If a class ends up with 9 constructor parameters under DIP, is DIP at fault?**
   - *Answer*: No—a 9-argument constructor is DIP making a hidden **SRP violation** visible! A class that needs 9 collaborators is almost certainly doing too many jobs and should be split into smaller, cohesive services.
   - *Follow-up*: When might 4–5 parameters still be reasonable? In a thin top-level orchestrator (like an `LLMGateway` taking `providers`, `budget`, `routing`, `clock`, and `sleep`), where each collaborator owns a distinct concern.

4. **Why inject `clock: Callable[[], float] = time.time` instead of calling `time.time()` directly inside `OrderProcessor`?**
   - *Answer*: System time is an external, non-deterministic low-level detail just like a database or network socket. Injecting a `clock` with a sensible default (`time.time`) costs production callers nothing while letting tests verify TTL expiration, timestamps, and cooldowns instantaneously with zero `time.sleep()`.
   - *Follow-up*: What other hidden dependencies should you inject in SDE-III machine coding? `sleep`, random number generators (`random.Random(seed)`), ID generators, and approval callbacks.

5. **How does DIP interact with database transactions when `OrderProcessor` needs to save an order AND an outbox event atomically?**
   - *Answer*: Calling two separate repositories (`order_repo.save()` and `outbox_repo.save()`) with separate auto-committed connections breaks atomicity. Keep DIP clean without leaking SQL connections into domain logic by introducing a domain-level **Unit of Work** abstraction (`with uow:` exposing `uow.orders`, `uow.outbox`, and `uow.commit()`).
   - *Follow-up*: How do you test `OrderProcessor` when it uses a Unit of Work? Inject an `InMemoryUnitOfWork` whose `rollback()` discards staged writes if any step raises an exception.
