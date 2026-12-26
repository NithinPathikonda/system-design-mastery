# Chain of Responsibility Pattern (Behavioral)

## 1. In one minute
Chain of Responsibility passes a request sequentially through a chain of handlers, where each handler decides either to **stop and return a response** (short-circuit) or **forward the request to the next handler**. HTTP middleware pipelines (`Auth -> RateLimit -> BodyValidation -> Endpoint`) are the classic example: an unauthorized request returns `401` immediately and never reaches validation or business logic.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Chain of Responsibility decouples the sender from the receiver(s):
- **Handler base class** (`MiddlewareHandler`): stores `self._next`, validates against cycles in `set_next()`, and provides default forwarding in `handle(request) -> HttpResponse`.
- **Concrete handlers** (`AuthenticationHandler`, `RateLimitHandler`, `BodyValidationHandler`): each performs one check. On failure it returns an `HttpResponse` (`401`, `429`, `400`, `413`) without calling `super().handle(request)`. On success it delegates downstream.
- **Terminal handler** (`EndpointHandler`): runs the core business action only if every upstream middleware passed.

```mermaid
flowchart LR
    Req[HttpRequest] --> Auth[AuthenticationHandler]
    Auth -->|invalid token| R401[401 Unauthorized]
    Auth -->|valid| Rate[RateLimitHandler]
    Rate -->|quota exceeded| R429[429 Too Many Requests]
    Rate -->|allowed| Val[BodyValidationHandler]
    Val -->|blank or too large| R400[400 / 413 Error]
    Val -->|valid| End[EndpointHandler]
    End --> R200[200 OK]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/06_chain_of_responsibility/pattern.py
```

---

## 3. Use cases
1. **HTTP / gRPC server middleware (FastAPI/Starlette, Django, Express, Netty)**: Request authentication, per-IP/per-tenant rate limiting, payload size & schema validation, tracing headers, and exception-to-status mapping run in a configurable pipeline.
2. **Approval escalations and support routing**: An expense request moves `TeamLead (<= $1k) -> Director (<= $10k) -> VP (> $10k)` until one handler has sufficient authority to approve or deny it.
3. **Structured logging filters and sinks**: A log record passes through level filters, PII redactors, and sampling gates before reaching file or telemetry sinks.
4. **LLM / Agent safety guardrails**: Input prompt passes through `PIIFilter -> JailbreakDetector -> TokenBudgetGuard -> ModelCall` so unsafe or over-budget prompts are blocked before spending inference tokens.

---

## 4. When not to use it
- **Every request must always go to one exact handler based on a key**: Don't walk a linear chain of 20 handlers checking `if req.type == ...`; use a **Factory Registry / router dict** for O(1) dispatch instead.
- **Handlers need branching or parallel fan-out**: A linear chain cannot represent DAGs or parallel execution cleanly—use an explicit **DAG runner** or **Observer** bus.
- **Only two fixed steps exist**: Calling `validate(req); process(req)` directly is clearer than wiring handler nodes.

---

## 5. Trade-offs

| Dimension | Chain of Responsibility | Monolithic `handle_request()` Function | Decorator Stack |
| :--- | :--- | :--- | :--- |
| Adding / reordering checks | Insert or reorder handler nodes cleanly | Edit one growing function | Re-wrap instances at wiring time |
| Short-circuit semantics | Explicit first-class behavior | Early `return` statements | Possible, though usually every layer runs |
| Visibility of full pipeline | Must inspect assembly/wiring site | All checks visible in one function | Must inspect wrapping site |
| Failure if unhandled | Must define a terminal default/fallback | Compiler/linter catches missing return | Core component always exists |

---

## 6. What goes wrong
1. **Accidental cycle (`a.set_next(b).set_next(a)`)**: Without cycle detection when linking handlers, the first request triggers infinite recursion and crashes with `RecursionError`.
   - *Fix*: Walk the downstream chain inside `set_next()` and raise `ChainCycleError` if `self` is reachable.
2. **Wrong handler order creates security or quota bugs**: Putting `AuthenticationHandler` *after* `RateLimitHandler` lets unauthenticated floods still work or lets `BodyValidation` parse untrusted huge payloads before auth; putting `RateLimitHandler` *after* expensive DB-backed auth lets attackers burn auth DB connections before getting throttled.
   - *Fix*: Choose order deliberately based on threat model (e.g., cheap IP rate-limit/payload-cap before expensive auth, or auth before per-user rate limit) and test short-circuit invariants explicitly.
3. **Holding a lock across `super().handle(request)`**: If `RateLimitHandler` keeps `self._lock` acquired while forwarding to the endpoint, every concurrent request from every IP stalls behind one slow endpoint call.
   - *Fix*: Update rate-limit state under `self._lock`, release the lock, and then call `super().handle(request)`.
4. **Returning a bare `bool` or falling off the end silently**: Returning `False` hides *why* a request was rejected (`401` vs `429` vs `400`), and omitting a terminal handler can make unhandled requests look like `200 OK`.
   - *Fix*: Return a structured `HttpResponse(status_code, message, handled_by)` and always terminate the chain with an explicit endpoint or `404/500` fallback handler.

---

## 7. Interview questions

1. **What is the difference between Chain of Responsibility and Decorator?**
   - *Answer*: Both forward calls along a chain of objects sharing an interface. In **Decorator**, every layer typically adds behavior around a mandatory core component (`Metrics -> Cache -> DB`). In **Chain of Responsibility**, each handler independently decides whether to **handle/short-circuit** the request itself or pass it along—and handlers are often assembled as a flat linked pipeline (`set_next`) or list of middleware functions.
   - *Follow-up*: In real web frameworks (like Starlette/FastAPI or Express), which pattern is middleware? A hybrid: it uses Chain of Responsibility's `next(request)` short-circuiting on the way in, plus Decorator-like wrapping on the way out (to add response headers or record total latency).

2. **Why does `AuthenticationHandler` use `hmac.compare_digest` instead of `token == valid`?**
   - *Answer*: Standard string equality (`==`) exits on the first mismatched byte, leaking how many leading characters matched via tiny timing differences (a timing side-channel attack). `hmac.compare_digest` compares in constant time for equal-length strings.
   - *Follow-up*: Does `any(hmac.compare_digest(token, v) for v in valid_tokens)` still leak anything? It can reveal how many tokens exist or stop early on match, though in production you normally look up a hashed token (`sha256(token)`) in a store or verify a signed JWT rather than scanning a list of raw tokens.

3. **How do you prevent a misconfigured chain from hanging or dropping requests silently?**
   - *Answer*: Check for cycles eagerly inside `set_next()` (raising `ChainCycleError`), require a deterministic terminal handler (or explicit fallback `404`/`501` response when `_next is None`), and return a structured `HttpResponse` identifying `handled_by`.
   - *Follow-up*: Would you use a linked list of `set_next()` nodes or an immutable `list[Middleware]` runner in production Python? An immutable list/tuple of middleware iterated by a small `Pipeline` runner is often safer in production because it prevents accidental cycles, avoids deep recursion stacks on long chains, and makes the chain trivially inspectable.

4. **Should `RateLimitHandler` run before or after `AuthenticationHandler`?**
   - *Answer*: It depends on the key you limit by. **IP-based DDoS protection** belongs *before* expensive token/DB authentication so attackers cannot exhaust auth CPU/DB. **Per-user or per-tenant business quotas** belong *after* authentication because you don't know `user_id`/`tenant_id` until the token is verified. Many API gateways run a cheap edge IP limiter first, then Auth, then a per-tenant quota limiter.
   - *Follow-up*: What happens in our sliding-window `RateLimitHandler` if 10 million unique IPs send 1 request each? `self._hits` grows unboundedly—production limiters must evict idle keys (TTL/LRU) or use a bounded store like Redis with key expiration.

5. **How should exceptions raised inside a downstream handler be handled in a middleware chain?**
   - *Answer*: Do not catch and swallow exceptions silently inside individual validators. Instead, place a dedicated **outermost ErrorHandlingMiddleware** at the head of the chain that logs the traceback, increments error metrics, and translates known domain exceptions into `4xx` responses and unexpected exceptions into `500 Internal Server Error` without leaking internals to the client.
   - *Follow-up*: What if a middleware acquired a resource (like a DB connection or concurrency semaphore) before calling `next`? Always release it in a `try/finally` block so downstream exceptions never leak resources.
