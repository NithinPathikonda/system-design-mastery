# System Design: Image Generation Service

## The idea
- **Hard part**: creating 5M images per day on expensive GPUs, without losing a job or charging for it twice.
- **Picture it**: a shop that frames pictures, paid with tokens. You leave your picture, your tokens go into a jar, and you get a ticket. Nobody waits next to the saw. The shop keeps the tokens only when the finished frame has been checked.
- **Key idea**: put the work in a *queue*. One transaction reserves the credits, creates the job and writes the message for the queue. The API checks the prompt before that, and every image is checked before anyone sees it. A worker may mark the job `CHARGED` only if its `lease_epoch` is still the current one.
- **Why the simple way fails**: create the image inside the web request. It needs *5 GPU-seconds*, and a timeout loses the work. Without a queue, you must also buy GPUs for the worst minute. And without `lease_epoch`, a worker that wakes up late can overwrite the images of the new worker.
- **Remember**: "Queue the work, reserve the credits together with the job, let only the current worker finish it, and check safety twice."

---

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
    actor U as User
    participant API as Job API
    participant DB as Jobs, credits, outbox DB
    participant W as GPU worker
    participant Chk as Image safety check
    participant S as Object storage + CDN
    U->>API: POST /v1/jobs (prompt, Idempotency-Key)
    Note over API: check the prompt before spending GPU time
    API->>DB: one transaction: job + reserve credits (RESERVED) + outbox
    API-->>U: 202 job_id
    DB--)W: outbox relay, then the priority queue
    W->>DB: claim: raise lease_epoch, renew the lease while running
    W->>Chk: generated images
    alt images are safe
        Chk->>S: upload
        W->>DB: one transaction: images + CHARGED, only if lease_epoch is still mine
        U->>API: GET /v1/jobs/{id}
        API-->>U: done, with signed CDN URLs
    else safety check does not answer
        Chk--xW: down
        Note over DB,Chk: hold the images, never publish unchecked output
    else worker dies
        Note over DB,W: lease expires, the job is queued again with a higher lease_epoch
        Note over DB: final failure or cancel: REFUNDED, only if still RESERVED
    end
```

**Say while drawing:** Credit reservation, job creation, and the outbox row happen in one database transaction so concurrent requests cannot double-spend and no job is lost before queueing. Monotonic `lease_epoch` makes billing strictly once even if a stalled worker wakes up late, and we check safety both before burning GPU time and before publishing any image.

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
