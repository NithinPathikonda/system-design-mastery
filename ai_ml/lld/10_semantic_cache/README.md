# AI/ML Machine Coding: Semantic Cache for LLMs
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Cache LLM responses by both **exact normalized prompt** (zero embedding cost) and **cosine vector similarity** (`>= similarity_threshold`) over prompt embeddings.
- Strictly scope every cache partition by `(tenant_id, model_version, system_prompt_hash)` so responses never leak across tenants, model upgrades, or system prompt changes.
- Bypass caching when `temperature > 0` (non-deterministic sampling).
- Enforce bounded capacity with **LRU eviction** and per-entry **TTL** via an injectable monotonic clock.
- Coalesce concurrent misses for the same prompt (**single-flight**) so duplicate simultaneous traffic calls the LLM once.
- Handle embedder failures gracefully (configurable fail-open to exact cache + LLM), handle LLM declines/timeouts safely, and resolve ambiguous `UNKNOWN` computations via `reconcile_computation()`.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during external calls**: `Embedder.embed()`, `LLMComputeFn`, and metrics hooks run strictly outside the cache lock.
- **Zero cross-tenant leakage**: tenant A's cached answer is never returned to tenant B even for identical prompts.
- **External call resilience**: tested for embedder timeout/decline, LLM timeout -> `UNKNOWN` -> `reconcile_computation()`, LLM decline (never cached), idempotent retry without double LLM call, and two concurrent misses coalesced into one LLM call.
- **Timeout isolation**: a single-flight follower timing out on `wait_timeout_s` leaves the leader and cache completely intact.

---

## 3. Recommended Design Patterns
- **Proxy / Cache-Aside with Single-Flight**: `SemanticCache` wraps an external LLM compute function with request coalescing.
- **LRU + TTL Cache**: `OrderedDict` maintains recency order inside bounded capacity with lazy TTL expiration.
- **Idempotency & Reconciliation State Machine**: tracks `UNKNOWN` timed-out computations until settled.

---

## 4. What the Self-Check Must Prove
- Exact hit (skips embedder), semantic hit above threshold, semantic miss below threshold, TTL expiry, and LRU eviction.
- Strict tenant, model-version, and system-prompt isolation; `temperature > 0` bypasses cache.
- Single-flight: 10 concurrent identical misses trigger exactly 1 LLM call; a follower timing out on `wait_timeout_s` does not break the leader or subsequent calls.
- Embedder timeout fails open cleanly; LLM decline is not cached; LLM timeout enters `UNKNOWN`, blocks blind retry on the same `idempotency_key`, and resolves via `reconcile_computation()`.
- An answer computed before an invalidation is not stored after it. Note the cache is shared by everyone in a tenant, so never cache answers built from one user's private data.

---

## 5. Interviewer Follow-ups
1. **Why is a semantic cache dangerous when a prompt includes subtle negation ("approve" vs. "do not approve") or entity IDs?**
   The two sentences use almost the same words, so their vectors are close, but the right answers are opposite. Use a strict threshold, require numbers, IDs and negations to match exactly, and skip the cache for actions.
2. **Why must `model_version` and `system_prompt_hash` be part of the partition key?**
   Both change the answer. Without them, an upgrade or a new system prompt would keep returning answers from the old one.
3. **How do you scale semantic lookup from 10,000 entries to 10M entries without linear scans?**
   Use an ANN index, separated or filtered by partition, and spread it over machines. Expired entries must also be removed from the index.
4. **When should a semantic cache fail open vs. fail closed on an embedder outage?**
   Normally fail open: a cache only saves money and time, so call the model directly. But if the model cannot handle all the traffic without the cache, also limit or reject requests, or the outage spreads.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/10_semantic_cache/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class SemanticCache {
        +get_or_compute(tenant_id, model_version, prompt, compute_fn, system_prompt, temperature, wait_timeout_s, idempotency_key) CacheResult
        +reconcile_computation(request_id, completed_response) Optional
        +invalidate_partition(tenant_id, model_version, system_prompt) int
        +unknown_computations() tuple
        +size() int
    }
    class Embedder {
        <<interface>>
        +dim() int
        +embed(text) Sequence
    }
    class _CacheEntry {
        +str entry_id
        +PartitionKey partition
        +str norm_prompt
        +str text
        +float expires_at
    }
    class _InFlight {
        +Event event
        +CacheResult result
        +Exception error
    }
    class _UnknownComputation {
        +str request_id
        +PartitionKey partition
        +int generation
    }
    class CacheResult {
        +str request_id
        +str text
        +LookupSource source
        +float similarity
    }
    SemanticCache --> Embedder
    SemanticCache "1" *-- "many" _CacheEntry : partitioned LRU
    SemanticCache "1" *-- "many" _InFlight : single-flight coalescing
    SemanticCache "1" *-- "many" _UnknownComputation
    SemanticCache ..> CacheResult : returns
```

### Single-flight lookup and invalidation-safe reconciliation
```mermaid
sequenceDiagram
    actor L as Leader caller
    actor F as Follower caller
    participant SC as SemanticCache
    participant C as Compute callable
    L->>SC: get_or_compute(tenant_id, model_version, prompt, compute_fn)
    Note over SC: Check exact match then cosine similarity in partition; on miss create _InFlight
    F->>SC: Concurrent get_or_compute(tenant_id, model_version, prompt, compute_fn)
    Note over SC: Follower waits on _InFlight event without invoking compute_fn
    SC->>C: Invoke compute_fn outside lock
    alt Compute succeeds
        C-->>SC: ComputeResponse ok
        Note over SC: Store _CacheEntry only if cacheable and partition generation unchanged
        SC-->>L: CacheResult COMPUTED
        SC-->>F: CacheResult COALESCED
    else Compute times out
        C--xSC: Timeout
        Note over SC: Record _UnknownComputation with partition generation; wake follower with error
        SC--xL: ComputeOutcomeUnknownError
        L->>SC: reconcile_computation(request_id, completed_response)
        Note over SC: Insert entry only if invalidate_partition() did not bump generation
    end
```

**Say while drawing:** Cache partitions isolate entries by `(tenant_id, model_version, system_prompt)` so one tenant or prompt version can never read another's answer. Concurrent misses on the same normalized prompt coalesce behind one `_InFlight` event, and stamping each computation with its partition `generation` stops a stale `reconcile_computation()` from repopulating an invalidated partition.

