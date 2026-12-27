# AI/ML Machine Coding: Multi-Provider LLM Gateway
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- One API over several model providers, with pluggable routing.
- Retry transient errors, then fall back to the next provider.
- Enforce a token budget per tenant and cache repeatable answers.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Budgets hold under parallel requests.
- Invalid requests are never retried.
- A failing provider stops receiving traffic and recovers by itself.
- Cached answers never cross tenants.

---

## 3. Recommended Design Patterns
- Facade: `LLMGateway`
- Strategy: routing
- State: circuit breaker
- Adapter: one class per provider

---

## 4. What the Self-Check Must Prove
- Fallback, circuit opening, and recovery through one probe.
- Cache isolation, and no caching when temperature is above 0.
- 50 parallel reservations never exceed the budget.

---

## 5. Interviewer Follow-ups
1. **Budgets live in one process. How do you share them across 20 gateways?**
   Keep the budget in a shared store and reserve with one atomic operation. Or give each gateway a small slice of the budget at a time: fewer calls, but less exact. Decide what happens when the store is down.
2. **A stream fails halfway. Can you still fall back?**
   Freely before the first token. After that the user has seen text, and another model will not continue it the same way. End with a clear error, or restart and let the client replace the partial answer.
3. **What are the risks of a semantic (similar-prompt) cache?**
   Prompts can be close in meaning space and need different answers, such as "cancel" and "do not cancel". Also a risk: showing one user's private answer to another. Isolate by tenant, use a strict threshold and skip personal questions.
4. **Why reserve before the call instead of checking and deducting after?**
   Parallel calls would all see the same remaining budget and all pass. Reserving the worst case makes each call count at once; the unused part is returned afterwards.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/03_llm_gateway/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class LLMGateway {
        +complete(request) LLMResponse
    }
    class RoutingStrategy {
        <<interface>>
        +order(request, providers) List
    }
    class PriorityRouting {
        +order(request, providers) List
    }
    class CheapestFirstRouting {
        +order(request, providers) List
    }
    class LLMProvider {
        <<interface>>
        +str name
        +float cost_per_1k_tokens
        +complete(request) Completion
    }
    class CircuitBreaker {
        +state() CircuitState
        +try_acquire() bool
        +record_success()
        +record_failure()
    }
    class TokenBudget {
        +reserve(tenant_id, tokens)
        +settle(tenant_id, reserved, actual)
        +committed(tenant_id) int
    }
    class ResponseCache {
        +get(request) LLMResponse
        +put(request, response)
    }
    LLMGateway --> RoutingStrategy
    RoutingStrategy <|.. PriorityRouting
    RoutingStrategy <|.. CheapestFirstRouting
    LLMGateway "1" o-- "many" LLMProvider
    LLMGateway "1" *-- "many" CircuitBreaker : one per provider
    LLMGateway --> TokenBudget
    LLMGateway --> ResponseCache
```

### Circuit breaker states
```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: record_failure() reaches threshold
    OPEN --> HALF_OPEN: try_acquire() after cooldown
    HALF_OPEN --> CLOSED: record_success()
    HALF_OPEN --> OPEN: record_failure()
```

**Say while drawing:** `LLMGateway` checks `ResponseCache` first, reserves worst-case tokens atomically in `TokenBudget`, and releases all locks before calling any `LLMProvider`. Each provider has its own `CircuitBreaker` so a failing primary opens and falls through to backups, and `settle()` always runs in a `finally` block so failed calls never leak tenant quota.

