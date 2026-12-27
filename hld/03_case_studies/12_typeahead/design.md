# System Design: Search Autocomplete (Typeahead)

## The idea
- **Hard part**: giving the best five answers after every key press, with less than 20 ms on the server.
- **Picture it**: signposts in a big park. At every crossing a sign lists the most visited places in that direction, so you never walk every path to find out. Signs are printed again at night, and a small note is added when something special happens today.
- **Key idea**: a *trie* in which every node already stores its *top 10*. It is built offline and swapped in as a whole, and a small *trending overlay* adds what is new.
- **Why the simple way fails**: searching when the user types. If *5 million* queries start with `a` and a server checks *10 million per second*, one key press takes 500 ms, 25 times the budget. Changing the live trie on every search makes 70,000 reads per second wait for locks.
- **Remember**: "Do the work before the key press: store the top results on every prefix, and replace the whole index at once."

---

## 1. Requirements & Scope
- **Functional**: return top *5* matching query completions for any lowercase prefix (up to *50* characters), ranked by recent popularity; support safe-search/blocklist filtering; adapt to trending queries within *minutes*.
- **Non-functional**: end-to-end P99 < 100 ms (server latency < 20 ms); 99.99% availability; graceful empty response if backend degrades (never block typing).
- **Out of scope**: full web search ranking, spell-correction beyond prefix normalization, personalized private history mixing.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Typeahead QPS | *50M DAU × 10 searches/day × 4 debounced requests* = 2B/day ÷ 86,400 | ~23,100/s avg, ~70,000/s peak (*3×*) |
| Completed search logs | *500M searches/day × 80 B* (query + metadata) | 40 GB/day |
| Prefix index size | *100M active prefixes × 300 B* (top 10 suggestions + scores) | 30 GB raw (~60 GB in RAM with overhead) |
| CDN / edge cache hit rate | Short prefixes (1–3 chars) are heavily repeated (*~40%–60%*) | Cuts origin peak QPS to ~30,000–42,000/s |

**Reading the numbers**: the entire hot prefix index (~60 GB) fits in RAM on a single large node, or comfortably across a few shards with heavy read replication to serve 70,000 QPS at single-digit millisecond latency.

---

## 3. API Contracts & Data Schema
- `GET /v1/suggest?q=<prefix>&locale=en-US&limit=5` → `200 {prefix, suggestions: [{text, score}]}` (with `Cache-Control: public, max-age=300` for short prefixes)
- Event stream (async): `search.executed {query, locale, timestamp}`

```text
-- Immutable Trie snapshot (loaded into memory / mmap by Trie Servers)
Node:
  prefix_segment: bytes          -- compressed radix edge
  children: map[char -> Node]
  top_k: list[(query_text, decayed_score)]  -- precomputed top 10 (5 shown, 5 spare for filtering), capped at prefix len <= 50

-- Blocklist / editorial overrides (pushed live via config store)
blocklist(pattern_hash PK, normalized_term, locale, updated_at)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Client[Browser / App: debounce 100ms + local cache] --> CDN[CDN Edge Cache]
    CDN --> LB[Load Balancer]
    LB --> API[Suggest API]
    API --> Trie1[Trie Shard Pool A-M]
    API --> Trie2[Trie Shard Pool N-Z]
    API --> Block[(Live Blocklist Cache)]
    Search[Search Service] --> Kafka[Kafka: search.executed]
    Kafka --> Batch[Batch Aggregator: EWMA decay]
    Kafka --> Trend[Stream Trending Job: 5-min window]
    Batch --> Builder[Trie Snapshot Builder]
    Trend --> Builder
    Builder --> Obj[(Object Storage: versioned snapshots)]
    Obj --> Trie1
    Obj --> Trie2
```

### Key flow
```mermaid
sequenceDiagram
    actor C as Client (debounce)
    participant CDN as CDN edge cache
    participant API as Suggest API
    participant Trie as Trie shard (read-only snapshot)
    participant Blk as Live blocklist cache
    C->>CDN: GET /v1/suggest?q=sys
    alt edge hit (short popular prefix)
        CDN-->>C: cached suggestions
    else edge miss
        CDN->>API: forward the request
        API->>Trie: walk to node "sys"
        alt shard too slow
            Trie--xAPI: timeout
            API-->>C: empty list, never cached
        else found
            Trie-->>API: precomputed top 10
            API->>Blk: filter blocked terms
            Blk-->>API: allowed terms
            API-->>CDN: best 5 (max-age=300)
            CDN-->>C: best 5
        end
    end
    Note over CDN,Blk: a takedown updates the blocklist and purges the cached entries
```

**Say while drawing:** Trie shards serve precomputed answers from memory, so lookups never wait for writes. I read 10 and show 5, so filtering blocked terms after the lookup still leaves enough, and a timeout returns an empty list.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Precomputed top-K Trie (`O(p)` lookup)
Walking every descendant below `'a'` to sort millions of leaves would blow the 20 ms budget. Instead, each Trie node stores its precomputed **top 10** completions (5 are shown; the rest cover filtered terms) (plus scores), and maximum indexed prefix length is capped at *50 characters*. Lookup walks at most `min(len(q), 50)` edges and returns `node.top_k` in `O(p)` time (~1 ms). Using a **compressed radix tree** collapses single-child chains and cuts pointer overhead sharply.

### Offline rebuild + streaming trending overlay (no write locks on serving path)
Mutating a live Trie in place under 70,000 QPS causes lock contention and reader stalls. Separate writes from reads completely:
- **Periodic snapshot rebuild** (e.g., hourly/daily): aggregate search logs with exponential time decay (`score_new = score_old × γ + count_recent`, e.g., *half-life 7 days*), filter rare/noisy queries below a minimum count, remove blocklisted terms, build an immutable serialized Trie snapshot, store it in object storage, and swap it atomically via double-buffering (load into RAM, then flip an atomic pointer).
- **Trending overlay**: a streaming job (e.g., Flink with 5-minute tumbling windows and Heavy-Hitter / Count-Min Sketch filtering) publishes hot new prefixes to a small in-memory overlay merged at read time before the next full snapshot ships.

### Sharding without skew
Sharding naively by the first letter (`a`–`z` = 26 shards) creates severe skew (`'s'` and `'c'` receive far more queries than `'x'` or `'q'`). Instead, use a **prefix-range shard map** computed from historical query volume (e.g., `aa`–`am` on shard 1, `an`–`az` on shard 2, `u`–`z` combined on one shard) stored in a small routing table cached in `Suggest API` — or, when the entire locale index is only ~60 GB, **replicate the full Trie** on every serving node per locale and scale purely horizontally with zero cross-shard routing!

### Client-side optimizations and safety filtering
- **Debounce & cancel**: clients wait *50–100 ms* after a keystroke before querying, cancel in-flight requests when a newer keystroke arrives, and cache responses locally for the current session.
- **Instant takedown**: legal or safety takedowns cannot wait for the next hourly Trie build. Apply a live `Blocklist` filter (exact + normalized substring) at `Suggest API` (post-lookup, pulling top 10 from the Trie internally so filtering still leaves 5 results) while also excluding blocked terms from the next snapshot build. Responses cached at the CDN would still show the term until `max-age` expires, so a takedown also purges those cache entries.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Trie snapshot build corrupted or missing terms | Validate snapshot size, checksum, and golden-prefix regression tests before publishing; keep previous snapshot loaded for instant pointer rollback |
| Trie shard node crashes | Load balancer routes to healthy replicas in the same shard pool; auto-scaler boots replacement loading the latest immutable snapshot from object storage |
| Trending stream lags or dies | Serving path continues seamlessly from the last immutable Trie snapshot (slightly stale on breaking news, zero errors) |
| Traffic spike on viral event | CDN edge absorbs repeated short prefixes; rate-limit abusive clients; return empty list on timeout rather than blocking the search box |
| Blocklist update fails to reach a node | Push via versioned config with short heartbeat; alert on stale version and block affected prefix at edge/API gateway |

---

## 6. Interview Checklist
- [ ] Debounced QPS and in-memory Trie footprint calculated with arithmetic
- [ ] Precomputed top-K per node gives `O(p)` lookup without subtree traversal
- [ ] Immutable versioned snapshots + atomic pointer swap eliminate read/write lock contention
- [ ] Exponential decay + streaming trending overlay balance freshness and noise
- [ ] Balanced prefix-range sharding (or full replication when index fits in RAM)
- [ ] Instant blocklist filtering with extra internal candidates (fetch 10, return 5)
