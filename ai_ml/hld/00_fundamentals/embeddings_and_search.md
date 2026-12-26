# Embeddings and Vector Search

## In one minute
An **embedding** turns text, an image or an item into a list of numbers, so that similar things are close together. Vector search finds the closest ones. It matches **meaning**, not exact words.

## How it works
- **Similarity**: cosine compares direction; dot product also uses length. If vectors are scaled to length 1, both rank the same. Use the measure the model was trained for.
- **Exact search** compares the query with every vector: perfect but slow at scale.
- **Approximate search (ANN)** trades a little accuracy for large speed. **Recall@k** = share of the true top k that you found.

| Index | Idea | Note |
|---|---|---|
| HNSW | A layered graph; hop towards the query | Fast and accurate, memory hungry |
| IVF | Group vectors into clusters; search a few | `nprobe` sets how many clusters |
| PQ | Store compressed codes | Much smaller, less accurate |

**Size**: 10M vectors × 768 numbers × 4 bytes ≈ 31 GB; as 1-byte integers about 7.7 GB, plus index overhead.

**Hybrid search** runs keyword search (BM25) too and merges by **Reciprocal Rank Fusion**: `score = Σ 1 / (60 + rank)`.

**Re-ranking**: a slower, more accurate model reads the query with each of the top ~50 results.

Code: [Vector Index](../../lld/01_vector_index/README.md).

## Use cases
| Case | Why it fits |
|---|---|
| Search help articles by question | Users use different words from the authors |
| "Similar products" | Closeness is the feature |
| Finding near-duplicate reports | Same meaning, different text |
| Retrieval for RAG | Sends only relevant passages to the model |

## When not to use it
- Exact codes, names and ids: keyword or database lookup.
- A few thousand items: exact search is simple and fast enough.
- Strict filters only ("price under 500"): use a database.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| More dimensions | Can capture more | Memory and time |
| Higher `efSearch` or `nprobe` | Better recall | Slower |
| Small chunks | Precise matches | Lose context |
| Filter before search | Never returns forbidden items | Harder for the index when few items pass |

## What goes wrong
- **Mixing models**: vectors from different models cannot be compared. Fix: re-embed everything into a new index, then switch.
- **Filter after top-k** leaves few or no results. Fix: filter inside the search.
- **Deletes** remain in graph indexes until rebuilt. Fix: mark, filter, compact.
- **Quality unknown**. Fix: a labelled set of queries and recall@k.

## Interview questions
1. **HNSW or IVF-PQ?** HNSW when memory allows and recall matters; IVF-PQ for very large sets on less memory.
2. **How do you measure ANN quality?** Compare with exact search on sample queries (recall@k), alongside latency.
3. **Why hybrid?** Vectors can miss an exact error code; keywords miss synonyms.
4. **How do you shard?** By document, query all shards and merge; or by tenant if every query has one tenant.
5. **How do you update an embedding model?** Dual-write, backfill, compare, switch, keep the old index for rollback.
6. **Why re-rank only 50?** The accurate model is too slow for millions.
