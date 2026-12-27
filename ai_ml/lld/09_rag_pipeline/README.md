# AI/ML Machine Coding: RAG Pipeline (Chunking, Hybrid Search, Citations)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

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

## 5. Interviewer Follow-ups
1. **Why run a live ACL check after hybrid retrieval even if you already filter by tenant/group inside the index?**
   The index is a copy and can be behind. If access was removed a minute ago, only the live check knows. The index filter still helps, because it stops forbidden documents from filling the results.
2. **Why combine BM25 with vector search using Reciprocal Rank Fusion (`1 / (k + rank)`) instead of adding raw BM25 and cosine scores?**
   The scores have different scales: BM25 has no upper limit and changes with the query, cosine is at most 1. RRF uses only positions, so nothing must be tuned to match. It loses how much better one result was.
3. **How do you handle an LLM timeout when the request may have billed tokens or triggered a downstream side effect?**
   The result is unknown, so record it and check by request ID before trying again with the same key. If generating text has no side effect, a retry risks only extra cost.
4. **What changes when moving from an in-memory index to 500M chunks across shards?**
   Replace the full scan with an ANN index and an inverted index, split over shards, and merge each shard's best results. Ingest through a queue, add replicas, and rerank only the top results. BM25 statistics per shard differ slightly.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/09_rag_pipeline/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class RAGPipeline {
        +ingest_document(doc) int
        +delete_document(tenant_id, doc_id) bool
        +retrieve(tenant_id, user_id, query, top_k) tuple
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
        +dim() int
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
    Note over P: Reserve idempotency slot under lock; release lock before external calls
    P->>A: allowed_docs(tenant_id, user_id, doc_ids)
    alt Authorizer fails or returns no docs
        A--xP: Fail closed, never leak unauthorized chunks
    else Authorized docs returned
        Note over P: Run BM25 and cosine retrieval over authorized chunks; fuse via RRF
        P->>G: generate(request_id, query, context)
        alt Valid response
            G-->>P: GenerationResponse ok
            Note over P: Verify every cited chunk belongs to retrieved set
            P-->>C: RAGAnswer
        else Declined
            G-->>P: ok false
            P--xC: GenerationDeclinedError; clear idempotency slot
        else Timeout or unknown outcome
            G--xP: Timeout
            Note over P: Record _UnknownGeneration; keep key in UNKNOWN state
            P--xC: GenerationOutcomeUnknownError
            C->>P: reconcile_generation(request_id, completed_response)
            Note over P: Finalize RAGAnswer or clear failed slot
        end
    end
```

**Say while drawing:** Tenant isolation and `ACLAuthorizer.allowed_docs()` run before scoring and context assembly so restricted documents never reach `LLMGenerator`, failing closed on authorizer errors. External embedding and generation calls happen outside locks, and a generator timeout moves the idempotency slot to `UNKNOWN` until `reconcile_generation()` resolves it.

