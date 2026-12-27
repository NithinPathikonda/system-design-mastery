# System Design: Metrics and Monitoring (Datadog / Prometheus style)

## The idea
- **Hard part**: storing 10 million points per second cheaply, without letting the number of different series explode.
- **Picture it**: the notebook of a weather station. Readings come every minute, so nobody writes the full time again, and they note only what changed. For old years they keep the count, sum, lowest and highest value of each hour, not every reading.
- **Key idea**: store *differences* instead of full values, find series through an *inverted index* of labels, and *downsample* old data. Limit how many series each team may create.
- **Why the simple way fails**: 16 bytes per raw point is about 14 TB per day; compressed to about 1.4 bytes it is 1.2 TB. Labels are the bigger trap. A metric on *100 servers* is 100 series. Add `user_id` with *1M users* and it can become 100M, as many as the whole platform has now.
- **Remember**: "Compress the points, downsample the old ones, and guard the number of series, because that breaks first."

---

## 1. Requirements & Scope
- **Functional**: collect metrics from servers; query and graph them; alert on rules; keep long-term history at lower detail.
- **Non-functional**: dashboard queries P95 < 500 ms for recent data; alerts fire within *1 minute*; monitoring keeps working when the monitored system fails.
- **Out of scope**: logs and traces ([see observability](../../01_fundamentals/16_observability_and_slo/README.md)).

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Ingestion | *100,000 servers × 100 points/s* | 10M points/s |
| Raw size | 10M × 16 B (8 B time + 8 B value) | 160 MB/s, ~14 TB/day |
| Compressed | 10M × *~1.4 B per point* | ~1.2 TB/day |
| Active series | 100,000 × *1,000* | 100M series |

**Reading the numbers**: 1.4 bytes per point is about what [Facebook's Gorilla paper](https://doi.org/10.14778/2824032.2824078) reported (1.37) for its data; yours may differ. The **number of series** (cardinality) is often a harder limit than bytes, because each needs index memory.

---

## 3. API Contracts & Data Schema
- `POST /v1/metrics` (batched, compressed)
- `GET /v1/query?expr=...&start=...&end=...&step=...`
- `POST /v1/alert-rules` `{expr, for, severity, route}`

```text
series: metric name + labels {service="checkout", region="ap-south-1"} -> series_id
chunk:  series_id, start_time, compressed (timestamp, value) pairs
index:  label=value -> series ids
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Ag[Agents] --> GW[Ingest gateway: auth, limits]
    GW --> Q[Durable log]
    Q --> Ing[Ingesters: memory + write-ahead log]
    Ing --> Obj[(Compressed blocks in object storage)]
    Obj --> Down[Downsampler]
    Down --> Obj
    Qe[Query service] --> Ing
    Qe --> Obj
    Al[Alert evaluator] --> Qe
    Al --> Route[Alert routing] --> Pager[Chat and paging]
```

### Key flow
```mermaid
sequenceDiagram
    participant Ag as Agent
    participant GW as Ingest gateway
    participant Q as Durable log
    participant Ing as Ingester (RAM + WAL)
    participant Obj as Object storage
    Ag->>GW: push compressed metric batch
    alt rate limit or cardinality cap exceeded
        GW--xAg: 429 Too Many Requests (agent backs off + buffers locally)
    else accepted
        GW->>Q: append batch
        Q-->>GW: ack
        GW-->>Ag: 202 Accepted
        Q->>Ing: consume series points
        Note over Ing: write to WAL + in-memory Gorilla chunks
        alt ingester crashes before flush
            Note over Ing: replay WAL + durable log on restart
        else block window complete
            Ing->>Obj: flush immutable compressed block
        end
    end
```

**Say while drawing:** Separating ingestion via a durable log absorbs traffic spikes, while recent points stay queryable in ingester memory even if object storage slows down.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Push or pull
| Pull (server scrapes targets) | Push (agents send) |
| :--- | :--- |
| Easy to see that a target is down | Works for short jobs and behind firewalls |
| Needs service discovery | Needs protection from floods |

### Storing time series
Times arrive at regular steps, so store the *difference of differences*; neighbouring values are similar, so XOR them. Recent data stays in memory with a write-ahead log, then goes to immutable blocks. Find series through an inverted index of labels, then read only the needed time range.

### Cardinality
`user_id` or a request id as a label creates millions of series. Set limits per tenant and per metric, reject or drop with a counted warning, and send that detail to logs or traces instead.

### Downsampling
Keep *raw 15 days, 1-minute for 90 days, 1-hour for 2 years*. For each window keep `count, sum, min, max`; an average alone cannot be combined correctly, and percentiles need histograms.

### Alerting
Evaluate rules on a schedule. Require the condition `for` some minutes to avoid flapping. Group related alerts, silence during maintenance, and suppress symptoms of a known outage. Partition rules across evaluators, with a lease so one owner sends.

### Who monitors the monitor
Run it apart from the systems it watches, and send a constant "I am alive" alert to an outside service that pages if it **stops**.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Ingester crashes | Replay the log and write-ahead log; keep replicas |
| Ingest spike | The log buffers; agents back off and keep a small local buffer |
| Huge query | Limit time range and series; precompute common ones |
| Object storage slow | Recent data still served from memory |
| Late points | Accept within a window; mark or drop older ones |

---

## 6. Interview Checklist
- [ ] Cardinality explained and limited
- [ ] Compression and tiered retention
- [ ] Downsampling keeps the right aggregates
- [ ] Alert flapping and grouping
- [ ] Monitoring is monitored
