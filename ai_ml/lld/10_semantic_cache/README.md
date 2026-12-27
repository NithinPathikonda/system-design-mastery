# AI/ML Machine Coding: Semantic Cache for LLMs
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: reusing answers for differently worded questions without leaking across tenants, returning stale entries after invalidation, or letting 50 identical misses stampede the LLM at once.
- **Picture it**: a help desk keeping a binder of answered questions per customer, grouped by meaning. If a colleague is already asking the specialist the exact same question, everyone else waits for that one answer instead of calling the specialist 50 times.
- **Key idea**: partition by `(tenant, model, system_prompt)`, run *two-tier lookup* (exact prompt then cosine similarity), coalesce concurrent misses via *single-flight* `Event`s outside the lock, and bump a partition *generation* counter on invalidation.
- **Why the simple way fails**: caching across tenants or without a generation check lets an in-flight call started before invalidation write a 2024 price back into the cache after the 2025 price was deployed.
- **Remember**: "Partition by tenant, model, and system prompt, coalesce concurrent misses with single-flight, and guard cache writes with a generation counter."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | Partition key `(tenant, model, system_prompt_hash)`, `_CacheEntry`, `OrderedDict` LRU | Ask: should non-zero `temperature` bypass caching, and should embedder errors fail open? |
| 10–25 | Exact normalized lookup + external embed + cosine similarity scan with TTL expiry | Skip embedding completely on an exact prompt hit |
| 25–40 | Single-flight `_InFlight` coalescing with `threading.Event` and `wait_timeout_s` | Only one leader runs `compute_fn()` outside the lock; followers wait |
| 40–50 | `invalidate_partition()` bumping `_generation` + `reconcile_computation()` | Discard stale writes if `_generation` advanced while the LLM ran |
| 50–60 | Idempotency keys, fault-isolated `on_metric`, stampede and invalidation tests | Test 20 concurrent identical misses and invalidation mid-flight |

| Operation | Cost | Why |
|---|---|---|
| Exact cache hit | O(len(prompt) + len(system_prompt) + M) | Hashes system prompt and runs `_evict_expired_locked()` over all `M <= max_entries` entries under lock; skips embedder and LLM |
| Semantic cache hit | O(len(prompt) + len(system_prompt) + M + P × d) + embed I/O | Sweeps `M` entries for TTL and runs a cosine dot-product scan over `P` partition entries of dim `d` under lock |
| Cache miss (leader) | Same as semantic lookup + LLM I/O + O(M) | Calls `compute_fn()` outside lock, then inserts via `_put_entry_locked()` (which sweeps `M` entries and evicts LRU) |
| `invalidate_partition()` | O(len(system_prompt) + P) | Deletes all `P` entries in the partition and increments its generation counter |
| Memory | O(max_entries × (d + len(text)) + idempotency_keys + invalidated_partitions) | Cache entries are bounded by `max_entries`; `_idem` and `_generation` stay in memory |

---

## 6. Interviewer Follow-ups
1. **Why is a semantic cache dangerous when a prompt includes subtle negation ("approve" vs. "do not approve") or entity IDs?**
   The two sentences use almost the same words, so their vectors are close, but the right answers are opposite. Use a strict threshold, require numbers, IDs and negations to match exactly, and skip the cache for actions.
2. **Why must `model_version` and `system_prompt_hash` be part of the partition key?**
   Both change the answer. Without them, an upgrade or a new system prompt would keep returning answers from the old one.
3. **How do you scale semantic lookup from 10,000 entries to 10M entries without linear scans?**
   Use an ANN index, separated or filtered by partition, and spread it over machines. Expired entries must also be removed from the index.
4. **When should a semantic cache fail open vs. fail closed on an embedder outage?**
   Normally fail open: a cache only saves money and time, so call the model directly. But if the model cannot handle all the traffic without the cache, also limit or reject requests, or the outage spreads.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/10_semantic_cache/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class SemanticCache {
        +get_or_compute(tenant_id, model_version, prompt, compute_fn, system_prompt, temperature, wait_timeout_s, idempotency_key) CacheResult
        +reconcile_computation(request_id, completed_response) Optional
        +invalidate_partition(tenant_id, model_version, system_prompt) int
        +unknown_computations() list
        +size() int
    }
    class Embedder {
        <<interface>>
        +int dim
        +embed(text) tuple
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
    SemanticCache "1" *-- "many" _CacheEntry : one shared LRU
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
    Note over SC: exact match, then embed outside the lock, then cosine search in the partition
    Note over SC: miss: create _InFlight
    F->>SC: same prompt at the same time
    Note over SC: follower waits on the _InFlight event
    SC->>C: compute_fn, outside the lock
    alt answered
        C-->>SC: ComputeResponse ok
        Note over SC: store it only if cacheable and the generation has not changed
        SC-->>L: COMPUTED
        SC-->>F: COALESCED
    else declined
        C-->>SC: not ok
        SC--xL: ComputeDeclinedError
        SC--xF: ComputeDeclinedError
    else no answer
        C--xSC: timeout
        Note over SC: save _UnknownComputation with its generation
        SC--xL: ComputeOutcomeUnknownError
        SC--xF: ComputeOutcomeUnknownError
        L->>SC: reconcile_computation(request_id, completed_response)
        Note over SC: store it only if invalidate_partition() has not run since
    end
```

**Say while drawing:** Cache partitions isolate entries by `(tenant_id, model_version, system_prompt)` so one tenant or prompt version can never read another's answer. Concurrent misses on the same normalized prompt coalesce behind one `_InFlight` event, and stamping each computation with its partition `generation` stops a stale `reconcile_computation()` from repopulating an invalidated partition.

