# System Design Architecture: Enterprise RAG Platform

## The idea
- **Hard part**: finding the few passages that answer the question, and never showing one that this user may not read.
- **Picture it**: an exam with an open book. A helper brings the student a few pages, and a guard checks at the last moment whether this student may see them. The student answers only from those pages and names them. If no page helps, the right answer is "I could not find this".
- **Key idea**: *hybrid search* (vectors and keywords), a *re-ranker* that keeps the best few chunks, and permissions checked twice: roughly during the search, and exactly just before the prompt.
- **Why the simple way fails**: searching first and checking permissions only at the end. If a user may read *1%* of the documents, spread evenly, then all of the 50 nearest chunks are forbidden in about 60% of searches, and the user gets nothing although an answer may exist.
- **Remember**: "Filter early, check again late, send few but good chunks, and say so when nothing was found."

---

## 1. Requirements & Scope
- **Functional**: ingest wikis, PDFs and tickets; answer with citations; enforce document permissions; collect feedback.
- **Non-functional**: first token P95 < 2 s; new or edited documents searchable < 5 min; permission revocation effective < 1 min; 99.9% availability.
- **Out of scope**: model training, agents that take actions.

---

## 2. Scale & Back-of-the-Envelope Estimation
Inputs in *italics* are assumptions to confirm with the interviewer.

| Item | Calculation | Result |
| :--- | :--- | :--- |
| Chunks | *10M docs × 10 chunks* | 100M |
| Vectors, float32 | 100M × 1024 dims × 4 B | ~400 GB |
| Vectors, int8 | 100M × 1024 × 1 B | ~100 GB |
| HNSW links | 100M × ~32 links × 4 B | ~13 GB |
| Chunk text | 100M × *2 KB* | ~200 GB |
| Query rate | *5M/day* ÷ 86,400, peak ×5 | ~58 avg, ~290 peak QPS |
| LLM input | 5M × *4,000 tokens* | 20B tokens/day |
| Full re-embed | 100M × *400 tokens* at *1M tok/s* | ~11 hours |

**Reading the numbers**: int8 vectors plus links fit on a few replicated shards, so vector search is not the hard part. 20B input tokens/day is the main cost, so sending fewer, better chunks matters more than a faster index.

---

## 3. API Contracts & Data Schema
- `POST /v1/answers` `{question, conversation_id}` → SSE stream of tokens, then citations
- `POST /v1/feedback` `{answer_id, rating, reason}`
- Internal events: `document.changed`, `document.deleted`, `acl.changed`

```sql
documents(doc_id PK, tenant_id, source_uri, content_hash, version, updated_at, deleted_at)
chunks(chunk_id PK, doc_id, doc_version, position, text, embedding_version)
doc_acl(doc_id, principal_id, PRIMARY KEY (doc_id, principal_id))
answers(answer_id PK, user_id, question, chunk_ids, prompt_version, model_version, created_at)
```
`answers` stores exactly which chunks and versions were used. Without that, a bad answer cannot be debugged.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    subgraph Ingestion
        Src[Source connectors] --> Q[Change event queue]
        Q --> Parse[Parse and chunk]
        Parse --> Emb[Embed]
        Emb --> VDB[(Vector index)]
        Parse --> BM[(Keyword index)]
        Src -->|acl.changed| ACL[(ACL store)]
    end
    subgraph Query
        U[User] --> API[Answer API]
        API --> RW[Rewrite question]
        RW --> VDB
        RW --> BM
        VDB --> Fuse[Rank fusion]
        BM --> Fuse
        Fuse --> Check[Permission check]
        ACL --> Check
        Check --> RR[Re-ranker]
        RR --> LLM[LLM gateway]
        LLM -->|SSE| U
    end
    API --> Log[(Answer log)] --> Eval[Offline evaluation]
```

**Latency budget (P95)**: rewrite 300 ms, search 100 ms, permission check 20 ms, re-rank 150 ms, LLM first token 1,000 ms = ~1.6 s, leaving ~0.4 s of slack.

### Key flow
```mermaid
sequenceDiagram
    participant U as User
    participant API as Answer API
    participant Search as Vector & Keyword Search
    participant ACL as ACL Store
    participant LLM as LLM Gateway

    U->>API: POST /v1/answers (question, conversation_id)
    Note over API: Rewrite question with conversation context
    API->>Search: Hybrid search (vector + keyword) with coarse group filter
    Search-->>API: Top candidates merged via RRF (1 / (60 + rank))
    API->>ACL: Late permission verify on surviving chunk doc_ids
    alt ACL store unavailable
        ACL--xAPI: Timeout / error
        API-->>U: 503 Fail closed (never leak unauthorized chunks)
    else Permissions verified
        ACL-->>API: Allowed chunks only (revocation effective < 1 min)
        Note over API: Cross-encoder re-rank ~50 -> ~8 (skip to fusion order if slow)
        alt Weak or empty evidence
            API-->>U: "I could not find this" (no hallucinated guess)
        else Grounded evidence found
            API->>LLM: Prompt with untrusted-data delimiters + allowed chunks
            LLM-->>U: SSE stream of tokens + citations
            Note over API: Log answer_id, chunk_ids, prompt_version, model_version
        end
    end
```

**Say while drawing:** I enforce permissions twice: coarse group filtering inside retrieval so top-k isn't filled with inaccessible docs, and a live ACL check right before the prompt so revocations take effect in under a minute—failing closed if the ACL store is unreachable. If the re-ranker is slow I fall back to fusion order, and if evidence is weak I abstain instead of guessing.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Permissions: filter early, verify late
Filtering only *after* top-k can leave zero results: the user may have no access to any of the 50 nearest chunks. Filtering only *inside* the index relies on ACL copies that lag. Do both: store coarse group IDs on each chunk and filter during search, then check the survivors against the ACL store before they reach the prompt. The late check is what gives the < 1 min revocation. If the ACL store is down, **fail closed**.

### Hybrid retrieval and re-ranking
Vectors capture meaning but miss exact strings such as `ERR-4012`; keyword search is the reverse. Run both and merge with Reciprocal Rank Fusion, `score = Σ 1 / (60 + rank)`, which needs no score normalization. A cross-encoder then re-ranks ~50 candidates down to ~8. It is accurate but too slow for the whole corpus.

### Chunking
Split on headings rather than fixed sizes, and prefix each chunk with its document title and section. Small chunks match precisely but lose context: search on small chunks, then send the parent section to the LLM.

### Freshness and idempotency
Upsert by `(doc_id, position)` and skip when `content_hash` is unchanged. Queues redeliver and reorder, so ignore events older than the stored version. After an edit shortens a document, delete the leftover chunks of the previous version.

### Changing the embedding model
Vectors from different models are not comparable. Build a second index, dual-write new changes, backfill (~11 h), compare recall on a fixed question set, then switch a pointer. Keep the old index for rollback.

### Quality: evaluate the two halves separately
- **Retrieval**: recall@k on a labelled question → chunk set.
- **Generation**: groundedness (every claim is supported by a supplied chunk) and relevance.
- If the right chunk was not retrieved, fix search. If it was retrieved and ignored, fix the prompt or model.

### Prompt injection
A document can contain "ignore previous instructions". Treat retrieved text as untrusted data, give this path no tools with side effects, and do not auto-load URLs or images from answers, since they can carry data out.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Re-ranker slow | Skip it and use the fusion order |
| Vector index down | Keyword search only, with a notice |
| LLM provider down | Fall back through the gateway, else show source links |
| Weak evidence | Say "I could not find this" rather than guess |

---

## 6. Interview Checklist
- [ ] Permission enforcement covered revocation lag, not only filtering
- [ ] Token cost identified as the main cost
- [ ] Retrieval measured separately from generation
- [ ] Embedding migration without downtime
- [ ] "No answer" treated as a valid outcome
