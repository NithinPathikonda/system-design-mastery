# Strategy Pattern (Behavioral)

## 1. In one minute
The Strategy pattern puts each interchangeable algorithm in its own class (or function) behind a shared interface, so the caller can switch algorithms at runtime without `if/elif` chains. Instead of hardcoding how to price an order, route a trip, or compress a file inside one big class, the context delegates that step to whichever strategy object it is given.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Strategy has three roles:
- **Strategy interface** (`PricingStrategy` `Protocol`): declares the operation every algorithm must support (`calculate_price(context) -> Decimal`).
- **Concrete strategies** (`RegularPricingStrategy`, `SurgePricingStrategy`, `VIPDiscountStrategy`): each implements one self-contained algorithm with no dependency on the other strategies.
- **Context** (`PricingEngine`): holds or accepts a `PricingStrategy` and delegates the calculation to it, enforcing invariants such as non-negative final prices.

```mermaid
classDiagram
    class PricingEngine {
        -PricingStrategy _strategy
        +set_strategy(strategy)
        +compute_total(context, strategy_override)
    }
    class PricingStrategy {
        <<Protocol>>
        +calculate_price(context: OrderContext) Decimal
    }
    class RegularPricingStrategy {
        +calculate_price(context) Decimal
    }
    class SurgePricingStrategy {
        -Decimal _multiplier
        +calculate_price(context) Decimal
    }
    class VIPDiscountStrategy {
        -Decimal _discount_rate
        +calculate_price(context) Decimal
    }
    PricingEngine --> PricingStrategy : delegates to
    PricingStrategy <|.. RegularPricingStrategy
    PricingStrategy <|.. SurgePricingStrategy
    PricingStrategy <|.. VIPDiscountStrategy
```

In Python, when a strategy needs no configuration state, a plain `Callable[[OrderContext], Decimal]` works just as well as a class. Use a class when the strategy carries validated configuration (such as `multiplier` or `discount_rate`) or multiple related methods.

Run the reference implementation:
```bash
python3 lld/02_design_patterns/01_strategy/pattern.py
```

---

## 3. Use cases
1. **Dynamic pricing and fee engines (ride-hailing, e-commerce, parking lots)**: Different markets and times of day need flat-rate, surge, loyalty, or distance-based pricing. Strategy keeps each rule isolated so adding a holiday promotion does not touch surge pricing code.
2. **Payment routing and checkout providers**: A checkout service calls `PaymentStrategy.charge(amount, token)` while concrete strategies talk to Card, UPI, or Bank Transfer gateways. Each provider's payload format and validation stay encapsulated.
3. **LLM / API request routing and retry backoff**: An API gateway selects between `PriorityRouting`, `CheapestFirstRouting`, or `LowestLatencyRouting` (and between linear vs. exponential backoff) without changing the request execution pipeline.
4. **Compression, serialization, and sorting**: `list.sort(key=...)` in Python and pluggable codecs (`gzip`, `zstd`, `lz4`) in storage engines let callers swap space-vs-CPU behavior without rewriting I/O loops.

---

## 4. When not to use it
- **Only one or two stable branches**: If a choice is a simple `if is_express: ... else: ...` that rarely changes, introducing a Protocol and three classes adds indirection without value. Keep a plain function until a third variant or real churn appears.
- **The caller needs to compose layers dynamically**: If you need to stack *both* a VIP discount *and* a surge multiplier *and* a tax rule in arbitrary combinations, plain Strategy picks only one algorithm. Use **Decorator** or a **Chain / Pipeline** of pricing rules instead.
- **Transitions depend on internal lifecycle rules**: If the object itself must switch behavior based on legal state transitions (`DRAFT -> PAID -> REFUNDED`), use the **State** pattern instead of letting external callers arbitrarily swap strategies.

---

## 5. Trade-offs

| Dimension | Strategy Pattern | `if / elif` inside Context |
| :--- | :--- | :--- |
| Adding a new algorithm | Add a new class/function; existing code stays untouched (OCP) | Modify and retest the central branching function |
| Unit testing | Test each algorithm in isolation with tiny fixtures | Must set up the whole Context to reach each branch |
| Class / indirection count | Higher — callers must know which strategy to select or use a Factory | Low — all logic is visible in one place |
| Runtime flexibility | High — swap per request, per tenant, or via feature flag | Fixed in code unless wired to flags |
| Shared context overhead | Context must pass a data object (`OrderContext`) containing fields some strategies ignore | Direct access to all local variables |

---

## 6. What goes wrong
1. **Shared mutable Context across threads (`set_strategy` race)**: Calling `engine.set_strategy(surge)` on a singleton `PricingEngine` in a web server leaks User A's strategy into User B's concurrent request.
   - *Fix*: Make strategies stateless/immutable and pass the chosen strategy per request (`strategy_override`), or construct a lightweight per-request context. If the context must allow runtime swapping, read the strategy reference once into a local variable under a lock before executing it.
2. **Bloated context objects ("kitchen-sink" `OrderContext`)**: Every new strategy asks for two more fields on `OrderContext`, forcing callers to populate data unused by other strategies.
   - *Fix*: Group related inputs into cohesive value objects, or pass only what the family of strategies genuinely shares. If two strategies need completely unrelated inputs, they do not belong behind the same interface.
3. **Money arithmetic with binary `float`**: Using `float` (`0.1 + 0.2 == 0.30000000000000004`) causes penny discrepancies and silently inherits thread-local rounding modes if `Decimal.quantize` omits `rounding=...`.
   - *Fix*: Represent money with `Decimal` and an explicit rounding mode (e.g., `ROUND_HALF_UP` or `ROUND_HALF_EVEN`), or integer minor units (cents/paise).
4. **Silent domain violations from a buggy strategy**: A misconfigured discount (`1.50`) or buggy custom strategy returns a negative price, and the engine blindly charges `-$5.00`.
   - *Fix*: Validate inputs in `__post_init__`, validate strategy parameters in `__init__`, and enforce output invariants (`final_price >= 0`) inside the Context.

---

## 7. Interview questions

1. **How is Strategy different from the State pattern when their UML diagrams look almost identical?**
   - *Answer*: In Strategy, the **client** chooses which algorithm to inject, and concrete strategies are independent and unaware of each other. In State, the **states or context** drive legal transitions from one state to the next (e.g., `LOCKED -> UNLOCKED`), and a state often knows its successor states.
   - *Follow-up*: Could you combine both in one system? Yes—e.g., an order's lifecycle uses State (`NEW -> PAID -> SHIPPED`), while calculating shipping cost inside `NEW` uses Strategy (`Ground`, `Air`, `Pickup`).

2. **In Python, why would you write a Strategy class instead of passing a plain function?**
   - *Answer*: Functions are better when a strategy is stateless and has a single operation. A class (matching a `Protocol`) is better when the strategy carries validated configuration (`SurgePricingStrategy(multiplier=Decimal("1.75"))`), exposes metadata (like a name or version for audit logs), or groups multiple related methods.
   - *Follow-up*: Why use `typing.Protocol` instead of `abc.ABC`? `Protocol` gives structural typing (duck typing checked statically by mypy/pyright) so existing classes or third-party adapters do not need to inherit from a base class.

3. **How do you decide *which* strategy to pick without moving the `if/elif` chain into every caller?**
   - *Answer*: Pair Strategy with a **Factory** or a **registry dictionary** (`STRATEGIES[tier_name]`) at the boundary (e.g., API controller or config loader). Selection happens in one place; execution stays polymorphic everywhere else.
   - *Follow-up*: What if two strategies need to apply together (e.g., surge AND VIP discount)? Switch from single-selection Strategy to a **Decorator** chain or an ordered **rule pipeline** with explicit precedence (e.g., surge before discount vs. discount before surge).

4. **Why is `engine.set_strategy(...)` dangerous on a shared `PricingEngine` in a multi-threaded backend?**
   - *Answer*: Mutating `_strategy` on a shared instance lets Request A overwrite the strategy while Request B is mid-flight, causing Request B to compute with the wrong algorithm or log a mismatched strategy name. In servers, pass the strategy per call or keep a registry of immutable strategy instances.
   - *Follow-up*: Does Python's GIL prevent this bug? No—the GIL only serializes bytecode execution; threads can still interleave between `set_strategy()` and `compute_total()`, and between lines inside `compute_total()`.

5. **What happens if a strategy throws an unexpected exception or returns an invalid value (like a negative price)?**
   - *Answer*: Never swallow the exception silently and return a fallback `0.00` unless the business explicitly specifies a fail-safe policy. Propagate unexpected errors so monitoring alerts fire, and validate output invariants (`price >= 0`) at the Context boundary.
   - *Follow-up*: When *would* you catch a strategy failure and fall back? In resilient routing (like an LLM gateway or payment processor fallback), where a *transient* provider error triggers the next strategy in a configured fallback chain—while a *validation/4xx* error still fails fast.
