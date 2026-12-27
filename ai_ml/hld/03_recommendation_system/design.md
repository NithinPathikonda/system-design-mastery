# System Design Architecture: Personalized Feed Recommendations

## The idea
- **Hard part**: choosing 20 good videos out of 100 million in under 300 ms.
- **Picture it**: hiring for one job with thousands of applications. You read every letter for a few seconds, look at some more closely, and invite only a handful to a long interview. Nobody interviews everybody.
- **Key idea**: a *funnel*. Fast retrieval finds about 2,000 candidates, a light ranker keeps 500, a heavy model scores those, and a last step adds variety. Every stage has a simpler fallback, so the feed is never empty.
- **Why the simple way fails**: running the heavy model on everything. At *500,000 scores per second* on one GPU, 100 million videos take 200 seconds of GPU time for a single page. Scoring 500 takes 1 millisecond.
- **Remember**: "Cheap and wide first, expensive and narrow last, and log the exact features you used, so training sees the same as serving."

---

## 1. Requirements & Scope
- **Functional**: personalized pages of 20 videos; no repeats; react to actions within the session; support new users and new videos.
- **Non-functional**: P99 < 300 ms; 99.95% availability; always return *something*.
- **ML objective**: predict several outcomes (long watch, like, share, "not interested") and combine them. Clicks alone reward clickbait.
- **Online metric**: retention and long watches. **Guardrails**: reports, hides, latency, creator diversity.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Feed requests | 100M users × *10/day* = 1B/day | ~11.6k avg, ~35k peak QPS |
| Ranking load | 35k × *500 candidates* | 17.5M scores/s |
| Ranking GPUs | 17.5M ÷ *500k per GPU* ÷ 0.6 utilization | ~58 GPUs |
| Item features | 100M × *500 B* | ~50 GB |
| Impressions | 1B × 20 | 20B rows/day |
| Raw log | 20B × *200 B* | ~4 TB/day |

**Reading the numbers**: item features fit in one machine's RAM, so keep a copy inside each ranking server. That replaces 17.5M remote lookups per second with ~35k user-feature lookups.

---

## 3. API Contracts & Data Schema
- `GET /v1/feed?cursor=...` → `{items: [{video_id, tracking_token}], next_cursor}`
- `POST /v1/events` batch of `{tracking_token, action, watch_ms}`

```text
Online store:  user:{id}  -> profile features + last 100 actions   (key-value store)
Vector index:  video_id   -> item embedding                         (HNSW, sharded)
Seen filter:   user:{id}  -> Bloom filter of recent impressions     (key-value store, TTL)
Training log:  request_id, user_id, video_id, position, features_at_serving, model_version, outcomes
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[App] --> API[Feed API]
    API --> CG[Candidate generation: 100M to ~2,000]
    CG --> V[Two-tower vector search]
    CG --> F[Followed creators]
    CG --> T[Trending and fresh]
    V --> Fl[Filter: seen, blocked, unsafe]
    F --> Fl
    T --> Fl
    Fl --> L1[Light ranker: ~2,000 to 500]
    L1 --> L2[Heavy multi-task ranker: score 500]
    L2 --> RR[Re-rank: diversity, exploration, pick 20]
    RR --> U
    FS[(Online feature store)] --> L1
    FS --> L2
    U -->|events| K[Event stream]
    K --> SP[Stream processing] --> FS
    K --> Lake[(Training log)] --> Train[Training] --> Reg[(Model registry)]
    Reg --> L2
    Reg --> V
```

**Latency budget (P99)**: candidates 60 ms, filter 10 ms, features 20 ms, light ranker 20 ms, heavy ranker 80 ms, re-rank 10 ms = 200 ms, leaving 100 ms for network and slack.

### Key flow
```mermaid
sequenceDiagram
    participant U as App
    participant API as Feed API
    participant CG as Candidate Generators
    participant FS as Online Feature Store
    participant Rank as L1/L2 Rankers & Re-ranker

    U->>API: GET /v1/feed?cursor=...
    API->>CG: Fan out (two-tower vector, followed creators, trending/fresh)
    CG-->>API: ~2,000 candidates (fallback to followed+trending if vector search down)
    Note over API: Filter seen Bloom filter, blocked, and unsafe items
    API->>FS: Fetch user profile + last 100 session actions (20 ms timeout)
    alt Feature store responds
        FS-->>API: User & session features (item features live in local RAM)
    else Feature store slow (> 20 ms)
        FS--xAPI: Timeout -> use default feature values
    end
    API->>Rank: Score ~2,000 in L1 light ranker -> top 500 to L2 heavy multi-task ranker
    alt Heavy ranker healthy
        Rank-->>API: Calibrated multi-objective scores -> diversity/exploration re-rank (top 20)
    else Heavy ranker down
        Rank-->>API: Degrade to L1 light ranker order (or cached popular feed if all fail)
    end
    API-->>U: 20 videos + tracking_token (async log serving-time features)
```

**Say while drawing:** A feed can never come back empty, so every stage has a clean fallback—vector search degrades to followed plus trending, a slow feature store times out at 20 ms to defaults, and a failed heavy ranker falls back to L1 order. Logging the exact feature snapshot used at serving time prevents training-serving skew.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Two-tower retrieval
One network embeds the user, another the video, and the score is their dot product. Video vectors are precomputed and indexed; only the user vector is computed per request. The limit: user and video features never interact before the dot product, so it recalls well but ranks coarsely. That is the ranker's job.

If negatives are sampled from the batch, popular videos appear as negatives too often. Correct with **logQ**: subtract `log(sampling probability)` from each score during training.

### Multi-objective score
`score = Σ wᵢ × P(actionᵢ)`, with a negative weight for "not interested". Weights encode product policy and are tuned by A/B test. This needs **calibrated** probabilities.

If negatives are downsampled at rate `r`, predictions `p` come out too high. Correct with `q = p / (p + (1 − p) / r)`.

### Biases
| Bias | Cause | Fix |
| :--- | :--- | :--- |
| Position | Top slots get watched because they are on top | Train with position as an input, fix it to one value when serving |
| Selection | You only have labels for what you showed | Random exploration on a small traffic slice |
| Feedback loop | The model trains on its own choices | Exploration, plus candidate sources that do not depend on the model |

### Cold start
- **New video**: use content embeddings (frames, audio, text) and guarantee a small number of test impressions, then expand or stop based on response.
- **New user**: popular by region and language, then lean on session signals after a few swipes.

### Freshness
Session actions reach the feature store by stream within seconds. This often helps more than retraining often. New videos go to a small fresh index that is merged into the main one periodically.

### Preventing skew
Log the feature values **used at serving time** and train on them. Recomputing later risks both skew and leakage.

### Failure modes (degrade in steps)
| Failure | Response |
| :--- | :--- |
| Heavy ranker down | Use the light ranker's order |
| Feature store slow | Default values after a 20 ms timeout |
| Vector search down | Followed + trending sources |
| Everything down | Precomputed popular feed from cache |

---

## 6. Interview Checklist
- [ ] Funnel justified with numbers
- [ ] More than one objective, plus guardrails
- [ ] Position bias and feedback loops addressed
- [ ] Cold start for both users and videos
- [ ] Degradation steps, since a feed must never be empty
