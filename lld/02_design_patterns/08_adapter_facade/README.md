# Adapter & Facade Patterns (Structural)

## 1. In one minute
Both patterns wrap existing code, but for different reasons:
- **Adapter** translates one **incompatible interface** into the interface your code expects—like wrapping a legacy third-party payment SDK (dollar strings, custom exceptions) so it looks like your internal `TargetPaymentGateway` (integer cents, domain errors).
- **Facade** puts one **simple, unified entry point** in front of a group of subsystems (`InventoryService`, `TargetPaymentGateway`, `ShippingService`), hiding multi-step orchestration and rollback logic behind `facade.place_order(...)`.

**Picture it**: Think of two helpers on a trip abroad: a **travel plug adapter** reshapes a foreign plug so it fits a local wall socket (Adapter—translating one incompatible interface into the one you expect), while a **hotel concierge** lets you make one call to arrange a taxi, dinner, and tickets instead of coordinating three places yourself (Facade—one simple entry point over several subsystems). Neither replaces the underlying power grid or local businesses; they just make them usable cleanly.

**Where the picture stops**: at complexity. A physical plug only matches pin shapes, whereas a software adapter must also translate units and errors, and a facade that tries to handle every rare request can quietly grow into a bloated god object.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994):
- **Object Adapter** (`LegacyPaymentAdapter`): composes the adaptee (`LegacyPaymentVendorSdk`), implements the target `Protocol` (`TargetPaymentGateway`), converts integer `amount_cents` to formatted decimal strings via `Decimal` (avoiding binary float drift), validates responses, and translates `LegacyVendorSdkError` into `PaymentGatewayError`.
- **Facade** (`ECommerceOrderFacade`): takes the subsystems via dependency injection and exposes one domain workflow (`place_order(...)`) that reserves stock, charges payment, schedules shipping, and compensates earlier steps (`release_stock`, `refund`) if a later step fails.

```mermaid
flowchart LR
    Client[Checkout Controller] --> Facade[ECommerceOrderFacade]
    Facade --> Inv[InventoryService]
    Facade --> Ship[ShippingService]
    Facade -->|"TargetPaymentGateway (cents)"| Adapter[LegacyPaymentAdapter]
    Adapter -->|"make_transaction (USD str)"| Legacy[LegacyPaymentVendorSdk]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/08_adapter_facade/pattern.py
```

---

## 3. Use cases
1. **Adapter — Wrapping third-party SDKs and legacy APIs (Anti-Corruption Layer)**: Isolating Stripe, Adyen, Twilio, or OpenAI/Anthropic SDKs behind internal `Protocol`s so swapping providers or upgrading a breaking SDK version only touches one adapter class.
2. **Adapter — Unit conversion and error normalization**: Converting integer minor units (cents) to vendor formats, XML/SOAP responses to domain dataclasses, and vendor HTTP/SDK errors into stable domain exceptions.
3. **Facade — Checkout and onboarding workflows**: Combining inventory reservation, payment capture, shipping creation, and compensation behind one `place_order()` call so callers do not duplicate ordering or rollback bugs.
4. **Facade — LLM Gateway / storage front-doors**: Presenting one `complete(request)` method that internally coordinates caching, token budgets, circuit breakers, retries, and provider fallback.

---

## 4. When not to use it
- **Adapter when you own and can cleanly refactor both sides**: If an internal module has an awkward signature and has few callers, fix the module directly instead of stacking adapters over legacy internal code.
- **Facade that becomes a "God Object"**: If a Facade starts absorbing deep business rules, persistence logic, and 40 unrelated methods, it stops being a thin coordinator and becomes a tangled monolith. Split into focused application services/facades per workflow.
- **Callers frequently need full fine-grained control over subsystems**: A Facade should simplify the *common* 90% workflow without preventing advanced callers from accessing subsystems when genuinely needed.

---

## 5. Trade-offs

| Dimension | Adapter | Facade |
| :--- | :--- | :--- |
| Intent | Make an **incompatible interface** conform to an existing `Protocol` | Give a **simpler interface** over a complex multi-part subsystem |
| Interface shape | Matches a predefined target interface | Invents a new, higher-level convenience interface |
| Scope | Usually wraps **one** class/SDK | Usually orchestrates **several** subsystems |
| Risk if overused | Extra translation layers / lossy mappings between models | God-object facade or hidden partial-failure states |

---

## 6. What goes wrong
1. **Leaking vendor-specific exceptions out of an Adapter**: If `LegacyPaymentAdapter` lets `LegacyVendorSdkError` bubble straight to callers, callers end up writing `except LegacyVendorSdkError:`, re-creating the exact coupling the adapter was supposed to hide.
   - *Fix*: Catch vendor exceptions at the adapter boundary and raise a domain exception (`PaymentGatewayError`) chaining `from exc`.
2. **Float drift in currency conversion**: Computing `dollars = amount_cents / 100.0` introduces binary floating-point rounding inaccuracies when multiplied or formatted across currencies.
   - *Fix*: Use `Decimal(amount_cents) / Decimal(100)` inside the adapter boundary and keep integer minor units everywhere internally.
3. **Facade leaks resources on partial failure**: Reserving inventory, failing payment, and returning `False` without calling `release_stock()` permanently locks inventory. Failing shipping after charging payment without refunding steals money.
   - *Fix*: Track completed steps in the Facade and compensate (`release_stock`, `refund`) on downstream failure—and in distributed microservices, use a durable **Saga** with idempotency keys rather than relying solely on in-process `try/except`.
4. **Blindly trusting malformed third-party responses**: Checking `response.get("status") == "SUCCESS"` without verifying `tx_id` is non-empty leaves you unable to refund or reconcile the transaction later.
   - *Fix*: Validate required response fields at the adapter boundary and raise `PaymentGatewayError` on contract violations.

---

## 7. Interview questions

1. **How is Adapter different from Facade, and when would you use both together?**
   - *Answer*: **Adapter** makes an *existing incompatible interface* match a target `Protocol` (1-to-1 translation). **Facade** creates a *new simplified interface* over multiple collaborating subsystems. They compose naturally—as in `pattern.py`, where `ECommerceOrderFacade` orchestrates `InventoryService`, `ShippingService`, and a `LegacyPaymentAdapter` wrapping a legacy vendor SDK.
   - *Follow-up*: How does Adapter relate to Domain-Driven Design's **Anti-Corruption Layer (ACL)**? An ACL is an architectural-scale Adapter (often combining adapters, translators, and facades) that prevents a legacy/external system's data model and error semantics from polluting your core domain.

2. **Object Adapter (composition) vs. Class Adapter (multiple inheritance): which do you prefer in Python?**
   - *Answer*: Prefer **Object Adapter** (wrapping the adaptee instance via `self._sdk`). It lets one adapter work with any subclass or fake of the adaptee, hides the adaptee's incompatible methods from callers, and avoids MRO diamond conflicts from multiple inheritance.
   - *Follow-up*: Is there ever a reason to use Class Adapter? Only rarely when you must override a protected hook method inside a base class you cannot modify—and even then, verify you don't accidentally expose the adaptee's unwanted public methods.

3. **In `ECommerceOrderFacade.place_order`, what happens if `shipping` fails AND the compensating `refund()` call ALSO fails (e.g., network outage)?**
   - *Answer*: In-process compensation in a Facade cannot guarantee atomicity across network calls if the process crashes or the refund call times out. In distributed systems, you upgrade the Facade's orchestration to a durable **Saga** (persisting step state in a DB + retrying compensating actions with an idempotency key, alerting a dead-letter/reconciliation queue if retries exhaust).
   - *Follow-up*: Why did we pass `idempotency_key=order_id` to `charge()`? So if a network timeout causes a retry of `ord-1`, the payment provider deduplicates the charge instead of billing the customer twice.

4. **How do you tell when a Facade has crossed the line into a "God Object"?**
   - *Answer*: A good Facade is a thin coordinator that delegates business logic to cohesive subsystems and owns only workflow sequencing and error handling. It has become a God Object when it contains complex domain rules itself, holds lots of unrelated state, or grows dozens of methods serving unrelated user personas.
   - *Follow-up*: How do you refactor a bloated Facade? Split it by bounded context or use case (e.g., `CheckoutFacade`, `ReturnsFacade`, `SubscriptionFacade`) and move domain invariants down into the underlying domain services/entities.

5. **Can an Adapter hide every difference between two third-party APIs (e.g., Stripe vs. a synchronous bank transfer)?**
   - *Answer*: No—syntactic differences (method names, field names, cents vs. dollars) adapt cleanly, but **semantic differences** (instant capture vs. asynchronous 3-day bank settlement, partial refunds vs. void-only) cannot be faked without lying to callers. When semantics diverge fundamentally, model the richer common domain concept (e.g., `PENDING` vs. `SETTLED` status) rather than hiding async settlement behind a synchronous `bool`.
   - *Follow-up*: What breaks if you return `True` for a `PENDING` bank transfer? The Facade immediately ships a $2,499 laptop before funds actually clear.
