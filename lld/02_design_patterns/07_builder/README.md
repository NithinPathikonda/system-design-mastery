# Builder Pattern (Creational)

## 1. In one minute
The Builder pattern constructs a complex, immutable object step by step, then validates every required field and cross-field rule in one `build()` call before returning the finished object. Instead of a 10-argument constructor where positional arguments get swapped—or a half-initialized mutable object with setters—you get readable assembly and an object that is valid and frozen from the moment it exists.

**Picture it**: Think of drafting a house blueprint step by step—rooms, roof, wiring, and an optional garage—before an inspector checks every safety rule and stamps the final plan as locked for construction. The editable draft is the builder, each choice is a step method, the inspection stamp is `build()`, and the approved plan is the immutable finished object.

**Where the picture stops**: when you reuse the draft. Unlike a one-off paper blueprint, reusing a software builder across objects can accidentally carry old settings forward, and for small objects with only two or three fields a plain constructor is cleaner.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994) and popularized in fluent form by Joshua Bloch (*Effective Java*, Item 2), Builder separates **mutable assembly** from the **immutable product**:
- **Product** (`DatabaseConfig`): `@dataclass(frozen=True)` with `password: str = field(repr=False)` (never leaks secrets to logs) and `connection_properties` wrapped in `MappingProxyType` (prevents nested mutation).
- **Fluent Builder** (`DatabaseConfigBuilder`): accumulates configuration via chainable methods (`with_host()`, `with_pool_bounds()`, `add_property()`), validates single-field constraints immediately, and enforces required fields and **cross-field invariants** (`min_connections <= max_connections`, no `ssl_enabled=False` + `sslmode='verify-full'`) inside `build()`.
- **Optional Director**: a reusable preset helper (e.g., `prod_postgres_builder()`) when multiple callers share standard configurations.

```mermaid
flowchart LR
    B[DatabaseConfigBuilder] -->|"with_host() / with_port()"| B
    B -->|"with_pool_bounds() / add_property()"| B
    B -->|"build(): check cross-field invariants"| V{Valid?}
    V -->|No| Err[ConfigBuildError]
    V -->|Yes| Prod["Immutable DatabaseConfig (frozen + MappingProxyType)"]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/07_builder/pattern.py
```

---

## 3. Use cases
1. **Client and infrastructure configurations (DB pools, HTTP/gRPC clients, Kafka producers)**: Configurations have 10+ knobs (timeouts, retries, TLS flags, pool min/max, extra properties) with cross-field constraints and must be immutable once shared across worker threads.
2. **ML pipeline DAGs and query builders**: Constructing a `Pipeline` step by step (`add_step(...).add_step(...)`) and rejecting cycles or missing dependencies in `build()` before any step runs; or assembling parameterized SQL queries safely without string concatenation.
3. **Test data builders in large test suites**: Providing sensible defaults (`OrderBuilder().with_vip().build()`) so unit tests override only the one field relevant to the test, keeping tests readable when the domain model adds new fields.
4. **Immutable HTTP requests and response envelopes**: Incrementally attaching headers, query params, auth, and timeouts before freezing the request for execution or retries.

---

## 4. When not to use it
- **Simple objects in Python with 2–5 fields**: Unlike Java (which lacks keyword arguments), Python has **keyword arguments and `@dataclass(frozen=True)` with default values**. A simple `RetryPolicy(max_attempts=3, backoff_s=0.1)` with `__post_init__` validation is much cleaner than writing a whole Builder class.
- **No step-by-step accumulation or cross-step construction**: If all inputs are already available at once and there is no incremental collection building (`add_step`, `add_property`), a frozen dataclass with `__post_init__` is enough.
- **Choosing between different concrete subclasses**: Builder configures *one* complex product (or builds representations via a shared builder interface); if you need to select a concrete class by key, use a **Factory**.

---

## 5. Trade-offs

| Dimension | Fluent Builder | Frozen `@dataclass` + keyword args | Mutable object with setters |
| :--- | :--- | :--- | :--- |
| Incremental assembly (`add_property` / `add_step`) | Natural and clean | Awkward — caller must assemble collections first | Easy, but object exists in half-valid state |
| Immutability of final product | Guaranteed after `build()` | Guaranteed immediately | Broken — callers can mutate shared object later |
| Boilerplate in Python | Higher — duplicates fields on Builder + Product | Very low | Low |
| Cross-field invariant enforcement | Centralized in `build()` | Centralized in `__post_init__` | Hard — setters run one at a time in arbitrary order |

---

## 6. What goes wrong
1. **Shallow immutability ("frozen dataclass holding a mutable `dict` or `list`")**: `@dataclass(frozen=True)` only blocks rebinding `config.connection_properties = ...`; callers can still run `config.connection_properties["sslmode"] = "disable"` and corrupt shared config across threads.
   - *Fix*: Copy and wrap dicts in `types.MappingProxyType` (and lists in `tuple`) inside `build()` and `__post_init__`.
2. **Builder reuse mutating previously built objects**: If `build()` passes `self._connection_properties` directly without copying, calling `builder.add_property(...)` later silently mutates the first built `DatabaseConfig`.
   - *Fix*: Always copy mutable builder state (`MappingProxyType(dict(self._connection_properties))`) on every `build()` call.
3. **Python `bool` passing `int` range checks**: Because `isinstance(True, int)` is `True` and `True == 1` in Python, `1 <= port <= 65535` silently accepts `port=True`!
   - *Fix*: Explicitly reject `isinstance(port, bool)` on numeric validators.
4. **Leaking secrets in `repr()`**: Dataclasses auto-generate `__repr__` including every field, so printing or logging `DatabaseConfig` dumps `password` in plaintext.
   - *Fix*: Mark sensitive fields `field(repr=False)`.

---

## 7. Interview questions

1. **Python already has keyword arguments and `@dataclass(frozen=True)`. When is the Builder pattern actually worth writing in Python?**
   - *Answer*: Skip Builder for plain structs—use a frozen dataclass with keyword arguments and `__post_init__`. Reach for Builder in Python when construction is **multi-stage or incremental** (e.g., adding DAG steps or SQL clauses across helper functions before running whole-graph validation in `build()`), when you want **reusable preset templates** (Director / test builders), or when constructing a complex immutable object whose intermediate assembly needs mutable scratch structures.
   - *Follow-up*: If you keep `DatabaseConfig` public, can someone still bypass `DatabaseConfigBuilder` and pass bad fields directly to `DatabaseConfig(...)`? Yes—unless you also enforce invariants in `DatabaseConfig.__post_init__` (or keep construction behind a factory/module convention).

2. **Why is `@dataclass(frozen=True)` not enough to make `DatabaseConfig` truly immutable?**
   - *Answer*: `frozen=True` only prevents reassigning attributes on the dataclass instance. If a field holds a mutable container like `dict` or `list`, any caller can mutate its contents in place—causing subtle shared-state bugs across threads. Wrap mappings in `MappingProxyType` and sequences in `tuple`.
   - *Follow-up*: Is `MappingProxyType` deeply immutable? Only one level deep—if its values were mutable lists or dicts, those inner objects could still be mutated; for deep immutability, values must also be immutable (like `str`, `int`, `tuple`, or frozen dataclasses).

3. **How does Builder handle cross-field validation that cannot be checked in individual setters?**
   - *Answer*: Individual setters validate single-field ranges (`port in 1..65535`, `timeout > 0`), while `build()` validates cross-field invariants that depend on multiple fields regardless of the order setters were called (e.g., `min_connections <= max_connections`, or `ssl_enabled=False` conflicting with `sslmode='verify-full'`).
   - *Follow-up*: What if a caller calls `with_pool_bounds(20, 10)`? Could you validate that immediately instead of waiting for `build()`? Yes when both bounds are passed in one method, whereas if `with_min_connections` and `with_max_connections` are separate methods, validating only in `build()` prevents order-dependent failures (like raising `min` before raising `max`).

4. **Is a Builder instance itself thread-safe?**
   - *Answer*: No—a Builder is a short-lived, mutable staging object meant for a single thread to assemble one configuration. Once `build()` returns the frozen `DatabaseConfig`, that resulting product *is* safely shareable across threads with zero locks.
   - *Follow-up*: What happens if the same thread reuses a Builder to produce two slightly different configs (`cfg1` and `cfg2`)? As long as `build()` snapshots mutable collections into fresh immutable copies, `cfg1` is completely isolated from later mutations to the builder.

5. **How does Builder differ from Abstract Factory?**
   - *Answer*: **Abstract Factory** returns a *family* of related objects immediately in one step (`ProdNotifier` + `ProdReceiptVerifier`) with no multi-step assembly. **Builder** constructs *one* complex object incrementally across multiple steps and returns it only when `build()` is called.
   - *Follow-up*: Could you combine them? Yes—a `PipelineBuilder` can construct a `Pipeline` whose steps use an Abstract Factory to obtain matching Prod or Sandbox storage clients.
