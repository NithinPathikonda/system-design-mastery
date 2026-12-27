# Interface Segregation Principle (ISP)

## 1. In one minute
Formulated by Robert C. Martin (1996, *Agile Software Development* / *Clean Architecture*), ISP states: **clients should not be forced to depend upon methods they do not use**. Instead of one "fat" interface (`Machine` with `print_doc`, `scan_doc`, and `fax_doc`) that forces a `SimplePrinter` to stub out `scan_doc` and `fax_doc` with `NotImplementedError`, split interfaces along **client roles** (`Printer`, `Scanner`, `FaxSender`) and compose them only when a caller needs more than one.

**Picture it**: Imagine giving a simple bedside lamp a giant TV remote full of volume and channel buttons—the giant remote is a fat interface, the lamp is a simple class forced to carry dead buttons, and separate small remotes for power and sound are segregated role interfaces. Each appliance only accepts the small remotes it genuinely supports, while a television can support several at once.

**Where the picture stops**: if you take it too far. Just as juggling ten one-button remotes makes a living room harder to use, splitting closely related methods into dozens of tiny interfaces adds clutter when callers always need them together.

---

## 2. How it works
Compare [bad_example.py](./bad_example.py) with [good_example.py](./good_example.py):
- **Violation (`bad_example.py`)**: `Machine` bundles `print_doc`, `scan_doc`, and `fax_doc` into one ABC. `SimplePrinter` cannot scan or fax, so it is forced to implement dummy methods that crash with `NotImplementedError` (causing an LSP violation too).
- **Refactored (`good_example.py`)**:
  - Three lean `typing.Protocol`s: `Printer`, `Scanner`, `FaxSender`.
  - A composed role protocol `PrintAndScan(Printer, Scanner, Protocol)` for `copy_document()`, which genuinely needs both operations.
  - `EconomyPrinter` implements only `Printer`; `AllInOneOfficeHub` implements all three without even inheriting from any of them (structural subtyping via `Protocol`).
  - Unit tests for `print_batch` only need a 2-line `TinyStubPrinter`—zero dummy `scan_doc` or `fax_doc` methods.

```mermaid
classDiagram
    class Printer {
        <<Protocol>>
        +print_doc(doc) str
    }
    class Scanner {
        <<Protocol>>
        +scan_doc(title) Document
    }
    class FaxSender {
        <<Protocol>>
        +fax_doc(doc, number) str
    }
    class PrintAndScan {
        <<Protocol>>
    }
    Printer <|-- PrintAndScan
    Scanner <|-- PrintAndScan
    Printer <|.. EconomyPrinter
    PrintAndScan <|.. AllInOneOfficeHub
    FaxSender <|.. AllInOneOfficeHub
```

Run both examples:
```bash
python3 lld/01_solid_principles/04_interface_segregation/bad_example.py
python3 lld/01_solid_principles/04_interface_segregation/good_example.py
```

---

## 3. Use cases
1. **CQRS / Read vs. Write repositories**: Passing `OrderReader` (`get_by_id`, `list_by_user`) to reporting and analytics services while passing `OrderWriter` (`save`, `cancel`) only to checkout services prevents read-only endpoints from accidentally mutating data and keeps fakes tiny.
2. **Python's `collections.abc` standard library**: Python's own container protocols segregate `Iterable`, `Sized`, `Container`, `Sequence`, and `MutableSequence` so functions accept the narrowest protocol they need (e.g., `Sequence` for indexing without mutation).
3. **Cloud / storage client abstractions**: Splitting `ObjectReader` (used by inference workers downloading model weights) from `ObjectWriter` and `BucketAdmin` (used only by training/ops pipelines) enforces least privilege in code as well as IAM.

---

## 4. When not to use it
- **One-method interfaces when methods are always used together**: Do not split `Stack` into `Pusher`, `Popper`, and `Peeker` or split `Lock` into `Acquirer` and `Releaser`—every caller of a lock needs both `acquire` and `release` as an atomic pair.
- **Prematurely splitting an interface with only one client**: ISP is **client-driven**. If every single caller uses all 4 methods of `Cache`, splitting it into 4 protocols adds noise with zero benefit.

---

## 5. Trade-offs

| Dimension | Segregated Role Protocols (ISP) | One Fat Interface |
| :--- | :--- | :--- |
| Test fakes & mocks | Tiny — implement only the 1–2 methods the caller uses | Bloated — must stub 10 unused methods |
| Change propagation | Changing `FaxSender` never affects `print_batch` or `EconomyPrinter` | Changing `fax_doc` breaks/recompiles unrelated clients |
| Interface count | More small protocols to name and organize | Fewer types, harder to understand what a caller actually invokes |
| Safety against partial implementations | Eliminates `NotImplementedError` stubs | Encourages partial/broken subclasses |

---

## 6. What goes wrong
1. **Using `abc.ABC` inheritance everywhere instead of `typing.Protocol` in Python**: If every concrete class must explicitly inherit from 5 ABCs (`class Hub(PrinterABC, ScannerABC, FaxABC, ...)`), you create tight coupling between packages and risk metaclass/MRO conflicts.
   - *Fix*: Define role interfaces with `typing.Protocol` (PEP 544) so clients define the small interface *they* need and implementations satisfy it structurally.
2. **Splitting by concrete class instead of by client need**: Creating one interface per class (`UserServiceInterface` mirroring all 20 methods of `UserService`) misses the entire point of ISP—it's still a fat interface!
   - *Fix*: Name and size interfaces from the **caller's** perspective (`PasswordVerifier`, `UserLookup`, `Printer`).
3. **Splitting atomic pairs**: Separating `begin_transaction()` and `commit()` across different interfaces makes it impossible to guarantee cleanup.
   - *Fix*: Keep tightly coupled lifecycle methods together in one cohesive protocol (or context manager).

---

## 7. Interview questions

1. **How are ISP and SRP different? Both talk about splitting things up.**
   - *Answer*: **SRP** is about **implementations** (a class should have one actor / reason to change). **ISP** is about **interfaces as seen by callers** (a caller should only see the methods it actually invokes). A single cohesive class like `AllInOneOfficeHub` (or a `DatabaseRepository`) can legitimately implement two narrow interfaces (`OrderReader` and `OrderWriter`) so read-only callers stay decoupled from write methods.
   - *Follow-up*: How does ISP prevent LSP violations? When an interface is too fat, partial implementations (`SimplePrinter`) are forced to throw `NotImplementedError` on unsupported methods—which violates LSP. Splitting the interface fixes both at once.

2. **Why does Python's `typing.Protocol` make ISP cleaner than `abc.ABC`?**
   - *Answer*: With `abc.ABC`, the concrete class (`AllInOneOfficeHub`) must import and inherit from every interface defined by its callers. With `typing.Protocol` (structural subtyping, introduced in Python 3.8 via PEP 544), each caller can define its own minimal `Protocol` right next to the caller, and any class with matching method signatures satisfies it with zero import dependency back to the caller.
   - *Follow-up*: When would you still choose `abc.ABC` over `Protocol`? When you want shared default/template method implementations in a base class or want Python to fail immediately at class instantiation (`TypeError: Can't instantiate abstract class`) if a subclass forgets an abstract method.

3. **How do you know when an interface is "too fat" vs. "too granular"?**
   - *Answer*: An interface is **too fat** when implementers stub methods with `NotImplementedError`/`pass`, or when unit tests for a function have to mock 6 methods the function never calls. It is **too granular** when callers routinely have to accept 4 separate single-method protocols for the same object or when methods represent an inseparable pair (like `acquire`/`release`).
   - *Follow-up*: What is a real example of good granularity in the Python standard library? `io` / `collections.abc` (`Iterable` -> `Sequence` -> `MutableSequence`): each level adds a meaningful group of operations used by a distinct set of callers.

4. **Suppose `OrderRepository` has 12 methods and 3 services use different subsets of 3 methods each. Do you split the class or split the interfaces?**
   - *Answer*: Start by splitting the **interfaces** (3 small `Protocol`s: `OrderLookup`, `OrderPersister`, `OrderReporter`) while keeping one cohesive `SqlOrderRepository` behind them if they share the same table and transaction logic. Only split the concrete repository class itself if the query/write paths diverge in scaling or ownership (e.g., CQRS read replica vs. primary writer).
   - *Follow-up*: What immediate benefit do you get even before splitting the concrete class? Each service's unit tests shrink to a 3-method fake, and code reviewers can instantly see which services are read-only.

5. **In Go and Python, why do engineers say "accept interfaces, return concrete types"? How does that connect to ISP?**
   - *Answer*: Accepting a narrow `Protocol` (`Printer`) lets callers pass any matching implementation or test fake (ISP + DIP), while returning a concrete immutable type (`Document`, `OrderReceipt`) gives callers full access to fields and helper methods without forcing extra wrapper interfaces.
   - *Follow-up*: When *should* a function return an interface (`Protocol`) instead of a concrete type? In a **Factory** (`NotifierFactory.create(channel) -> Notifier`), whose entire job is hiding which concrete implementation was selected.
