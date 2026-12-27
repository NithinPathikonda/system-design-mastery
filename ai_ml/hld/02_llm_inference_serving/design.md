# System Design Architecture: LLM Inference Serving

## 1. Requirements & Scope
- **Functional**: streaming chat completions, cancellation, per-tenant quotas, multiple model versions.
- **Non-functional**: TTFT P95 < 1 s; inter-token latency ~25 ms; 99.9% availability; interactive traffic goes ahead of batch jobs.
- **Out of scope**: training.

---

## 2. Scale & Back-of-the-Envelope Estimation
*Assumptions*: 80 layers, 8 KV heads, head dim 128; FP8 weights, FP16 KV cache; nodes with 8 × 80 GB GPUs; 500 req/s peak with 2,000 input and 400 output tokens; half of input tokens hit the prefix cache.

**Memory per node**
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Weights | 70B × 1 B | 70 GB |
| Usable | 640 GB × 0.9 | 576 GB |
| Left for KV cache | 576 − 70 | ~500 GB |
| KV per token | 2 × 80 × 8 × 128 × 2 B | ~328 KB |
| KV per request (avg 2,200 tokens) | 2,200 × 328 KB | ~0.72 GB |

**Fleet size**. The per-node rates below are placeholders; **benchmark them on your own hardware**.
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Decode load | 500 × 400 = 200k tok/s ÷ *8k per node* | 25 nodes |
| Prefill load | 500 × 2,000 × 50% = 500k tok/s ÷ *40k per node* | 12.5 nodes |
| Compute total | 37.5 ÷ 0.7 target utilization | **~54 nodes** |
| Requests in flight | 500 × (0.5 s + 400 × 25 ms), Little's law | ~5,250 |
| Memory total | 5,250 × 0.72 GB ÷ 500 GB | ~8 nodes |

**Reading the numbers**: this workload is compute-bound (54 ≫ 8). With 100k-token prompts the KV cache per request grows about 50×, and memory can become the limit instead.

---

## 3. API Contracts & Data Schema
- `POST /v1/chat/completions` `{model, messages, max_tokens, stream, priority}` → SSE
- Client disconnect cancels generation and frees its KV cache
- `429` with `Retry-After` when shedding load

```sql
model_deployments(model_id, version, weights_uri, quantization, status)
tenant_quotas(tenant_id PK, tokens_per_minute, max_concurrency, priority)
usage_events(request_id PK, tenant_id, model_version, input_tokens, cached_tokens, output_tokens, ts)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    C[Clients] --> GW[API gateway: auth and token quotas]
    GW --> R[Router: prefix- and load-aware]
    R --> W1
    R --> W2
    subgraph W1[Model node 1]
        S1[Continuous batching scheduler] --> G1[8 GPUs]
        G1 --- K1[(KV cache)]
    end
    subgraph W2[Model node N]
        S2[Continuous batching scheduler] --> G2[8 GPUs]
        G2 --- K2[(KV cache)]
    end
    W1 -.->|queue depth, KV use| R
    W2 -.->|queue depth, KV use| R
    Reg[(Weights store)] --> W1
    Reg --> W2
    GW --> U[Usage events] --> Bill[Metering]
    M[Autoscaler] -.-> W2
```

### Key flow
```mermaid
sequenceDiagram
    participant C as Client
    participant GW as API Gateway
    participant R as Prefix-Aware Router
    participant Node as Model Node (Scheduler)
    participant KV as Paged KV Cache

    C->>GW: POST /v1/chat/completions (stream=true, priority)
    Note over GW: Check tenant token quota (TPM / concurrency) & fleet queue wait
    alt Quota exceeded or cluster overloaded
        GW-->>C: 429 Too Many Requests (Retry-After; shed batch traffic first)
    else Admitted
        GW->>R: Forward request
        Note over R: Hash tenant-scoped leading tokens; spill to least-loaded node if hot
        R->>Node: Dispatch to selected node
        Node->>KV: Look up prefix blocks & allocate paged blocks on demand
        Note over Node: Run chunked prefill, then join continuous batching decode loop
        Node-->>C: SSE token stream
        alt Client disconnects mid-stream
            C--xGW: Close connection
            GW->>Node: Cancel generation
            Node->>KV: Free KV cache blocks immediately
        else Model node crashes mid-stream
            Node--xR: Node failure (KV cache lost)
            R-->>C: Re-prefill prompt + emitted tokens on healthy node (or clear error)
        end
    end
```

**Say while drawing:** "Routing hashes the tenant-scoped prompt prefix for KV reuse while spilling to the least-loaded node when a popular prefix gets hot. Inside the node, chunked prefill and paged KV blocks keep one long prompt from stalling interactive decode streams, and disconnects cancel immediately so KV memory is freed right away."

---

## 5. SDE-III Deep Dives & Bottlenecks
### Continuous batching
Static batching waits for the longest answer: a 10-token reply holds its slot while a neighbour writes 1,000 tokens. Continuous batching schedules **per decode step**: finished sequences leave and waiting ones join immediately.

### Long prompts stall everyone else
One 50k-token prefill can freeze streaming for all requests on the node.
1. **Chunked prefill**: split it and interleave with decode steps. Simple; try it first.
2. **Prefill/decode disaggregation**: separate GPU pools, with the KV cache sent over a fast network. Each side scales on its own, at the cost of transfer and complexity.

### KV cache management
Reserving `max_tokens` for every request wastes memory because most stop early. Allocate fixed-size blocks on demand, like OS paging. When blocks run out, preempt the newest low-priority request and recompute it later.

### Prefix caching and routing
Requests sharing a system prompt can reuse its KV blocks, but only on the node that has them. Round-robin scatters them. Route by a hash of the leading tokens, but **spill to the least-loaded node** when the preferred one is busy, or a popular prompt becomes a hot spot. Scope shared prefixes by tenant, because cache-hit timing can reveal another tenant's prompt.

### Making decode cheaper
| Technique | Gains | Costs |
| :--- | :--- | :--- |
| Quantization (FP8, INT4) | Less memory and bandwidth | Possible quality loss; evaluate |
| Speculative decoding | Lower latency per stream | Little gain when the GPU is already saturated |
| Smaller model for easy requests | Largest savings | Needs a reliable router |

### Overload and autoscaling
CPU usage says nothing here, and GPU utilization reads near 100% even at small batches. Scale on **queue wait time and KV cache usage**. Loading 70 GB takes minutes, so keep warm spare nodes and local weight copies. During the gap: shed batch traffic first, cap `max_tokens`, and return `429` early.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Node dies mid-stream | KV cache is lost. Re-prefill prompt + tokens already sent on another node, or return a clear error |
| Bad new version | Canary on quality and latency; roll back through the router |
| One tenant floods | Token-based quotas and weighted fair queuing; request counts hide huge prompts |

---

## 6. Interview Checklist
- [ ] Separated prefill (TTFT) from decode (ITL)
- [ ] Computed KV cache size and named the binding limit
- [ ] Explained continuous vs static batching
- [ ] Routed for prefix reuse without creating hot spots
- [ ] Scaled on queue time, with load shedding for the gap
