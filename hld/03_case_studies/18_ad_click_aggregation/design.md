# System Design: Real-Time Ad Click Event Aggregation

## The idea
- **Hard part**: showing clicks within a minute, and still sending an exact bill, although clicks arrive late, arrive twice, or all go to one ad.
- **Picture it**: a stadium with 16 gates. Every gate refuses a ticket it has already seen and reports its count each minute. Somebody adds the 16 numbers for the scoreboard. At night, the office counts all the tickets again for the bill.
- **Key idea**: count by the *time of the click*, not the time it arrives. Remove repeats by `click_id`. Split a very popular ad into parts with `hash(click_id) % K`. Always write the full count of a minute. A daily *batch job* over all raw clicks makes the bill.
- **Why the simple way fails**: send all clicks of one ad to one worker. If one ad gets *20%* of 58,000 clicks per second, that worker must handle 11,600. And if you write `+= delta`, a restart after a crash adds the same clicks again.
- **Remember**: "Write full totals per minute, split hot ads by click id, and make the bill from the raw clicks."

---

## 1. Requirements & Scope
- **Functional**: ingest raw ad click events; return aggregated click counts per `ad_id` over 1-minute, 1-hour, and 1-day windows (filterable by country/device); query top-*100* most-clicked ads over the last *N* minutes; produce exact daily reconciled totals for advertiser billing and audit.
- **Non-functional**: real-time counts visible within *30–60 seconds* of click; dashboard query P99 < 200 ms; zero silent data loss on broker or worker crash; strict deduplication so retries never double-bill advertisers.
- **Out of scope**: ad auction/CTR prediction (covered in AI/ML Ads Click Prediction), fraud ML model training.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Click volume | *1B clicks/day* ÷ 86,400 | ~11,600/s avg, ~58,000/s peak (*5×* live event) |
| Raw click stream | 1B/day × *200 B/event* | 200 GB/day (~2.3 MB/s avg, ~11.6 MB/s peak) |
| Raw archive (1 year) | 200 GB/day × 365 | 73 TB/year raw (~18–25 TB Parquet compressed) |
| 1-min rollup rows | *400k active ads/min* × 1,440 min/day × *64 B/row* | ~576M rows/day (~36.9 GB/day raw) |
| Dashboard queries | *10,000 advertisers + pacing* | ~1,000 QPS (mostly read-only time-range scans) |

**Reading the numbers**: raw click volume (~11.6 MB/s peak) fits easily on a modest Kafka cluster, while stateful deduplication, late-arriving mobile events, hot-ad skew, and exact billing reconciliation are the true SDE-III challenges.

---

## 3. API Contracts & Data Schema
- Ingestion (internal redirector): `POST /v1/clicks` `{click_id, ad_id, campaign_id, user_id, country, device, event_ts}` → `202`
- Dashboard query: `GET /v1/ads/{ad_id}/metrics?from=<ts>&to=<ts>&granularity=1m|1h&filter=...` → `{buckets[{ts, count}]}`
- Top-K query: `GET /v1/ads/top?window_min=5&limit=100` → `{items[{ad_id, count}]}`

```sql
-- Raw immutable audit log (Object Storage / Iceberg Parquet, partitioned by event_date/hour)
raw_clicks(click_id UUID, ad_id BIGINT, campaign_id BIGINT, user_id BIGINT,
           country CHAR(2), device TEXT, event_ts TIMESTAMPTZ, ingest_ts TIMESTAMPTZ)

-- OLAP serving store (ClickHouse / Apache Pinot / Druid), keyed for idempotent upsert/replace
ad_click_agg_1m(ad_id BIGINT, bucket_start TIMESTAMPTZ, country CHAR(2), device TEXT,
                click_count BIGINT, source TEXT, updated_at TIMESTAMPTZ,
                PRIMARY KEY (ad_id, bucket_start, country, device))
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Redirect[Ad Click Redirector] --> Ingest[Click Collector API]
    Ingest --> KafkaRaw[Kafka: raw_clicks - partitioned by ad_id or salted]
    KafkaRaw --> Archive[Sink to Object Storage: Immutable Parquet]
    KafkaRaw --> Stream[Stream Processor: Flink - Dedup + Event-Time Windows]
    Stream -->|Late > watermark| SideOut[Late Events Topic]
    Stream -->|1m rollups + Top-K| OLAP[(OLAP Store: ClickHouse / Pinot)]
    Archive --> Batch[Hourly / Daily Batch Reconciliation: Spark]
    SideOut --> Batch
    Batch -->|Authoritative overwrite by bucket| OLAP
    Batch --> Billing[(Billing Ledger DB)]
    Advertiser[Advertiser Dashboard] --> QueryAPI[Query API] --> OLAP
```

### Key flow
```mermaid
sequenceDiagram
    participant I as Click collector
    participant K as Kafka raw_clicks
    participant F as Stream processor (Flink)
    participant O as OLAP store
    participant B as Raw archive + batch job
    participant Bill as Billing ledger
    I->>K: publish click (key: ad_id, plus hash(click_id) % K if hot)
    K->>B: archive every raw click
    K->>F: consume click
    Note over F: drop repeated click_id, count in 1-minute event-time windows
    alt on time, or within the allowed lateness
        F->>O: overwrite the full total for (ad_id, minute, country, device)
    else later than that
        F->>B: late events topic
    end
    opt Flink worker crashes
        Note over K,O: restore the checkpoint, replay Kafka, overwrite the same totals
    end
    B->>O: batch pass: dedup the day, remove bots, replace the partitions
    B->>Bill: write the authoritative totals
```

**Say while drawing:** A hot ad is split by `hash(click_id)`, so repeats of one click still meet on the same shard. Flink overwrites whole totals instead of adding, so a replay cannot count twice, and billing uses the batch totals, not the live ones.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Event time, watermarks, and late-arriving clicks
Mobile devices frequently lose connectivity and flush click events minutes late. Grouping by **processing time** shifts clicks into the wrong minute/day and breaks billing reconciliation.
- Use **event time** (`event_ts`, clamped against client clock skew using server-signed impression timestamps from the ad redirector) inside Apache Flink tumbling windows (1-minute buckets).
- Configure a bounded **watermark** (e.g., *2 minutes* behind max observed event time) plus an **allowed lateness** window (e.g., *10 minutes*) during which late clicks emit updated bucket totals that overwrite `(ad_id, bucket_start, country, device)` in OLAP.
- Route events arriving past allowed lateness to a **side output** (`Late Events Topic`) so they are never silently dropped and are folded into the next hourly/daily batch reconciliation pass.

### Exactly-once deduplication & billing accuracy
Ad clicks can be duplicated by client retries, double-taps, or Kafka at-least-once redelivery:
- Every ad impression issues a signed `impression_id` / `click_id` (unique per click).
- Inside Flink, maintain a **keyed RocksDB state** (scoped to `click_id` with a *15-minute* TTL) backed by distributed checkpoints (a variant of the Chandy-Lamport snapshot) to suppress real-time duplicates without running out of RAM.
- Write **idempotent window overwrites** (total count for `(ad_id, bucket_start, ...)` rather than `+= delta`) into OLAP via transactional/upsert semantics so replaying a checkpoint after a worker crash never double-counts a bucket. A primary key does not enforce uniqueness in every OLAP store (ClickHouse replaces duplicate rows only during background merges), so check how yours does upserts.

### Solving hot-ad partition skew (two-stage pre-aggregation)
Partitioning Kafka and Flink solely by `ad_id` breaks when a viral campaign or live-sport ad receives *20% of all clicks* (~11,600/s on a single Flink task slot).
- **Stage 1 (salted local pre-aggregation)**: shard hot `ad_id`s with a random salt `(ad_id, hash(click_id) % K)` (e.g., `K = 16`)—keeping the same `click_id` on the same salted shard so deduplication still works!—and compute 1-minute partial counts per salted key.
- **Stage 2 (global combine)**: sum the `K` partial counts per `(ad_id, bucket_start)` downstream (`K` messages/minute per hot ad is trivial).

### Real-time speed + batch reconciliation (Lambda vs. Kappa)
Streaming gives 30-second dashboard visibility, while billing requires auditable exactness over late events and retroactive fraud filtering:
- **Lambda reconciliation**: archive all raw events immutably in Parquet; run an hourly/daily Spark job that performs global deduplication over the full 24h window, strips newly detected bot clicks, atomically replaces finalized partitions in `OLAP`, and emits the authoritative rows to `Billing Ledger DB`.
- **Kappa alternative**: retain raw events in Kafka (tiered storage) and replay Flink from the start offset when logic changes; still requires a deterministic cutoff for immutable billing invoices.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Flink worker crashes mid-window | Restores from latest RocksDB incremental checkpoint in object storage and replays Kafka offsets; idempotent bucket overwrites prevent double-counting |
| Kafka ingestion spike (5×) | Auto-scale stateless collectors and Flink parallelism; lag increases slightly without dropping clicks; Kafka disk absorbs hours of backlog |
| OLAP store slows or restarts | Flink backpressures cleanly (buffering in Kafka); dashboard serves cached recent aggregates with staleness indicator |
| Bot click-farm flood on one ad | Edge rate-limiting + real-time click-velocity filter tags suspicious clicks; batch fraud job strips them before billing invoice finalization |
| Late events arrive hours after outage | Side-output + raw Parquet archive capture every event; batch reconciliation updates OLAP buckets and adjusts next billing cycle |

---

## 6. Interview Checklist
- [ ] Click rate, peak burst, raw Parquet storage, and 1-minute rollup arithmetic shown
- [ ] Event-time windowing, bounded watermarks, allowed lateness, and side-output late handling explained
- [ ] Deduplication by signed `click_id` + idempotent bucket overwrites (never `+= delta`)
- [ ] Two-stage salted aggregation (`(ad_id, hash(click_id) % K)`) solves hot-ad skew without breaking dedup
- [ ] Streaming speed layer paired with immutable Parquet batch reconciliation for exact billing
