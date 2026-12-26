# AI/ML Machine Coding: Multi-Provider LLM Gateway
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.10+` (standard library only)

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
1. Budgets live in one process. How do you share them across 20 gateways?
2. A stream fails halfway. Can you still fall back?
3. What are the risks of a semantic (similar-prompt) cache?
4. Why reserve before the call instead of checking and deducting after?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/03_llm_gateway/solution.py
```
