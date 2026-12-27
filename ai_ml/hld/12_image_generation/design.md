# System Design: Image Generation Service

## 1. Requirements & Scope
- **Functional**: prompt → images; job status; cancel; gallery; free and paid tiers.
- **Non-functional**: paid jobs finish P95 < 30 s; unsafe images never shown; no job silently lost or charged twice.
- **Out of scope**: model training, video.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Images | *5M/day* ÷ 86,400 | ~58/s avg, ~174/s peak |
| GPU busy time | 174/s × *5 GPU-seconds* | ~870 GPUs |
| With spare capacity | 870 ÷ *0.7* | ~1,250 GPUs |
| Storage | 5M × *1 MB* | ~5 TB/day |

**Reading the numbers**: GPU seconds are the scarce resource. A queue absorbs peaks, so the service need not buy for the worst minute.

---

## 3. API Contracts & Data Schema
- `POST /v1/jobs` `{prompt, size, count}` + `Idempotency-Key` → `202 {job_id}`
- `GET /v1/jobs/{id}` or SSE progress; `DELETE /v1/jobs/{id}`

```sql
jobs(job_id PK, user_id, idem_key, status, lease_epoch, lease_until, attempts, priority,
     created_at, UNIQUE (user_id, idem_key))
images(job_id, image_index, object_key, safety_result, PRIMARY KEY (job_id, image_index))
credits(user_id PK, available, CHECK (available >= 0))
usage(job_id PK, user_id, credits, state)  -- RESERVED, then CHARGED or REFUNDED
outbox(event_id PK, job_id, published_at)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[User] --> API[Job API: quota and prompt check]
    API --> DB[(Jobs, credits, outbox)]
    DB --> Rel[Outbox relay] --> Q[Priority queues]
    Q --> W[GPU workers]
    W --> Chk[Image safety check]
    Chk --> S[(Object storage)]
    Chk --> DB
    S --> CDN[CDN with signed URLs] --> U
```

### Key flow
```mermaid
sequenceDiagram
    participant U as User
    participant API as Job API
    participant DB as Jobs, Credits & Outbox DB
    participant W as GPU Worker
    participant Chk as Safety & Storage

    U->>API: POST /v1/jobs (prompt, Idempotency-Key)
    Note over API: Run prompt safety check before spending GPU time
    API->>DB: Tx: deduct credits (available >= cost), INSERT job (UNIQUE user_id, idem_key), RESERVED usage, outbox
    DB-->>API: Committed
    API-->>U: 202 {job_id}
    Note over DB,W: Outbox relay -> tier priority queue -> GPU worker claims job (bumps lease_epoch)
    W->>Chk: Run image safety check + upload to object storage
    alt Safety check passes & upload succeeds
        Chk->>DB: Tx: write images & mark usage CHARGED WHERE status=RUNNING AND lease_epoch=epoch
        DB-->>U: Job READY -> fetch image via signed CDN URL
    else Safety check unavailable
        Chk--xW: Service down -> hold images, never publish unchecked output
    else Worker crashes or stalls past lease_until
        Note over DB,W: Sweeper re-queues with higher lease_epoch (stale worker writes 0 rows); on final failure/cancel, REFUNDED returns credits if still RESERVED
    end
```

**Say while drawing:** "Credit reservation, job creation, and the outbox row happen in one database transaction so concurrent requests cannot double-spend and no job is lost before queueing. Monotonic `lease_epoch` makes billing strictly once even if a stalled worker wakes up late, and we check safety both before burning GPU time and before publishing any image."

---

## 5. SDE-III Deep Dives & Bottlenecks
### Queueing and fairness
Separate queues by tier, with a share reserved for free users so they are not starved. Limit running jobs per user. Show queue position or an honest wait estimate.

### Using GPUs well
Keep models loaded, since loading takes long. Batch jobs with the same model and size. Fewer generation steps or a distilled model trade some quality for speed. Scale on queue wait time, and remember new GPU machines take minutes to be ready.

### Creating a job
In **one transaction**: take the credits (`UPDATE credits SET available = available - :cost WHERE user_id = :u AND available >= :cost`), insert the job, a `RESERVED` usage row and an outbox row. A hundred parallel requests cannot spend the same credits, and a crash cannot leave a job that is never queued: the relay publishes the outbox row later. The relay may publish twice, so workers must accept duplicates.

### Exactly one charge
A worker claims a job by increasing `lease_epoch` and renews the lease. If it dies, a sweeper queues the job again; after a few tries it fails. Completion is one transaction guarded by `WHERE job_id = :id AND status = 'RUNNING' AND lease_epoch = :epoch`, which writes the images and marks the usage `CHARGED`. A late worker has an old epoch and changes nothing. Failure or cancel marks it `REFUNDED` and returns the credits, only if it was still `RESERVED`. Exactly-once applies to the charge, not to GPU work, which may be repeated.

### Safety
Check the prompt before spending GPU time and the image before anyone sees it. Add provenance information (for example C2PA) or a watermark, and offer reporting and takedown.

### Cancel
A queued job is removed; a running one stops between steps. Charge according to a stated policy.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Worker crash | Lease expires, retry |
| GPU out of memory | Lower batch size; reject oversize requests up front |
| Safety check down | Hold images, do not publish |
| Storage down | Keep job running state, retry upload before finishing |
| Demand spike | Longer queue, limit free tier first |

---

## 6. Interview Checklist
- [ ] Asynchronous jobs with status
- [ ] GPU estimate and queue-based scaling
- [ ] Idempotent creation and single charge
- [ ] Safety on prompt and image
- [ ] Tier fairness
