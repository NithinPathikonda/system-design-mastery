# System Design: Semantic Product Search

## The idea
- **Hard part**: answering 10,000 product searches/s across 500M items in under 200 ms so both exact model codes and plain-English descriptions return in-stock results.
- **Picture it**: two assistants in a hardware store. One knows every exact part code on the box, and the other knows which tool fixes a rattling door. Both bring back items already filtered for your budget, and a senior clerk orders the final shelf.
- **Key idea**: *hybrid two-tower retrieval plus reranking*. Compress 500M item vectors to `int8` (~384 GB), run keyword search and in-index filtered vector search in parallel, keep fast-changing price and stock as attributes, and rank a few hundred candidates.
- **Why the simple way fails**: storing 500M `float32` vectors needs ~1.5 TB of RAM—4× the ~384 GB for `int8`. Vectors alone miss exact codes like `WH-1000XM5`, and filtering stock *after* fetching 100 hits can leave zero results.
- **Remember**: "Combine keyword and in-index filtered vector search, quantize to `int8`, version encoders together, and fall back to keywords."

---

## 1. Requirements & Scope
- **Functional**: free-text search with filters and sorting; understand synonyms; handle exact model numbers.
- **Non-functional**: P99 < 200 ms; new items searchable within *5 minutes*; price and stock correct at checkout; 99.95% availability.
- **Out of scope**: personalised home feed ([recommendations](../03_recommendation_system/design.md)).

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Vectors, float32 | *500M items* × 768 × 4 B | ~1.5 TB |
| Vectors, int8 | 500M × 768 × 1 B | ~384 GB |
| Query rate | *given* | *10,000/s peak* |
| Updates | *5% of items per day* = 25M ÷ 86,400 | ~290/s |

**Reading the numbers**: compression lets the index fit on a set of memory-heavy machines. It must be sharded and replicated for both size and query rate.

---

## 3. API Contracts & Data Schema
- `GET /v1/search?q=...&filters=...&cursor=...`
- Events: `item.changed`, `search.impression`, `search.click`, `order.placed`

```text
item: id, title, description, category, price, stock, updated_at, embedding_version
impression: query_id, item_id, position, clicked, purchased
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Cat[(Catalogue)] --> Ev[Change events] --> Emb[Item encoder]
    Emb --> V[(Vector index)]
    Ev --> K[(Keyword index)]
    U[Shopper] --> Q[Query understanding]
    Q --> QE[Query encoder] --> V
    Q --> K
    V --> M[Merge]
    K --> M
    M --> Rank[Ranking model] --> Rules[Stock and business rules] --> U
    U -.-> Log[(Interaction log)] --> Train[Training]
```

### Key flow
```mermaid
sequenceDiagram
    actor U as Shopper
    participant Q as Query understanding
    participant K as Keyword index
    participant V as Query encoder + vector index
    participant R as Ranking + business rules
    U->>Q: GET /v1/search (q, filters)
    par keyword search
        Q->>K: search with filters
        K-->>Q: exact matches such as WH-1000XM5
    and vector search
        Q->>V: encode the query, search with filters inside the index
        V-->>Q: matches by meaning
    end
    opt encoder or vector shard is slow
        V--xQ: timeout, continue with keyword results
    end
    Q->>R: merged few hundred candidates
    Note over R: score by price, popularity, quality and user context, then apply stock rules
    R-->>U: ranked results
    R--)R: log impressions with their positions
```

**Say while drawing:** Hybrid retrieval runs lexical and filtered vector search in parallel so exact SKUs and conceptual queries both succeed without filters wiping out the page. If the query encoder slows down we degrade cleanly to keyword search, and price/stock stay as index attributes rather than triggering expensive re-embeddings.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Two-tower retrieval
One network encodes the query, another the item, trained so that clicked or bought pairs are close. Item vectors are computed in advance; only the query is encoded live. Add **hard negatives** (similar but wrong items), or the model learns only easy differences.

### Hybrid retrieval, then ranking
Keywords catch `WH-1000XM5`; vectors catch "headphones for noisy flights". Merge a few hundred candidates, then a richer ranking model uses price, popularity, quality and user context.

### Filters
Filtering after retrieving 100 may leave none. Filter inside the index, partition by large categories, and fall back to exact search when very few items match.

### Freshness
Price and stock change too often to re-embed: keep them as index attributes and re-encode only when text changes. Use versions so an old event cannot overwrite a new one.

### Bias in training data
Items shown higher get more clicks. Record position, correct for it in training, and show a small share of random results to learn about new items.

### Measuring
Offline: recall@k and NDCG on judged and logged queries. Online: purchase rate, share of searches with no result, returns as a guardrail.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Query encoder slow | Keyword results only |
| Vector shard down | Replica, or return partial results |
| Bad embedding release | Switch back to the previous index and encoder together |
| Indexing lag | Alert; check stock again at display and checkout |

---

## 6. Interview Checklist
- [ ] Retrieval and ranking separated
- [ ] Query and item encoders versioned together
- [ ] Filtering handled without empty pages
- [ ] Position bias mentioned
- [ ] Offline and online metrics
