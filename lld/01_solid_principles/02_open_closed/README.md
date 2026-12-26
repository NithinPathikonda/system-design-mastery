# Open/Closed Principle (OCP)

## 1. In one minute
Coined by Bertrand Meyer (*Object-Oriented Software Construction*, 1988) and popularized in SOLID by Robert C. Martin, the Open/Closed Principle states: **software entities should be open for extension, but closed for modification**. You should be able to add a new payment method (`CryptoPayment`) or discount rule by writing new code behind an existing interface—without editing and risking regressions in tested core code (`PaymentService`).

---

## 2. How it works
Compare [bad_example.py](./bad_example.py) with [good_example.py](./good_example.py):
- **Violation (`bad_example.py`)**: `PaymentProcessor.process_payment()` branches on `if payment_type == "CREDIT_CARD": ... elif payment_type == "UPI": ...`. Every new payment method forces edits inside `PaymentProcessor`, growing one function forever and risking breaks to existing rails.
- **Refactored (`good_example.py`)**: `PaymentService` depends only on the `PaymentStrategy` `Protocol` (`pay(request) -> PaymentReceipt`). `CreditCardPayment`, `UPIPayment`, and the newly added `CryptoPayment` each encapsulate their own validation and execution. `PaymentService` enforces shared invariants (non-duplicate payment, lock-free execution, failure cleanup) once and stays closed to edits when new rails are added.

```mermaid
classDiagram
    class PaymentService {
        +execute(request, strategy) PaymentReceipt
    }
    class PaymentStrategy {
        <<Protocol>>
        +pay(request: PaymentRequest) PaymentReceipt
    }
    class CreditCardPayment
    class UPIPayment
    class CryptoPayment
    PaymentService --> PaymentStrategy : closed to edits
    PaymentStrategy <|.. CreditCardPayment
    PaymentStrategy <|.. UPIPayment
    PaymentStrategy <|.. CryptoPayment : new extension
```

Run both examples:
```bash
python3 lld/01_solid_principles/02_open_closed/bad_example.py
python3 lld/01_solid_principles/02_open_closed/good_example.py
```

---

## 3. Use cases
1. **Payment rails and payout providers**: Adding Apple Pay, SEPA, or Crypto alongside Credit Card and UPI without modifying core checkout orchestration, idempotency, or ledger accounting.
2. **Evaluation scorers and validation rules**: Plugging a new `LLMJudgeScorer` or `RegexScorer` into an `EvalHarness` without altering the runner loop, concurrency pool, or regression gate.
3. **Export formats and notification transports**: Supporting CSV, Parquet, and PDF report exporters—or Slack, Email, and PagerDuty alert sinks—by adding new classes implementing a shared `Protocol`.

---

## 4. When not to use it
- **Speculative abstraction before variation exists**: Do not wrap every helper function in a `Protocol` and plugin registry "just in case we need a second version someday." A plain `if/else` over two fixed domain concepts (like `BUY` vs. `SELL` on a stock order) is clearer and rarely changes.
- **Exhaustive algebraic variants**: When a domain has a fixed, closed set of cases and you *want* the type checker to flag every place that must handle a new variant (e.g., `match` over AST nodes or HTTP status classes), exhaustive `match`/`Union` handling beats open-ended polymorphism.
- **Bug fixes and requirement changes in existing behavior**: "Closed for modification" does not mean "never edit old code"—you still modify existing classes to fix bugs or refactor wrong abstractions.

---

## 5. Trade-offs

| Dimension | OCP via Polymorphism (`Protocol`) | Central `if / elif` Branching |
| :--- | :--- | :--- |
| Adding a new variant | Zero edits to `PaymentService` or existing rails | Must edit and retest the central processor |
| Discovering all variants | Spread across classes (or visible in a registry) | All visible in one `if/elif` block |
| Up-front design cost | Must identify the right axis of variation | None — fastest for 2 stable branches |
| Risk of wrong abstraction | High if you guess the extension point too early | Low — easy to refactor once 3 real variants exist |

---

## 6. What goes wrong
1. **Choosing the wrong extension seam (leaky abstraction)**: Making `PaymentStrategy.pay()` return a bare `bool` forces you to edit the interface and every concrete class as soon as checkout needs a `reference` ID for refunds or reconciliation.
   - *Fix*: Design the interface around domain value objects (`PaymentRequest` -> `PaymentReceipt`) rather than primitives (`str`, `float`, `bool`).
2. **Moving the `if/elif` chain to 10 callers instead of removing it**: Removing `if/elif` from `PaymentService` only to duplicate `if method == "UPI": ...` in every API handler defeats OCP.
   - *Fix*: Isolate selection in a single **Factory Registry** at the application boundary.
3. **Violating Liskov Substitution inside a new extension**: An extension like `UPIPayment` that accepts `PaymentRequest` with `"USD"` silently or crashes with an unexpected `KeyError` breaks callers relying on the `PaymentStrategy` contract.
   - *Fix*: Validate contract constraints explicitly with documented domain errors (`InvalidPaymentRequestError`) and test every extension against a shared contract test suite.
4. **Forgetting cleanup on extension failure**: If `PaymentService` records `order_id` as in-flight before calling `strategy.pay()` and does not clean up in `except`, one transient timeout permanently blocks the customer from retrying with a working card.
   - *Fix*: Release `_in_flight` on exception so only completed payments block retries.

---

## 7. Interview questions

1. **Does OCP mean you should never modify existing code?**
   - *Answer*: No. You obviously modify code to fix bugs, remove dead features, or change requirements. OCP means you structure the axes that **frequently vary** (like payment providers, pricing rules, or scorers) behind stable abstractions so adding a new case is an additive change rather than a risky edit to core orchestration.
   - *Follow-up*: How do you know *which* axis to open for extension? Follow the "Rule of Three" or explicit product roadmap: abstract along axes that already have multiple implementations or clear business churn, not speculative ones.

2. **How do Bertrand Meyer's original OCP (1988) and Robert C. Martin's Polymorphic OCP differ?**
   - *Answer*: Meyer originally achieved OCP through **implementation inheritance** (subclassing a class to extend it without touching the parent). Martin's modern Polymorphic OCP uses **interfaces / `Protocol`s and composition** (Strategy, Factory, Decorator), avoiding fragile base-class coupling while still keeping clients closed to concrete implementations.
   - *Follow-up*: Why do SDE-III designs prefer `Protocol` + composition over inheritance for OCP? Because subclasses become tightly coupled to parent internal state and method call order, whereas `Protocol` lets unrelated classes plug in with zero inheritance hierarchy.

3. **How do OCP and Strategy/Factory work together in a real service?**
   - *Answer*: **Strategy** (`PaymentStrategy`) makes the execution layer (`PaymentService`) closed to modification. A **Factory Registry** isolates the creation mapping (`"crypto" -> CryptoPayment`) to one registration point so adding a new payment method does not even require editing a central `if/elif` factory.
   - *Follow-up*: What if a new payment method needs extra fields not on `PaymentRequest` (like a shipping address for Buy-Now-Pay-Later)? Avoid stuffing optional fields onto `PaymentRequest` for one provider if they don't belong to payments; either pass provider-specific configuration when constructing the strategy or extend the domain model thoughtfully when the requirement is genuinely shared.

4. **Can `UPIPayment` rejecting `"USD"` be considered a surprise for callers of `PaymentStrategy`?**
   - *Answer*: Yes—if a caller assumes *every* `PaymentStrategy` handles *every* ISO currency, `UPIPayment` rejecting `"USD"` is a strengthened precondition (an LSP tension!). To keep callers clean, either expose `supported_currencies` on the `PaymentStrategy` contract so the checkout UI/router filters eligible methods up front, or validate eligibility before execution.
   - *Follow-up*: How does that illustrate the relationship between OCP and LSP? OCP lets you plug in extensions, and **LSP** defines the behavioral rules those extensions must obey so the closed caller doesn't break.

5. **Why is premature OCP dangerous in a fast-moving startup codebase?**
   - *Answer*: Guessing the wrong abstraction before understanding the real variants locks you into an awkward interface that is harder to unwind than a 15-line `if/elif`. Wait until real variation shows what inputs and outputs the variants genuinely share, then refactor to OCP.
   - *Follow-up*: What is a concrete sign that an abstraction was added too early? You find yourself adding `if isinstance(strategy, CryptoPayment):` inside `PaymentService` or passing unused dummy arguments to satisfy the `Protocol`.
