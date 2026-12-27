# Factory & Abstract Factory Patterns (Creational)

## 1. In one minute
Factory patterns separate **creating** an object from **using** it, so callers depend on an interface (`Notifier`) instead of concrete classes (`EmailNotifier`, `SMSNotifier`). A **Factory Method / Registry** creates one product chosen by key or subclass, while an **Abstract Factory** creates a whole **family of compatible products** (such as a `ProdNotifier` paired with a `ProdReceiptVerifier`) so mismatched implementations can never be wired together.

**Picture it**: Think of a camera rental counter where you ask for a setup by name instead of matching mount threads yourself: the counter is the factory, the camera controls you know how to operate are the interface, handing you the one lens you asked for is a simple factory or Factory Method, and handing you a matched camera body, compatible lens, and battery together is an Abstract Factory. You can switch brands at the counter without relearning how to take a photo, and incompatible parts never get mixed.

**Where the picture stops**: with simple objects. Unlike physical gear that needs expert matching, putting a factory in front of a plain class that only ever has one implementation just adds extra layers and hides what is really being built.

---

## 2. How it works
The Gang of Four (*Design Patterns*, 1994) distinguishes two closely related creational patterns, and modern Python adds a third pragmatic variant:
- **Factory Registry (Simple Factory / Plugin Registry)**: A `NotifierFactory` maps normalized string keys (`"email"`, `"sms"`, `"slack"`) to callables (`Callable[[], Notifier]`). Concrete classes register via a decorator (`@default_factory.register("email")`), eliminating central `if/elif` chains.
- **Factory Method**: A base creator class defines a template workflow and delegates object creation to a `create_product()` method overridden by subclasses.
- **Abstract Factory**: A `NotificationToolkitFactory` `Protocol` exposes multiple factory methods (`create_notifier()`, `create_verifier()`). Concrete factories (`ProdNotificationFactory`, `SandboxNotificationFactory`) guarantee every created object belongs to the same environment family.

```mermaid
classDiagram
    class NotifierFactory {
        -Dict _registry
        -Lock _lock
        +register(channel_type)
        +create(channel_type) Notifier
    }
    class Notifier {
        <<Protocol>>
        +send(recipient, message) DeliveryReceipt
    }
    class NotificationToolkitFactory {
        <<Protocol>>
        +create_notifier() Notifier
        +create_verifier() ReceiptVerifier
    }
    class ProdNotificationFactory {
        +create_notifier() ProdNotifier
        +create_verifier() ProdReceiptVerifier
    }
    class SandboxNotificationFactory {
        +create_notifier() SandboxNotifier
        +create_verifier() SandboxReceiptVerifier
    }
    NotifierFactory ..> Notifier : creates
    NotificationToolkitFactory <|.. ProdNotificationFactory
    NotificationToolkitFactory <|.. SandboxNotificationFactory
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/02_factory/pattern.py
```

---

## 3. Use cases
1. **Multi-channel notification dispatch**: Configuration specifies `"email"`, `"sms"`, or `"slack"` per alert rule; `NotifierFactory.create(channel)` returns the matching `Notifier` without the alert engine importing provider SDKs.
2. **Environment or cloud-provider families (Abstract Factory)**: Switching a service between AWS (`S3Store` + `SQSQueue` + `KMSigner`) and local development (`LocalFileStore` + `InMemoryQueue` + `MockSigner`) requires all components to match; an Abstract Factory prevents accidentally combining an S3 store with a mock signer.
3. **File/protocol parsers and codecs**: Choosing `JSONParser`, `ParquetParser`, or `CSVParser` from a MIME type or file extension using a plugin registry so new formats register themselves without editing the ingestion service.
4. **Domain object creation in LLD interviews (Parking Lot, Ride-Hailing)**: Constructing `Car`, `Motorcycle`, or `Truck` (or `StandardRide` vs. `PoolRide`) with validated defaults from incoming request DTOs.

---

## 4. When not to use it
- **Only one concrete implementation exists**: Writing `UserFactory` when there is only `User` adds boilerplate with zero decoupling benefit. Construct `User(...)` directly until a second implementation or complex wiring actually appears.
- **Construction requires many optional parameters and step-by-step validation**: Factories take a fixed signature; if an object has 8 optional fields and cross-field constraints, use the **Builder** pattern instead.
- **You want automatic dependency graph wiring across an entire application**: Hand-rolled factories become noisy when objects need deep transitive dependencies. Use explicit **Dependency Injection** (passing pre-built collaborators into constructors at the composition root).

---

## 5. Trade-offs

| Dimension | Direct Construction (`EmailNotifier()`) | Factory Registry | Abstract Factory |
| :--- | :--- | :--- | :--- |
| Coupling to concrete classes | High — every caller imports concrete classes | Low — callers depend only on `Protocol` + key | Low — callers depend on family `Protocol` |
| Adding a new concrete type | Must edit every caller's `if/elif` | Register one new class (OCP) | Easy to add a new *family*; hard to add a new *product method* to all factories |
| Family consistency | Caller can easily mix Prod + Sandbox | Not enforced across multiple products | Enforced structurally by the factory interface |
| Discoverability / static checks | Simple to trace in IDE | Dynamic keys can fail at runtime if module wasn't imported | Fully checked by static type checkers |

---

## 6. What goes wrong
1. **Silent overwrite of duplicate keys**: Writing `registry[key] = builder` blindly lets a second plugin silently hijack `"email"` (or `"EMAIL"` vs `"email"`).
   - *Fix*: Normalize keys (`strip().lower()`), reject blank keys, and raise `DuplicateRegistrationError` unless `allow_override=True` is explicitly requested.
2. **Decorator registration never runs because the module was never imported**: In Python, `@factory.register("slack")` executes at module import time. If nothing imports `slack_notifier.py`, `create("slack")` fails with `UnknownProductError`.
   - *Fix*: Import plugin modules explicitly at the application's startup/composition root, or discover plugins via `importlib.metadata.entry_points()`.
3. **Global class-level registry leaks across tests**: A single module-level dict mutated by tests causes order-dependent test failures.
   - *Fix*: Make `NotifierFactory` an instantiable class so tests create clean, isolated registries instead of mutating global state.
4. **Holding the registry lock while calling the constructor**: If `builder()` performs I/O (opening a connection) or recursively calls `create()`, holding `_lock` during `builder()` blocks other threads or deadlocks.
   - *Fix*: Look up `builder` under `_lock`, release `_lock`, and call `builder()` outside the lock.

---

## 7. Interview questions

1. **What is the difference between Simple Factory, Factory Method, and Abstract Factory?**
   - *Answer*: A **Simple Factory** (or registry) is a single function/class that returns one product based on an input parameter. **Factory Method** uses inheritance so subclasses override a creation hook (`create_product()`) inside a base workflow. **Abstract Factory** is an interface with multiple creation methods that return a **coherent family** of related products.
   - *Follow-up*: Which one do you reach for first in Python? Usually a **Factory Registry** (dict mapping keys to callables) for single products, and **Abstract Factory** when two or more collaborators must match (e.g., Prod vs. Sandbox or AWS vs. GCP).

2. **How does a self-registering decorator factory follow the Open/Closed Principle, and what is its hidden pitfall in Python?**
   - *Answer*: Adding a new channel (`PagerDutyNotifier`) only requires writing a new class decorated with `@factory.register("pagerduty")`—existing factory code is never edited. The pitfall is **import side effects**: Python only runs the decorator when that file is imported, so forgetting to import the module makes the plugin vanish at runtime.
   - *Follow-up*: How do large Python libraries solve plugin discovery without manual imports? Using `importlib.metadata.entry_points(group=...)` declared in `pyproject.toml`.

3. **Why is adding a new *product* to an Abstract Factory painful, while adding a new *family* is easy?**
   - *Answer*: Adding a new family (`StagingNotificationFactory`) is just one new class implementing `NotificationToolkitFactory`. Adding a new product method (e.g., `create_template_renderer()`) forces you to modify the `NotificationToolkitFactory` interface and *every* concrete factory subclass.
   - *Follow-up*: How do you mitigate that? Keep product families small and cohesive—only group objects that genuinely must vary together.

4. **What if different concrete products need different constructor arguments (e.g., `EmailNotifier(smtp_host)` vs. `SMSNotifier(api_key, sender_id)`)?**
   - *Answer*: Do not pass a loose `**kwargs` bag through the factory—callers would have to know concrete internals anyway, defeating encapsulation. Instead, bind configuration into zero-argument builder closures (`lambda: EmailNotifier(cfg.smtp_host)`) at startup, or pass a typed config object at registration time.
   - *Follow-up*: Should the factory return a new instance per `create()` call or cache/reuse one? Return a fresh instance if the product holds per-request state; reuse a thread-safe shared client (or inject a connection pool) if initialization is expensive—and document that lifetime contract clearly.

5. **How would you handle a factory constructor that fails halfway through initialization?**
   - *Answer*: Call the builder outside the registry lock so the failure neither deadlocks nor blocks unrelated `create()` calls, let the domain/runtime exception propagate cleanly (never return `None` silently), and ensure partial resources (e.g., an opened socket) are closed in `try/except` inside the builder.
   - *Follow-up*: What if a caller passes an unrecognized key from untrusted user input? Raise a dedicated `UnknownProductError` (mapped to HTTP 400 at the API layer) rather than exposing a raw `KeyError` or falling back silently to a default channel.
