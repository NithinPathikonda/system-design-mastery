# Embeddings and Vector Search

## In one minute
An **embedding** turns text, an image, or an item into a vector of numbers so semantically similar items lie close together. Production retrieval combines **fast approximate nearest-neighbour (ANN) search** with **keyword search (BM25)**, **metadata/permission filtering**, and a slower **cross-encoder reranker** on the top candidates—trading memory, recall, and latency carefully at scale.

**Picture it**: Think of a huge department store that places goods on the floor by meaning—so "winter parka" and "ski jacket" sit side by side—while keeping a separate word index for exact names and product codes. An item's position on the floor is its embedding, following signposted shortcuts to the right neighborhood instead of scanning every aisle is ANN search, the word index is BM25, and pulling a shortlist of twenty items to inspect closely is reranking.

**Where the picture stops**: at geometry and access rules. Real embeddings use hundreds or thousands of dimensions rather than a 2D floor, shortcuts can occasionally miss a true nearest item, and permission checks must filter shelves during the search rather than after the shortlist is already picked.

## How it works
- **Similarity**: cosine similarity compares direction; dot product also includes length. If vectors are L2-normalized to length 1, cosine, dot product, and Euclidean distance produce the exact same ranking. Always use the metric the embedding model was trained with.
- **Bi-encoder vs. Cross-encoder**:
  - **Bi-encoder** embeds query and document *separately*, so all documents are pre-indexed once for fast ANN retrieval—but query and document tokens never attend to each other.
  - **Cross-encoder (reranker)** feeds `[query; candidate]` together through full cross-attention. Much higher relevance accuracy, but $O(N)$ forward passes per query, so it runs *only* on the top *20–100* retrieved candidates.
- **Exact vs. ANN**: exact scan is 100% accurate (`O(N × d)`) but too slow past ~*100k* vectors. ANN indexes trade a small recall drop (**Recall@k** = fraction of true top-k returned) for millisecond queries.

### Vector index families
| Index | Mechanism | Strengths | Weaknesses |
|---|---|---|---|
| **HNSW** (Malkov & Yashunin, 2018) | Multi-layer proximity graph; greedy hops from coarse to fine layer | Fast, high recall, easy incremental inserts | High RAM (vectors + graph links); deletes leave tombstones until compaction |
| **IVF / IVF-PQ** | K-means Voronoi clusters (`nprobe` controls clusters scanned) + Product Quantization | Low memory footprint; good for 100M+ vectors | Needs centroid training; distribution drift degrades clusters until rebuilt |
| **DiskANN / Vamana** (Subramanya et al., 2019) | Single-layer graph on NVMe SSD + PQ compressed vectors in RAM | Serves 100M–1B vectors per node without terabytes of DRAM | Slightly higher P99 latency (SSD I/O) than pure-RAM HNSW |

### Memory & quantization math
*Assume 10M vectors with 768 dimensions:*
- **float32 (4 B/dim)**: `10M × 768 × 4 B = 30.72 GB` raw vectors (plus HNSW links, e.g., *~32 links × 4 B = 128 B/vec* → `+1.28 GB`, plus metadata/allocator overhead).
- **Scalar quantization (`int8`, 1 B/dim)**: `10M × 768 × 1 B = 7.68 GB` (**4× smaller**).
- **Binary quantization (1 bit/dim)**: `10M × (768 ÷ 8) B = 0.96 GB` (**32× smaller**). Pair with **oversampling + rescoring**: fetch top *4×k* by fast Hamming distance in RAM, then rescore those candidates using full float32 vectors on disk.
- **Matryoshka embeddings (MRL, Kusupati et al., 2022)**: trained so leading prefixes (e.g., first *256* of *1,536* dims) retain high quality, cutting RAM `1,536 ÷ 256 = 6×` without retraining.

### Hybrid search, chunking, and filtered retrieval
- **Hybrid search (dense + BM25)**: run vector search and lexical BM25 in parallel, then merge with **Reciprocal Rank Fusion (RRF)** (Cormack et al., 2009): `score(d) = Σ 1 / (60 + rank_i(d))`. Rank-based fusion avoids tuning incompatible cosine vs. BM25 score scales.
- **Small-to-big chunking**: index small chunks (*200–400* tokens) prefixed with document/section headers so embeddings stay focused, then fetch the surrounding parent section when sending context to the LLM.
- **Metadata & ACL filtering**:
  - *Post-filtering* (ANN top-k, then filter) fails when only *1%* of docs match—top-50 can shrink to 0 results.
  - *In-graph / single-stage filtering* evaluates filter/ACL bitsets while traversing the graph (or falls back to exact scan when the filtered subset is tiny). For strict multi-tenant SaaS, partition indexes by `tenant_id` (dedicated shards for large tenants, shared filtered shards for small tenants).

Code: [Vector Index](../../lld/01_vector_index/README.md), [RAG Pipeline](../../lld/09_rag_pipeline/README.md).

## Use cases
| Case | Why it fits |
|---|---|
| Help-center & enterprise RAG search | Users phrase questions differently from internal documentation; hybrid + reranker handles both meaning and exact product codes |
| "Similar products" / content recommendations | Vector proximity captures visual and semantic similarity across millions of items |
| Near-duplicate ticket or bug detection | Catches identical issues written with different wording |
| Semantic caching | Matches paraphrased LLM queries against cached answers at high similarity thresholds |

## When not to use it
- Exact IDs, SKUs, error codes, or strict numeric range queries (`price < 500`): use a relational database or inverted index (BM25).
- Small corpora (*< 50k–100k* vectors): brute-force SIMD exact search is simpler, 100% accurate, and takes milliseconds.
- Frequently changing row-level permissions that cannot be represented in index metadata without a live ACL check after retrieval.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| HNSW vs. IVF-PQ / DiskANN | Lowest latency and highest recall in RAM | High DRAM cost; expensive at 100M+ vectors |
| Quantization (int8 / PQ / binary) | 4×–32× lower memory footprint | Recall drop unless paired with oversampling + full-vector rescoring |
| Higher `efSearch` or `nprobe` | Higher Recall@k | Higher query latency and CPU per request |
| Adding a cross-encoder reranker | Big jump in top-5 precision for RAG | Adds *30–150 ms* latency and GPU/CPU compute on top-50 candidates |
| Small chunks vs. large chunks | Sharp embeddings and less noise in top-k | Fragments context unless paired with parent-document expansion |
| Per-tenant indexes vs. shared filtered index | Strong tenant isolation and fast tenant deletion | Operational overhead when you have 100,000 tiny tenants |

## What goes wrong
- **Mixing embedding models in one index**: vectors from different models live in incompatible spaces. Fix: dual-write to a new index (`v2`), backfill historical documents offline, verify Recall@k, switch read alias, and keep `v1` for rollback.
- **Post-filtering starves results** on restrictive ACL or date filters. Fix: use in-graph filtered search, per-tenant partitioning, or dynamic fallback to exact scan when filtered cardinality is small.
- **Uncompacted deletes bloat HNSW** and degrade traversal speed. Fix: mark deleted IDs in a tombstone bitset, filter them out, and run periodic segment compaction/rebuilds.
- **Lost context in naive fixed-size chunking** (splitting tables or pronouns from their nouns). Fix: structure-aware chunking with overlap, prepended doc/section titles, and parent-document retrieval.
- **Blindly trusting ANN without measuring recall**. Fix: run periodic offline benchmarks comparing ANN results against exact brute-force search on sampled production queries.

## Interview questions
1. **Explain bi-encoder vs. cross-encoder, and why production search uses both.** A bi-encoder embeds queries and documents independently so documents can be pre-indexed for millisecond ANN search over millions of items, but misses fine-grained token interactions. A cross-encoder scores `(query, doc)` jointly for much higher precision but cannot pre-index, so it reranks only the top *20–100* bi-encoder/BM25 candidates.
2. **How would you store and search 100M 768-dim vectors without buying 500 GB of RAM?** Raw float32 takes `100M × 768 × 4 B = 307.2 GB` (plus graph overhead). Options: (1) DiskANN keeping PQ-compressed vectors in RAM (~`100M × 96 B = 9.6 GB`) and the graph + full vectors on NVMe SSD; (2) binary or int8 quantization in RAM with *4×* oversampling + SSD float32 rescoring; or (3) Matryoshka truncation to 256 dims (`102.4 GB` float32, `25.6 GB` int8) sharded across a small cluster.
3. **Why does post-filtering fail for multi-tenant RAG, and how do you fix it?** If a user can access only 1% of documents, pulling top-50 globally before filtering often leaves 0–1 results. Fix with in-graph metadata/ACL filtering, tenant-scoped partitions for large tenants, and a live authorization check before sending chunks to the LLM.
4. **Why combine BM25 and dense embeddings with RRF instead of adding their raw scores?** Dense embeddings capture synonyms and intent while BM25 catches exact part numbers, acronyms, and rare terms. BM25 scores are unbounded while cosine scores lie in `[-1, 1]`; RRF (`Σ 1 / (60 + rank)`) merges rankings cleanly without fragile score normalization.
5. **Walk through a zero-downtime migration to a new embedding model.** Create index `v2` alongside `v1`, turn on dual-writes for all new/updated docs, run a throttled offline backfill of existing docs into `v2`, evaluate Recall@k and shadow live queries comparing `v1` vs. `v2`, flip the read alias to `v2`, and retain `v1` briefly for instant rollback.
6. **How do you shard a vector database?** Either shard by `document_id` (scatter-gather query across all shards and merge top-k—best when every query searches the global corpus) or shard by `tenant_id` (single-shard query—best for multi-tenant SaaS where queries never cross tenants, with sub-sharding for huge tenants).
7. **When is exact brute-force search better than HNSW?** When the active candidate set (either total corpus or post-tenant/metadata filter) is small—typically under *50k–100k* vectors—because vectorized SIMD exact scan gives 100% recall in a few milliseconds with zero index build or tombstone overhead.
