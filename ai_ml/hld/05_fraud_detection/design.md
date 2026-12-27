# System Design Architecture: Real-Time Payment Fraud Detection

## The idea
- **Hard part**: deciding in under 100 ms, when fraud is 1 payment in 1,000 and the truth arrives weeks later.
- **Picture it**: a cashier who checks banknotes. There is a list of known fakes at the till, and experience tells them when a note feels wrong. If the checking lamp breaks, they still accept a 5-dollar note, but not a 500-dollar one.
- **Key idea**: *rules* for what is known, a *model* for what looks unusual, fresh *velocity features*, and a decision that depends on the *amount*. If the model does not answer, small payments pass and large ones do not.
- **Why the simple way fails**: a model that always says "fine" is right 99.9% of the time and misses all 173,000 frauds per day. A fixed limit of 50% fails too. A 5,000-dollar payment with a *10%* fraud risk loses 500 dollars on average, far more than annoying a good customer costs at *150 dollars*.
- **Remember**: "Do not chase accuracy. Compare the cost of the two mistakes, and decide by amount."

---

## 1. Requirements & Scope
- **Functional**: score every card payment and return `APPROVE`, `CHALLENGE` (3DS/step-up), or `DECLINE` with explainable reason codes; support instant rule updates without redeploying models; ingest delayed chargeback and dispute labels for retraining.
- **Non-functional**: P99 decision latency < 100 ms; 10,000 tx/s at peak; 99.99% availability on the payment decision path; zero train-serve feature skew; graceful amount-aware degradation when downstream services fail.
- **Out of scope**: card network settlement, PCI vault tokenization, merchant onboarding KYC.

---

## 2. Scale & Back-of-the-Envelope Estimation
Inputs in *italics* are assumptions to confirm with the interviewer.

| Item | Calculation | Result |
| :--- | :--- | :--- |
| Peak transaction rate | *10,000 tx/s* | 10k QPS |
| Average transaction rate | 10,000 ÷ *5 (peak/avg)* | 2,000 QPS |
| Daily transactions | 2,000 × 86,400 | ~173M tx/day |
| True fraud events/day | 172.8M × *0.1% fraud rate* | ~173k fraud tx/day |
| Peak feature reads | 10,000 tx/s × *4 entities (card, user, device, merchant)* | 40k reads/s |
| Hot online feature store | (*50M cards + 50M devices + 5M merchants*) × *512 B* | ~54 GB RAM |
| Decision + feature log | 172.8M tx/day × *2 KB* | ~346 GB/day (~126 TB/yr) |
| Label maturity lag | *30 to 90 days* for chargebacks | ~5.2B–15.6B tx in flight |

**Reading the numbers**: 54 GB of hot entity features fits comfortably in a small sharded in-memory cluster, and 10k QPS of tabular GBDT inference needs only tens of CPU cores. The hard engineering problems are **tail latency under hot keys**, **responding in hours when labels arrive months later**, and **degrading safely by payment amount**.

---

## 3. API Contracts & Data Schema
- `POST /v1/decisions` `{tx_id, card_token, account_id, merchant_id, device_id, amount_cents, currency, ip, billing_zip, ts}` → `{decision: "APPROVE" | "CHALLENGE" | "DECLINE", risk_score, model_version, rule_ids, reason_codes}`
- `POST /v1/rules` `{rule_id, expression, action, priority, enabled}` → hot-reloaded to decision nodes within seconds
- Internal streams: `payments.authorized`, `payments.challenged`, `labels.chargeback`, `labels.early_alert`

```sql
decision_log(tx_id PK, event_ts, card_token, account_id, merchant_id, device_id,
             amount_cents, feature_snapshot_json, risk_score, decision,
             model_version, rule_ids)
labels(tx_id, label_source, is_fraud, label_ts, received_ts,
       PRIMARY KEY (tx_id, label_source))
online_features(entity_type, entity_id, feature_blob, updated_at,
                PRIMARY KEY (entity_type, entity_id))
```
Logging `feature_snapshot_json` alongside every decision guarantees exact point-in-time training inputs without recomputing historical windows from scratch.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Pay[Payment Gateway] --> API[Decision Service]

    subgraph HotPath["Online Decision Path (< 100 ms P99)"]
        API --> Rules[Fast Rules Engine]
        API --> FS[("Online Feature Store")]
        API --> Model[Model Inference Service]
        Rules --> Policy["Policy & Fallback Combiner"]
        FS --> Model
        Model --> Policy
        Policy --> Pay
    end

    subgraph Streaming["Streaming Features & Graph"]
        API -->|async event| Kafka[Event Bus]
        Kafka --> Flink[Stream Aggregator]
        Flink --> FS
        Kafka --> Graph[Incremental Entity Graph]
        Graph -->|precomputed 1-2 hop stats| FS
    end

    subgraph Offline["Training & Label Loop"]
        Kafka --> Lake[("Decision & Feature Lake")]
        CB["Chargebacks & Early Alerts"] --> Lake
        Lake --> Train["Training & Eval Pipeline"]
        Train --> Reg["Model Registry & Canary"]
        Reg --> Model
    end
```

**Latency budget (P99 < 100 ms)**: gateway + parse *8 ms*, parallel feature + graph-stat lookup *20 ms*, fast rules *5 ms*, GBDT model scoring *25 ms*, policy + reason codes + async Kafka publish *10 ms* = **68 ms**, leaving **~32 ms** of tail headroom.

### Key flow
```mermaid
sequenceDiagram
    participant Pay as Payment Gateway
    participant API as Decision Service
    participant FS as Online Feature Store
    participant Model as GBDT Inference
    participant Policy as Policy & Fallback

    Pay->>API: POST /v1/decisions (tx_id, card_token, amount_cents, device_id)
    par Fast path checks (< 25 ms)
        Note over API: Run in-process hard block/allow rules
    and
        API->>FS: Update the burst counter, read velocity + precomputed graph stats
        FS-->>API: Feature vector
    end
    API->>Model: Score feature vector (40 ms RPC deadline)
    alt Model responds within deadline
        Model-->>Policy: P(fraud) + top SHAP feature contributions
        Note over Policy: Apply amount-aware cost thresholds + soft rules
        Policy-->>Pay: APPROVE / CHALLENGE / DECLINE + reason_codes
    else Model or Feature Store times out (> 40 ms)
        Model--xAPI: Deadline exceeded
        API->>Policy: Use the fallback rules
        Note over Policy: Amount-aware fallback: < $25 fail open (if local rules pass), $25-$500 CHALLENGE, > $500 fail closed
        Policy-->>Pay: Fallback decision + reason_codes
    end
    Note over API: Async publish decision + feature_snapshot_json to Kafka (never blocks auth)
```

**Say while drawing:** To stay under 100 ms P99, multi-hop graph signals are precomputed asynchronously into the online feature store and hard rules run in-process. If inference misses its 40 ms deadline, fallback is strictly amount-aware—fail open on a \$5 coffee, challenge mid-ticket payments, and fail closed on large swipes—while logging the exact serving feature snapshot asynchronously for delayed chargeback joins.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Streaming velocity features and hot keys
Fraudsters often test a stolen card with rapid small swipes before making a large purchase, so freshness within seconds matters.
- **Velocity windows**: a streaming job (e.g., Flink) maintains sliding windows (`1m`, `5m`, `1h`, `24h`) of count, total spend, and distinct merchants per card, device, and IP, writing compact summaries to the online feature store. For sub-second burst protection (cards hit 10 times in 2 seconds before stream lag clears), the decision path also updates a lightweight atomic bucketed counter directly in the online store.
- **Hot keys**: `card_token` and `device_id` have high cardinality, but mega-merchants (like large rideshare or e-commerce platforms) can generate thousands of tx/s on a single `merchant_id` shard. Avoid hot-shard meltdowns by splitting writes across salted buckets (`merchant_id#0..15`) in the stream aggregator and caching slowly-changing merchant aggregates in local decision-service memory with a short TTL (*5 s*).

### Rules plus model, and why both
Neither rules nor ML alone is sufficient:
- **Rules** deploy in seconds with zero training data. They stop known stolen cards/BINs, enforce compliance/sanctions, and block a brand-new attack vector the moment analysts spot it.
- **ML models** (typically gradient-boosted trees over tabular + graph features, optionally paired with a sequence encoder) capture subtle interactions across hundreds of signals and output calibrated fraud probabilities `P(fraud | x)`.
- **Combined flow**: hard block/allow rules run first -> ML scores remaining traffic -> policy layer blends score, amount, and soft rules into `APPROVE`, `CHALLENGE`, or `DECLINE`. Every decline emits human-readable **reason codes** (matched rule IDs plus top positive SHAP/feature contributions) so customer support and regulators can audit decisions.

### Extreme class imbalance: PR-AUC and cost-based thresholds
With *0.1% fraud*, a trivial model predicting "legit" achieves 99.9% accuracy, and even ROC-AUC stays artificially high because 99.9% true negatives dilute the false-positive rate.
- **Offline metric**: optimize **PR-AUC (Precision-Recall AUC)** and **Recall at fixed False Positive Rate** (for example, Recall @ 0.5% FPR or Recall @ fixed challenge budget).
- **Cost-based thresholds**: never default to `0.5`. Each error has asymmetric dollar cost:
  - Missing fraud (`FN`) costs roughly `amount + chargeback_fee`.
  - Falsely declining a legitimate buyer (`FP`) costs the transaction margin plus future customer churn risk.
  - Decline when the expected loss from approving is larger: `P(fraud) × C_FN > (1 − P(fraud)) × C_FP`, i.e., `P(fraud) > C_FP / (C_FN + C_FP)`. `C_FN` grows with the full amount while `C_FP` grows only with the margin plus a roughly fixed churn cost, so a `$5,000` swipe uses a much lower probability threshold than a `$5` swipe. Between approve and decline sits a **CHALLENGE (3DS/OTP)** band where step-up friction costs less than either a hard decline or a chargeback.

### Delayed labels and selection bias
- **Delayed labels (30–90 days)**: waiting 90 days before training makes the model blind to recent attack patterns; labeling yesterday's un-disputed transactions as "non-fraud" contaminates negatives with fraud that has not yet been reported.
  - Train a **mature-horizon model** on fully seasoned windows (e.g., >60 days old) for calibrated long-term risk, alongside a **fast-horizon model** trained on early proxy signals (customer fraud reports, issuer alerts, failed 3DS challenges, confirmed manual reviews) that updates daily.
  - Always join labels back to the logged `feature_snapshot_json` (point-in-time) so future chargebacks never leak into training features.
- **Selection bias (reject inference)**: declined payments never settle and therefore never produce chargebacks, creating a blind spot where the model stops seeing the exact fraud it successfully blocked.
  - Route a small, strictly loss-budgeted **exploration slice** (e.g., *1–2%* of borderline low-value traffic) to `CHALLENGE` or controlled approval to collect ground-truth outcomes, weight those samples using **inverse propensity weighting (IPW)** during training, and feed analyst review labels back into the dataset.

### Graph signals: shared devices and addresses
Organized fraud rings reuse devices, IP subnets, shipping addresses, and phone numbers across dozens of synthetic accounts.
- Running multi-hop graph queries inside the 100 ms payment path risks unbounded latency when a node is a shared Wi-Fi IP or freight forwarder.
- Instead, update an **incremental entity graph** asynchronously from Kafka and push **precomputed 1-hop and 2-hop summary features** (`distinct_cards_on_device_24h`, `prior_chargebacks_at_shipping_address`, `connected_component_fraud_rate`, and degree-capped neighborhood stats) into the online feature store for constant-time lookup. Cap high-degree hubs (public Wi-Fi, university dorms) so innocent shared networks do not link unrelated users.

### Fail open or fail closed, by amount
When the ML inference service or online feature store times out (e.g., exceeds a *40 ms* RPC deadline), the fallback depends on financial exposure:
- **Small payments** (*< $25*): **fail open (`APPROVE`)** as long as fast local hard rules (in-process blocklist and basic velocity) pass. Blocking a $5 coffee damages user trust more than the tiny loss risk.
- **Medium payments** (*$25–$500*): **fail to `CHALLENGE` (3DS)** backed by an embedded lightweight fallback ruleset/model running in-process inside the decision service.
- **Large payments** (*> $500* or high-risk merchant/new device): **fail closed (`DECLINE`)** or require strict step-up verification, because one missed $5,000 fraud swipe erases the margin of thousands of legitimate payments.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Model service times out (>40 ms) | Fall back to in-process rules/backup model; fail open < $25, challenge $25–$500, fail closed > $500 |
| Online feature store partial outage | Score with request-only + local cached features; widen `CHALLENGE` band and tighten amount caps |
| Stream aggregator lags behind | In-path atomic short-window counters still catch rapid card bursts; alert on freshness SLO |
| Hot merchant key saturates a shard | Salted write buckets + 5 s local read-through cache isolate mega-merchants from other shards |
| Bad model rollout spikes false declines | Automated canary guardrail rolls back to prior production version in seconds |
| Decision log Kafka broker down | Buffer briefly in memory/local disk; never block payment authorization on async audit logging |

---

## 6. Interview Checklist
- [ ] Latency budget fits comfortably inside 100 ms P99 with tail headroom
- [ ] Velocity features handle sub-second bursts and hot merchant keys
- [ ] Rules and ML both justified, with explainable reason codes for declines
- [ ] PR-AUC and asymmetric cost-based thresholds explained for 0.1% fraud
- [ ] 30–90 day label delay and declined-payment selection bias addressed
- [ ] Graph features precomputed asynchronously rather than queried live across hops
- [ ] Fail-open vs challenge vs fail-closed policy differentiated by transaction amount
