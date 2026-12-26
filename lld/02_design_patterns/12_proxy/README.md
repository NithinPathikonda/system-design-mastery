# Proxy Pattern (Structural)

## 1. In one minute
A Proxy is a stand-in object implementing the **exact same interface** as a real service so it can **control access to, lazily initialize, cache, or forward calls** to that real object transparently. Callers talk to `DocumentVault` or `EmbeddingModel` without knowing whether they are hitting a local object, a permission-enforcing gate (`ProtectedDocumentProxy`), a lazy loader (`LazyModelProxy`), or a remote RPC stub.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Proxy comes in four classic variants:
1. **Protection Proxy** (`ProtectedDocumentProxy` in [pattern.py](./pattern.py)): runs live ACL authorization *before* touching the cache or `RealDocumentVault`, records an audit trail, and **fails closed** (`AccessDeniedError`) if the policy engine raises an error.
2. **Virtual Proxy** (`LazyModelProxy` in [pattern.py](./pattern.py)): defers loading multi-gigabyte ML model weights until the first `embed()` call, synchronizes initialization so concurrent callers trigger only one load, does not cache a failed load, and runs inference outside the init lock.
3. **Remote Proxy**: local stub (such as a gRPC or HTTP client stub) that serializes arguments, sends them across the network, and returns the remote result as if it were a local method call.
4. **Smart / Caching Proxy**: adds reference counting, caching, or rate limiting around a real subject while keeping the same interface.

```mermaid
flowchart LR
    Caller[Client] -->|"read_document(principal, doc_id)"| P[ProtectedDocumentProxy]
    P --> ACL{Live ACL Check}
    ACL -->|denied or error| Deny[AccessDeniedError - fail closed]
    ACL -->|allowed| Cache{In Cache?}
    Cache -->|hit| Caller
    Cache -->|miss| Real[RealDocumentVault]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/12_proxy/pattern.py
```

---

## 3. Use cases
1. **Authorization & RBAC gates (Protection Proxy)**: Enforcing document permissions and audit logging in front of a RAG document store or secrets vault so unauthorized callers never trigger backend reads or bypass ACLs via cached entries.
2. **Lazy loading of heavy resources (Virtual Proxy)**: Deferring loading large ML models, ORM lazy relationships (SQLAlchemy/Django querysets), or high-resolution media blobs until first access so startup stays fast and unused resources consume zero memory.
3. **RPC client stubs (Remote Proxy)**: Auto-generated gRPC/Thrift client stubs that hide sockets, protobuf serialization, and deadlines behind an idiomatic method interface.
4. **Rate-limiting and connection-pooling proxies**: Placing a controlled proxy in front of an external API client or database connection to enforce quotas and transparent reconnection.

---

## 4. When not to use it
- **Callers need to arbitrarily stack multiple independent layers**: If you want callers to combine `Metrics(Cache(Retry(Service)))` in varying permutations, that is the **Decorator** pattern (caller-composed), not Proxy (subject-managed policy/lifecycle).
- **You need to change the interface**: If the underlying class has incompatible method signatures or units, use an **Adapter**.
- **Hiding network latency behind a deceptive "local" property**: Remote Proxies and ORM lazy-loading proxies can silently trigger N+1 database queries inside a `for user in users: print(user.profile.bio)` loop! Make network/I/O boundaries explicit when latency or failure modes matter.

---

## 5. Trade-offs

| Dimension | Proxy | Decorator | Direct Access |
| :--- | :--- | :--- | :--- |
| Interface vs. Real Subject | Identical | Identical | N/A |
| Lifecycle ownership | Proxy often creates/manages the Real Subject (e.g., Virtual Proxy) | Caller creates the subject and passes it in | Caller creates and calls directly |
| Primary goal | Access control, lazy loading, remote stubbing | Composable extra responsibilities | Simplicity, zero indirection |
| Hidden cost risk | Lazy/remote proxies can mask sudden first-call latency spikes | Deep stacks obscure call order | Cost is always obvious |

---

## 6. What goes wrong
1. **Checking cache BEFORE authorization (ACL bypass)**: If a Caching Proxy wraps a Protection Proxy—or checks `self._cache` before calling `is_allowed()`—an authorized HR admin populates the cache and an unauthorized intern immediately reads the cached secret!
   - *Fix*: Always run live authorization checks *before* cache reads (or partition caches strictly by verified principal/ACL version).
2. **Failing open when the ACL / policy store throws an exception**: Catching `except ConnectionError: allowed = True` turns an ACL outage into a total data breach.
   - *Fix*: Always **fail closed** (`AccessDeniedError`) whenever authorization cannot be positively verified.
3. **Virtual Proxy race condition or stuck failed load**: Checking `if self._real is None: self._real = self._loader()` without a lock lets 12 concurrent threads load a 10 GB model 12 times (OOM!). Conversely, setting a `_loaded = True` flag *before* `_loader()` finishes leaves the proxy permanently broken if the first load fails.
   - *Fix*: Use double-checked locking, only assign `self._real_model` after `_loader()` succeeds, and run `model.embed()` *outside* `_init_lock`.
4. **N+1 hidden network calls in ORM/Remote Proxies**: Accessing a proxied attribute inside a loop fires 1,000 sequential RPC/SQL calls.
   - *Fix*: Batch/eager-load upfront (`select_related` / `prefetch_related` / batch RPCs) instead of relying on transparent per-item lazy proxies inside loops.

---

## 7. Interview questions

1. **Decorator and Proxy have almost identical UML diagrams. How do you explain the difference clearly in an interview?**
   - *Answer*: The difference is **intent and ownership**. A **Decorator** is assembled by the *caller* to layer additional behaviors dynamically (`Metrics(Cache(DB))`). A **Proxy** represents and controls access to a *specific subject*—often owning its creation (Virtual Proxy), enforcing security boundaries (Protection Proxy), or bridging a network boundary (Remote Proxy)—typically transparently to the caller.
   - *Follow-up*: If you have both a Caching layer and a Protection Proxy, which one MUST be on the outside? **Protection Proxy on the outside** (authorization runs first) so unauthorized users can never receive cached data populated by an authorized user.

2. **In `LazyModelProxy`, why must `model.embed(text)` run *outside* `self._init_lock`?**
   - *Answer*: `_init_lock` exists solely to serialize the one-time expensive model load. Once `self._real_model` is loaded, keeping `_init_lock` held during `embed()` would serialize every concurrent inference request into a single-threaded bottleneck.
   - *Follow-up*: What if the real model itself is NOT thread-safe during inference? Then you need either a pool of model instances, per-model inference locks, or a dynamic batching queue—never conflate initialization locking with inference synchronization.

3. **Why should a Protection Proxy check live ACLs even when a document is already cached?**
   - *Answer*: Permissions get **revoked** (e.g., an employee leaves HR or changes teams). Caching a document without re-checking authorization on every read (or enforcing short revocation SLAs) lets revoked users continue reading sensitive documents until cache TTL expires.
   - *Follow-up*: What happens if the live ACL service is unreachable? Fail closed (`AccessDeniedError`) and log a distinct `DENY_POLICY_ERROR` audit event so operators distinguish an outage from a legitimate user permission denial.

4. **What are the risks of Virtual Proxies in production backend services (like lazy-loading an ML model)?**
   - *Answer*: Lazy loading makes process startup look fast, so health checks pass immediately—and then the **first real user request** suffers a massive latency spike (or crashes with OOM/missing weights) when the model finally loads!
   - *Follow-up*: How do production inference servers handle this? Use **eager warmup during readiness probes** for core production models, and reserve Virtual Proxies for optional/rarely used models (e.g., 50 long-tail tenant adapters where only a few are active on any node).

5. **How does a Remote Proxy fail differently from a local object, and why is "transparent distribution" dangerous?**
   - *Answer*: A local method call either succeeds or throws a logic error in nanoseconds; a Remote Proxy call can time out, fail halfway after the server *already* applied a side effect, or return stale data due to network partitions. Pretending a remote call is identical to a local method hides the need for **timeouts, retries, idempotency keys, and circuit breakers**.
   - *Follow-up*: How do modern RPC interfaces make the remote boundary honest? By accepting explicit `timeout` / context objects, surfacing network/transient exceptions distinctly from domain errors, and exposing async/batch APIs.
