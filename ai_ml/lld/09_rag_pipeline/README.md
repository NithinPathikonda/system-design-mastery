# AI/ML Machine Coding: RAG Pipeline (Chunking, Hybrid Search, Citations)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: retrieving relevant chunks quickly while enforcing live document permissions, rejecting made-up citations, and handling LLM timeouts safely.
- **Picture it**: a paralegal preparing a cited legal brief from a locked filing room. They pull memos matching both exact codes and meaning, check your clearance badge on every memo before reading it, and verify every footnote points to a real memo on the desk.
- **Key idea**: fuse *BM25* and *cosine vector* rankings with *Reciprocal Rank Fusion*, walk results in batches through a fail-closed live `ACLAuthorizer` outside the lock, and check every cited `chunk_id` in code.
- **Why the simple way fails**: taking the top 5 vector hits first and filtering permissions afterward can return 0 results when a user may read only 10 of the 1,000 indexed memos, because all 5 hits can be memos they may not see, and stale cached answers leak revoked files.
- **Remember**: "Fuse keyword and vector search with RRF, filter permissions live and fail closed, and verify every citation against retrieved chunk IDs."

---

## 1. Functional Requirements (FR)
- Ingest documents with overlapping word-based chunking, tenant scoping, and document versioning/re-indexing (`ingest_document`, `delete_document`).
- Retrieve relevant passages using **hybrid search**: BM25 lexical scoring + cosine vector similarity merged via **Reciprocal Rank Fusion (RRF)**.
- Enforce tenant isolation at index-lookup time **and** verify returned document IDs against a live `ACLAuthorizer` before building the prompt (failing closed on ACL errors/timeouts).
- Generate grounded answers via an `LLMGenerator` with verified citations (`[doc_id#chunk_idx]`), rejecting hallucinated citation IDs.
- Support idempotent queries (`idempotency_key`), safe handling of external timeouts/declines, and explicit reconciliation for ambiguous LLM timeouts.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during external calls**: `Embedder`, `ACLAuthorizer`, `LLMGenerator`, and audit listeners all execute strictly outside pipeline locks.
- **No cross-tenant or revoked-ACL leaks**: tenant filter runs inside retrieval and live ACL verification fails closed if the ACL service errors or times out.
- **External call resilience**: every external call handles timeout, decline, retry, and two concurrent requests at once; `UNKNOWN` LLM outcomes are tracked and resolvable via `unknown_generations()` and `reconcile_generation()`.
- **Hallucinated citation guard**: citations referencing documents outside the authorized retrieved context are rejected (`InvalidCitationError`).

---

## 3. Recommended Design Patterns
- **Pipeline / Facade**: `RAGPipeline` orchestrates chunking, indexing, hybrid retrieval, ACL verification, generation, and citation checks.
- **Strategy / Protocol**: pluggable `Chunker`, `Embedder`, `ACLAuthorizer`, and `LLMGenerator`.
- **Idempotency & Reconciliation State Machine**: `IN_PROGRESS` -> `COMPLETED` / `UNKNOWN` -> reconciled.

---

## 4. What the Self-Check Must Prove
- Overlapping chunking, hybrid BM25 + vector RRF outperforming single-signal lookup (exact code + semantic phrasing), and clean document deletion.
- Strict tenant isolation, live ACL revocation blocking stale indexed documents, and fail-closed behavior when ACL times out.
- Hallucinated citations rejected (`InvalidCitationError`).
- External call checks: embedder timeout/decline, LLM decline, LLM timeout -> `UNKNOWN` -> `reconcile_generation()`, idempotent retry without double LLM call, and two concurrent identical requests at once (only 1 LLM call).
- Fault-isolated audit listener running outside locks.
- Documents the user cannot see never crowd out permitted ones, and a replayed answer is refused once access to a source is revoked.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Document`, `Chunk`, `OverlappingWordChunker`, external protocols (`Embedder`, `ACLAuthorizer`, `LLMGenerator`) | Ask: must permissions fail closed if the ACL service times out? |
| 10–25 | `ingest_document()`, `delete_document()`, and tenant-scoped BM25 + cosine scoring | Run `Embedder.embed()` outside the lock; normalize vectors once on ingest |
| 25–40 | `retrieve()` with Reciprocal Rank Fusion (`1 / (60 + rank)`) and batched live ACL filtering | Walk RRF hits in batches so unauthorized docs never crowd out permitted ones |
| 40–50 | `query()` with code-verified citations (`InvalidCitationError`) and LLM call outside lock | Re-check live ACL on idempotent replay so revoked docs never leak |
| 50–60 | `UNKNOWN` timeout reconciliation (`reconcile_generation`), fault-isolated listeners, race tests | Test ACL outage, hallucinated citations, and concurrent identical queries |

| Operation | Cost | Why |
|---|---|---|
| `ingest_document()` | O(W_doc + C × (d + W_chunk) + C_old × U_old + C × U) + embed I/O | Chunks, calls batch embedder outside lock, normalizes `C` vectors of dim `d`, and atomically swaps chunk index and `_doc_freq` |
| `delete_document()` | O(C_doc × U) | Removes the document's `C_doc` chunks and decrements `U` unique term counts in `_doc_freq` |
| `retrieve()` | O(N_total + V_t + N_t × (Q + d + log N_t)) + embed & ACL I/O | Scans global `_chunks` (`N_total`) and copies tenant vocabulary `V_t` under lock, runs BM25 + dot products, three `sort()`s over `N_t`, and batched ACL calls |
| `query()` / `reconcile_generation()` | O(retrieve + top_k + cited + listeners) + LLM I/O | Validates every cited chunk ID against retrieved chunks and notifies listeners outside lock |
| Memory | O(N_total × (d + U) + idempotency_keys) | Chunks, normalized embeddings, term counters, and unbounded `_idem` answer cache stay in memory |

---

## 6. Interviewer Follow-ups
1. **Why run a live ACL check after hybrid retrieval even if you already filter by tenant/group inside the index?**
   The index is a copy and can be behind. If access was removed a minute ago, only the live check knows. The index filter still helps, because it stops forbidden documents from filling the results.
2. **Why combine BM25 with vector search using Reciprocal Rank Fusion (`1 / (k + rank)`) instead of adding raw BM25 and cosine scores?**
   The scores have different scales: BM25 has no upper limit and changes with the query, cosine is at most 1. RRF uses only positions, so nothing must be tuned to match. It loses how much better one result was.
3. **How do you handle an LLM timeout when the request may have billed tokens or triggered a downstream side effect?**
   The result is unknown, so record it and check by request ID before trying again with the same key. If generating text has no side effect, a retry risks only extra cost.
4. **What changes when moving from an in-memory index to 500M chunks across shards?**
   Replace the full scan with an ANN index and an inverted index, split over shards, and merge each shard's best results. Ingest through a queue, add replicas, and rerank only the top results. BM25 statistics per shard differ slightly.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/09_rag_pipeline/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class RAGPipeline {
        +ingest_document(doc) list
        +delete_document(tenant_id, doc_id) bool
        +retrieve(tenant_id, user_id, query, top_k) list
        +query(tenant_id, user_id, query, top_k, idempotency_key) RAGAnswer
        +reconcile_generation(request_id, completed_response) Optional
    }
    class Chunker {
        <<interface>>
        +chunk(doc) list
    }
    class OverlappingWordChunker {
        +chunk(doc) list
    }
    class Embedder {
        <<interface>>
        +int dim
        +embed(texts) list
    }
    class ACLAuthorizer {
        <<interface>>
        +allowed_docs(tenant_id, user_id, doc_ids) set
    }
    class LLMGenerator {
        <<interface>>
        +generate(request_id, query, context) GenerationResponse
    }
    class RetrievedChunk {
        +Chunk chunk
        +float rrf_score
        +int bm25_rank
        +int vector_rank
    }
    class RAGAnswer {
        +str request_id
        +str answer
        +tuple citations
        +tuple retrieved
    }
    RAGPipeline --> Chunker
    Chunker <|.. OverlappingWordChunker
    RAGPipeline --> Embedder
    RAGPipeline --> ACLAuthorizer
    RAGPipeline --> LLMGenerator
    RAGPipeline ..> RetrievedChunk : ranks
    RAGPipeline ..> RAGAnswer : returns
```

### Querying with ACL enforcement and timeout reconciliation
```mermaid
sequenceDiagram
    actor C as Caller
    participant P as RAGPipeline
    participant A as ACLAuthorizer
    participant G as LLMGenerator
    C->>P: query(tenant_id, user_id, query, top_k, idempotency_key)
    Note over P: reserve the key under the lock, then release it
    Note over P: rank only this tenant's chunks: BM25 + cosine, fused by RRF
    loop until top_k allowed chunks are found
        P->>A: allowed_docs(tenant_id, user_id, doc_ids)
        A-->>P: allowed doc ids
    end
    break authorizer fails
        A--xP: error
        P--xC: ACLVerificationError, nothing leaks and the key is freed
    end
    P->>G: generate(request_id, query, context)
    alt answered
        G-->>P: ok
        Note over P: every cited chunk must be one we retrieved, else InvalidCitationError
        P-->>C: RAGAnswer
    else declined
        G-->>P: not ok
        P--xC: GenerationDeclinedError, key freed
    else no answer
        G--xP: timeout
        Note over P: save _UnknownGeneration, key becomes UNKNOWN
        P--xC: GenerationOutcomeUnknownError
        C->>P: reconcile_generation(request_id, completed_response)
        Note over P: store the answer, or free the key so the caller can retry
    end
```

**Say while drawing:** Only the tenant's own chunks are ranked, and `ACLAuthorizer.allowed_docs()` then walks that ranking until `top_k` allowed chunks are found. Restricted documents never reach `LLMGenerator`, and an authorizer error fails closed. External embedding and generation calls happen outside locks, and a generator timeout moves the idempotency slot to `UNKNOWN` until `reconcile_generation()` resolves it.

