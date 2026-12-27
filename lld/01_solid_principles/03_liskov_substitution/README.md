# Liskov Substitution Principle (LSP)

## 1. In one minute
Formulated by Barbara Liskov and Jeannette Wing (*A Behavioral Notion of Subtyping*, ACM TOPLAS 1994), LSP states: **if `S` is a subtype of `T`, then objects of type `T` can be replaced with objects of type `S` without breaking any expected behavior of the program**. Matching method names and type signatures is not enough—a subtype must also honor the base type's behavioral contract (preconditions, postconditions, invariants, and documented exceptions).

**Picture it**: Think of a flashlight built for any standard AA battery: the AA standard is the base type, each brand's AA battery is a subtype, and the flashlight is the caller. A battery that fits the slot physically yet gives no power or too much voltage matches the outside shape while breaking the promise, just like a subclass that matches method signatures yet breaks preconditions, postconditions, or invariants.

**Where the picture stops**: at physical swap-in. In software, a subtype can also violate its contract through unexpected exceptions or shared mutable state that the caller relies on.

---

## 2. How it works
LSP checks **four behavioral rules** for any subtype `S` of `T`:
1. **Preconditions cannot be strengthened**: If `T.put(key, val)` accepts any non-empty key, `S` cannot suddenly reject keys shorter than 10 characters.
2. **Postconditions cannot be weakened**: If `T.put(k, v)` guarantees `T.get(k) == v`, a `BrokenNoOpStore` that silently drops writes violates LSP even though its signature matches.
3. **Invariants must be preserved**: If a mutable `Rectangle` guarantees setting `width` leaves `height` unchanged, a mutable `Square` subclass that also mutates `height` breaks every caller expecting a `Rectangle`.
4. **No surprise exceptions**: Raising `NotImplementedError` inside `ReadOnlyStore.put()` or `Penguin.fly()` breaks callers that expect a working base type.

Compare [bad_example.py](./bad_example.py) (`Penguin(Bird)` crashing with `NotImplementedError` on `fly()`) with [good_example.py](./good_example.py):
- Split `ReadableStore` from `WritableStore` so `ReadOnlySnapshotStore` never pretends to support writes.
- Prove substitutability with one shared behavioral contract test (`verify_writable_store_contract(store)`) run against every `WritableStore` (`InMemoryStore`, `AuditedStore`).
- Replace mutable `Square(Rectangle)` inheritance with immutable `Rectangle` and `Square` implementing a shared `Shape` `Protocol`, consumed via covariant `Sequence[Shape]`.

```mermaid
classDiagram
    class ReadableStore {
        <<Protocol>>
        +get(key: str) Optional~bytes~
    }
    class WritableStore {
        <<Protocol>>
        +put(key: str, value: bytes)
        +delete(key: str) bool
    }
    class ReadOnlySnapshotStore
    class InMemoryStore
    class AuditedStore
    ReadableStore <|-- WritableStore
    ReadableStore <|.. ReadOnlySnapshotStore
    WritableStore <|.. InMemoryStore
    WritableStore <|.. AuditedStore
```

Run both examples:
```bash
python3 lld/01_solid_principles/03_liskov_substitution/bad_example.py
python3 lld/01_solid_principles/03_liskov_substitution/good_example.py
```

---

## 3. Use cases
1. **Read-only vs. read-write storage backends**: Separating `ReadableStore` (used by replicas, S3 snapshots, or cached views) from `WritableStore` ensures read-only backends never blow up at runtime with `NotImplementedError` when passed to a writer.
2. **Pluggable caches, databases, and repositories**: Writing one shared contract test suite (`verify_writable_store_contract`) and running it against `InMemoryStore`, `AuditedStore`, and a real Postgres/Redis adapter guarantees swapping implementations in tests or production never introduces subtle semantic bugs.
3. **Immutable domain models (Geometry, Money, Events)**: Modeling `Rectangle` and `Square` as immutable value objects implementing `Shape` eliminates the classic mutable-setter contradiction while still allowing polymorphic `total_area(shapes)`.
4. **Python collection typing (`Sequence[T]` vs `list[T]`)**: Accepting `Sequence[Shape]` (read-only, covariant) instead of `list[Shape]` (mutable, invariant) allows callers to pass `list[Square]` safely without risking a function appending a `Rectangle` into a `list[Square]`.

---

## 4. When not to use it
- **You never actually substitute `S` for `T`**: If two classes are unrelated domain concepts that happen to share a method name (`reset()`), don't force them into an inheritance hierarchy. Prefer **composition** over inheritance unless a true behavioral "is-a" relationship holds.
- **Trying to preserve a flawed base contract**: If the base interface is too broad (forcing half of its subtypes to stub methods out), don't contort subtypes to fake compliance—**split the base interface** (Interface Segregation Principle) instead.

---

## 5. Trade-offs

| Dimension | LSP-Compliant Segregated Types | Forced Inheritance with Stubs (`NotImplementedError`) |
| :--- | :--- | :--- |
| Runtime surprises | None — capabilities are checked statically | Crashes in production when stubbed method is called |
| Call-site cleanliness | Pure polymorphism — zero `isinstance()` checks | Callers accumulate `if not isinstance(s, ReadOnlyStore):` hacks |
| Testability | One shared contract suite verifies every subtype | Every subtype needs special-cased test exceptions |
| Up-front hierarchy design | Requires modeling behavior, not real-world nouns | Fast to sketch, painful to maintain |

---

## 6. What goes wrong
1. **Modeling real-world taxonomy instead of software behavior**: "A square is a rectangle in geometry" and "a penguin is a bird in biology" fail in OOP when the base class exposes mutators (`set_width`) or behaviors (`fly`) that the subclass cannot honor.
   - *Fix*: Design subtypes around **behavioral contracts** (what callers actually invoke and assert), not taxonomy nouns.
2. **Silent no-op overrides**: Implementing `ReadOnlyStore.put()` as `pass` instead of raising `NotImplementedError` is even worse—it hides data loss while looking healthy.
   - *Fix*: Never implement `WritableStore` if writes are unsupported; verify every subtype with a shared contract test that asserts postconditions (`put` followed by `get`).
3. **Confusing mutable container invariance (`list[Square]` is NOT a `list[Shape]`)**: Typing a read-only parameter as `def total_area(shapes: list[Shape])` forces callers with `list[Square]` into type errors or unsafe casts.
   - *Fix*: Accept `Sequence[Shape]` (covariant) or `Iterable[Shape]` when the function only reads elements.
4. **Throwing unexpected undocumented exceptions**: A subclass of `PaymentGateway` raising raw `socket.timeout` or `KeyError` instead of the base contract's `PaymentGatewayError` breaks callers' error handling.
   - *Fix*: Catch implementation-specific errors inside the subtype/adapter and translate them into the contract's documented domain exceptions.

---

## 7. Interview questions

1. **Why does `class Square(Rectangle)` violate LSP even though every square is mathematically a rectangle?**
   - *Answer*: Mathematics describes **immutable** shapes. In OOP, if `Rectangle` is mutable with independent `set_width(w)` and `set_height(h)`, callers rely on the postcondition that `set_width(5)` leaves `height` unchanged and `area == 5 * old_height`. A mutable `Square` must either break its own `width == height` invariant or silently change `height` inside `set_width`, breaking `Rectangle`'s postcondition. Making both immutable value objects behind `Shape` fixes it cleanly.
   - *Follow-up*: Does an *immutable* `Square` inheriting from an *immutable* `Rectangle` violate LSP? No—without mutators, every invariant and postcondition of immutable `Rectangle` (`width`, `height`, `area()`) holds identically for `Square`.

2. **How do you test for LSP compliance in a real codebase?**
   - *Answer*: Write a **parameterized contract test suite** (like `verify_writable_store_contract(store)`) written strictly against the base `Protocol`'s preconditions, postconditions, and invariants, and execute it against *every* concrete implementation (in-memory fake, cached wrapper, Postgres repository). If a subtype fails any assertion, it violates LSP.
   - *Follow-up*: Why is running the contract suite against your in-memory test fake especially valuable? It guarantees your unit-test fake behaves identically to the real database adapter, preventing tests from passing while production fails.

3. **In Python, why is `list[Square]` NOT a subtype of `list[Shape]` (even though `Square` is a subtype of `Shape`)?**
   - *Answer*: Because `list` is **mutable** (invariant in `T`). If `list[Square]` were accepted as `list[Shape]`, a function could call `shapes.append(Rectangle(2, 5))`, corrupting the caller's `list[Square]` with a non-square! Read-only `Sequence[Shape]` has no mutating methods, so it is **covariant** and safely accepts `list[Square]`.
   - *Follow-up*: What about function argument types (`Callable[[Arg], Return]`)? In Python typing (PEP 484), `Callable` is **contravariant** in parameter types and **covariant** in return type—a subtype method can accept a *broader* input type (weaker precondition) and return a *narrower* output type (stronger postcondition), which is directly LSP!

4. **Is raising `NotImplementedError` in a subclass method always an LSP violation?**
   - *Answer*: Yes, whenever the base class contract promises that method works on all instances. (The one exception is an abstract base method itself *before* concrete subclassing, though `abc.abstractmethod` is far safer than runtime `NotImplementedError` because Python blocks instantiating incomplete classes.)
   - *Follow-up*: What should you do instead when a concrete class only supports half of a base class's methods? Split the base interface into smaller capability `Protocol`s (ISP), like `ReadableStore` and `WritableStore`.

5. **How does an LSP violation quietly break the Open/Closed Principle?**
   - *Answer*: As soon as one subtype (`ReadOnlyStore`) breaks the base contract, callers start adding defensive checks like `if not isinstance(store, ReadOnlyStore): store.put(...)`. Now every time a new non-conforming subtype arrives, you must modify every caller—destroying OCP.
   - *Follow-up*: What is the fastest code-smell indicator of an LSP violation in a PR? Seeing `isinstance()` type checks inside a function that takes an abstract base class or `Protocol`, or empty/throwing method overrides (`pass`, `raise NotImplementedError`).
