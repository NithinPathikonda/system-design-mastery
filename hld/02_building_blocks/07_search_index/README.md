# Search Index

## In one minute
A search engine uses an **inverted index**: for each word, a list of the documents that contain it. That makes text search fast, where `LIKE '%shoe%'` would read every row. The engine is a **copy**; the database stays the source of truth.

**Picture it**: the index at the back of a book: next to each word are the pages where it appears. For two words, take both page lists and keep the pages that are in both. Without it you would read the whole book for every question.

**Where the picture stops**: A printed index lists pages in order and never changes. A search engine also puts the best matches first, and new documents appear only after a short delay.

## How it works
**Building**: text → split into words → lower case → reduce to a stem ("running" → "run") → add to each word's list. Queries go through the same steps.

```text
red   → [1, 4, 9]
shoe  → [1, 2, 9]
"red shoe" (both words) → [1, 9]
```

**Ranking with BM25**: a document scores higher when a word appears more often in it (with less effect each time), when the word is rare overall, and when the document is short. Business signals such as stock and popularity are then mixed in.

**Spreading**: documents are split into shards. A query goes to every shard, each returns its best 10, and one node merges them. Copies of shards add read capacity and safety.

**Near real time**: new documents become visible when a small new segment is opened. In Elasticsearch the default is about once per second for indexes being searched. Segments never change; deletes are only marked, then removed in a merge.

```mermaid
graph LR
    DB[(Product database)] --> CDC[Outbox / change stream] --> I[Indexer] --> ES[(Search index)]
    U[User] --> API[Search API] --> ES
    API --> DB
```

## Use cases
| Case | Why it fits |
|---|---|
| Product search with filters and counts | Text, filters and ranking in one query |
| Log search | Find any word in huge text |
| Address or name search with typing errors | Fuzzy matching by edit distance |
| Suggestions while typing | Prefix structures |

For search by *meaning* ("something warm for winter"), combine it with vectors: see [RAG platform](../../../ai_ml/hld/01_rag_platform/design.md).

## When not to use it
- **Exact lookup by id or email**: a database index does it.
- **Small text needs**: PostgreSQL full-text search may be enough.
- **As the only copy of data**, or where a result must be exact this second.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Refresh less often | Faster indexing | New items appear later |
| More shards | More data and parallel work | Each query waits for the slowest one |
| Shard by customer | A query touches one shard | Large customers make uneven shards |

## What goes wrong
- **Index and database disagree**. Fix: update through a change stream, with a version so an old update cannot overwrite a newer one, and compare regularly.
- **Need to change how text is processed**: old documents need reindexing. Fix: build a new index beside the old one, then switch an alias.
- **Deep pages** such as page 10,000 make every shard return a huge list. Fix: continue after the last result, and limit depth.
- **Too many different fields** from free-form data. Fix: a fixed field list.

## Interview questions
1. **Why not `LIKE '%word%'`?** The leading wildcard stops a normal index from helping, so every row is read, and there is no ranking.
2. **How do price changes reach search?** Change event → indexer → index, usually within seconds. Read the final price from the database at checkout.
3. **How do you rebuild the index without downtime?** Create a new index, fill it from the database, apply new changes to both, compare, then move the alias.
4. **How do you handle spelling mistakes?** Fuzzy matching within one or two edits, or suggestions from popular searches.
5. **How do you know search is good?** Collect judged queries and measure precision or NDCG, then run an A/B test on clicks and purchases.
6. **A customer must only see their own documents. How?** Filter by tenant and group inside the query, so pages and counts are mostly right. The index lags behind permission changes, so also check the returned ids against the permission service before showing them, and refuse if that check fails. Do not rely on the late check alone: it can leave a page almost empty.
