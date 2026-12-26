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
jobs(job_id PK, user_id, idem_key, status, attempts, priority, created_at, UNIQUE (user_id, idem_key))
images(image_id PK, job_id, object_key, safety_result)
usage(job_id PK, user_id, credits)        -- one charge per job
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[User] --> API[Job API: quota and prompt check]
    API --> DB[(Jobs)]
    API --> Q[Priority queues]
    Q --> W[GPU workers]
    W --> Chk[Image safety check]
    Chk --> S[(Object storage)]
    Chk --> DB
    S --> CDN[CDN with signed URLs] --> U
```

---

## 5. SDE-III Deep Dives & Bottlenecks
### Queueing and fairness
Separate queues by tier, with a share reserved for free users so they are not starved. Limit running jobs per user. Show queue position or an honest wait estimate.

### Using GPUs well
Keep models loaded, since loading takes long. Batch jobs with the same model and size. Fewer generation steps or a distilled model trade some quality for speed. Scale on queue wait time, and remember new GPU machines take minutes to be ready.

### Exactly one charge
A worker takes a job with a lease and renews it. If it dies, the job returns to the queue; after a few tries it fails. Write the result and the usage row in one transaction keyed by `job_id`, so a second worker finishing late changes nothing.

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
