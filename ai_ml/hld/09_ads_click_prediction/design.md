# System Design: Ad Click Prediction and Ranking

## 1. Requirements & Scope
- **Functional**: for each ad slot, pick ads by predicted click probability and bid; respect budgets and targeting; learn from results.
- **Non-functional**: decision in < 100 ms; predictions well **calibrated**; degrade instead of showing an error.
- **Out of scope**: advertiser dashboards, billing.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Ad requests | *10B/day* ÷ 86,400 | ~115,000/s average |
| Predictions | 115,000 × *100 candidates ranked* | ~11.5M/s |
| Training log | 10B × *1 KB* | ~10 TB/day |
| Clicks | 10B × *1%* | 100M/day |

**Reading the numbers**: score candidates in batches on each request, and filter cheaply first. Clicks are rare, so training data is very unbalanced.

---

## 3. API Contracts & Data Schema
- `POST /v1/ads:select` `{user_context, slot}` → `{ad_id, prediction_id}`
- `POST /v1/events` `{prediction_id, type: impression|click|conversion}`

```text
impression log: prediction_id, ad_id, position, features_used, model_version, p_click, time
label: prediction_id, clicked, click_time
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Req[Ad request] --> T[Targeting and budget filter]
    T --> L[Light ranker]
    L --> H[Heavy click model]
    FS[(Online features)] --> H
    H --> A[Auction: bid x p_click] --> Resp[Response]
    Resp --> Log[(Impressions and clicks)]
    Log --> J[Label join with wait window] --> Tr[Training] --> Reg[Model registry] --> H
```

### Key flow
```mermaid
sequenceDiagram
    participant Req as Ad Request
    participant Filter as Targeting & Budget Filter
    participant FS as Online Features
    participant Model as Light & Heavy Models
    participant Auc as Auction (bid x p_click)

    Req->>Filter: POST /v1/ads:select (user_context, slot)
    Note over Filter: Filter by targeting & approximate budget pacing -> pass to light ranker
    Filter->>FS: Fetch user/ad features for top ~100 candidates
    alt Feature store responds
        FS-->>Model: Online features
    else Feature store slow
        FS--xModel: Timeout -> use defaults & increment fallback counter
    end
    Model->>Model: Score ~100 ads with heavy click model (fixed serving position)
    alt Heavy model responds within < 100 ms budget
        Note over Model: Apply downsampling correction & calibration -> calibrated p_click
        Model->>Auc: Calibrated p_click per candidate
    else Heavy model times out
        Model->>Auc: Fallback to light model ranking (never show an error)
    end
    Note over Auc: Rank by bid x p_click (+ exploration / Thompson sampling for new ads)
    Auc-->>Req: {ad_id, prediction_id} (async log features_used + p_click for delayed label join)
```

**Say while drawing:** "Because the auction ranks by `bid × p(click)`, miscalibrated probabilities misprice ads, so we apply downsampling correction and per-segment calibration on top of the heavy model. Inside the 100 ms budget, a slow feature store falls back to defaults and a heavy-model timeout falls back to the light ranker."

---

## 5. SDE-III Deep Dives & Bottlenecks
### Why calibration matters
Ads are compared by expected value, `bid × p(click)`. Predicting 2% when the truth is 1% overprices that ad. Check predicted against actual click rate by segment; fit a correction (such as isotonic regression) on recent data.

### Downsampling negatives
To save compute, keep only a share `w` of non-clicks. The model then predicts too high. Correct it: `p = p_s / (p_s + (1 − p_s) / w)`, where `p_s` is the model's output.

### Delayed labels
A click can arrive minutes after the impression. Wait a set window before treating it as "no click", or train on recent data and fix labels later. Conversions can take days and need their own treatment.

### Features
Huge id sets (user, ad) become **embeddings**, often with hashing to bound memory. Log the features used at serving time and train on those, which prevents skew.

### Exploration and position bias
A new ad has no history; if only proven ads are shown it never gets any. Reserve some traffic or use uncertainty (for example Thompson sampling). Include position in training and set it to a fixed value when predicting.

### Budgets
Spread spend over the day (pacing) with approximate counters, and accept and cap small overshoot.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Feature store slow | Use defaults and count how often |
| Heavy model times out | Rank with the light model |
| Bad model | Calibration alarm rolls back |
| Label pipeline stops | Halt training; do not learn "nobody clicks" |

---

## 6. Interview Checklist
- [ ] Funnel: filter, light, heavy
- [ ] Calibration and the downsampling correction
- [ ] Delayed labels
- [ ] Exploration for new ads
- [ ] Safe fallbacks within the latency budget
