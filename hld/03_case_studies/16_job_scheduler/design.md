# System Design: Distributed Job & Cron Scheduler

## 1. Requirements & Scope
- **Functional**: register one-off delayed jobs, recurring cron schedules (with IANA timezone), and optional retry policies (exponential backoff + max attempts + dead-letter queue); cancel/pause jobs; inspect run history and status.
- **Non-functional**: dispatch jitter P99 < 2 seconds from `scheduled_at`; at-least-once execution with idempotency keys passed to workers; zero lost jobs across scheduler/worker crashes; 99.95% scheduling availability.
- **Out of scope**: arbitrary multi-stage ML DAG orchestration (covered in ML Pipeline DAG), distributed map-reduce engines.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Daily executions | *10M jobs × 10 runs/day* | 100M executions/day |
| Throughput | 100M ÷ 86,400 | ~1,160/s avg, ~30,000/s peak (*top-of-hour cron spike*) |
| Active job definitions | *10M jobs × 1 KB* | 10 GB |
| Execution history | 100M/day × *500 B/run* | 50 GB/day (~18.25 TB/year before archival) |
| Time-bucket shards | *64 shards* across peak 30,000/s | ~470 claims/s per shard |

**Reading the numbers**: average load is small (~1,160/s), but cron jobs cluster heavily at `:00` minutes (`0 * * * *`, `0 0 * * *`). Partitioning the schedule index by `(shard_id, next_run_at)` and spreading dispatch across workers eliminates top-of-hour hotspots.

---

## 3. API Contracts & Data Schema
- `POST /v1/jobs` `{tenant_id, schedule_type: once|cron, cron_expr?, tz?, run_at?, target, retry_policy, misfire_policy}` + `Idempotency-Key` → `201 {job_id}`
- `POST /v1/jobs/{id}/pause` / `DELETE /v1/jobs/{id}`
- `GET /v1/jobs/{id}/runs?cursor=...`

```sql
-- shard_id = hash(tenant_id, idem_key) % 64, so a retried create lands on the same
-- shard and the unique constraint can catch it. Idempotency-Key is required.
-- job_id and run_id carry the shard_id (for example "17-<uuid>"), so requests that
-- have only an id can be routed without asking every shard.
jobs(shard_id SMALLINT, job_id TEXT, tenant_id TEXT, idem_key TEXT NOT NULL,
     cron_expr TEXT, tz TEXT, state TEXT, misfire_policy TEXT, next_run_at TIMESTAMPTZ,
     PRIMARY KEY (shard_id, job_id), UNIQUE (shard_id, tenant_id, idem_key))

-- Composite index for fast due-job scans per shard:
CREATE INDEX idx_due_jobs ON jobs (shard_id, next_run_at) WHERE state = 'ACTIVE';

job_runs(shard_id SMALLINT, run_id TEXT, job_id TEXT, scheduled_at TIMESTAMPTZ,
         status TEXT, attempt INT, lease_owner TEXT, lease_expires_at TIMESTAMPTZ,
         fencing_token BIGINT, idempotency_token TEXT,
         PRIMARY KEY (shard_id, run_id),
         UNIQUE (shard_id, job_id, scheduled_at))   -- one logical run per cron slot
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Client[Tenants / Services] --> API[Job Control API]
    API --> DB[(Sharded Schedule & Runs DB)]
    Coord[Shard Coordinator: etcd / ZooKeeper] -.->|assigns shards 0..63| Poll[Scheduler Pollers]
    Poll -->|claim due window + create job_runs| DB
    Poll -->|enqueue run_id| Q[Kafka / Partitioned Task Queue]
    Q --> W[Worker Pool]
    W -->|heartbeat / renew lease| DB
    W -->|execute with idempotency_token| Target[Target HTTP / RPC / Handler]
    W -->|max retries exceeded| DLQ[Dead Letter Queue]
```

### Key flow
```mermaid
sequenceDiagram
    participant Poll as Scheduler Poller
    participant DB as Schedule & Runs DB
    participant Q as Task Queue
    participant W as Worker
    participant Target as Target Handler

    Poll->>DB: Tx: claim due jobs, INSERT job_runs (UNIQUE job_id, scheduled_at), advance next_run_at
    DB-->>Poll: Committed run_ids
    Poll->>Q: Enqueue run_id
    Q-->>W: Deliver run_id
    W->>DB: Claim lease (RUNNING, fencing_token=1, lease=30s)
    W->>Target: Execute(idempotency_token)
    alt Target succeeds before lease expires
        Target-->>W: 200 OK
        W->>DB: UPDATE job_runs SET status=SUCCEEDED WHERE run_id=id AND fencing_token=1
        DB-->>W: 1 row updated
    else Worker stalls past lease_expires_at
        Note over DB,W: Sweeper re-queues run; Worker B claims with fencing_token=2
        W->>DB: Stale UPDATE ... WHERE fencing_token=1
        DB-->>W: 0 rows updated (stale write rejected)
    else Target times out
        Target--xW: Timeout (ambiguous outcome)
        W->>DB: Mark TIMED_OUT, schedule retry with same idempotency_token (or DLQ after max_attempts)
    end
```

**Say while drawing:** "Pollers advance `next_run_at` and insert `job_runs` in one transaction with a unique `(shard_id, job_id, scheduled_at)` constraint so failover never double-fires a cron slot. On execution, monotonic `fencing_token` blocks a stalled worker from overwriting a newer attempt, and a deterministic `idempotency_token` lets downstream targets absorb retries after a timeout."

---

## 5. SDE-III Deep Dives & Bottlenecks
### Partitioned time-bucket polling without thundering herds
Having every scheduler instance scan a single `jobs` table causes lock contention and duplicate dispatches. Instead:
- Partition `jobs` into *64* (or *256*) logical shards by `shard_id = hash(tenant_id, idem_key) % N`.
- Assign each shard to **one active Scheduler Poller** via leases in etcd/ZooKeeper (or use PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` within each shard).
- Each poller queries `WHERE shard_id = :s AND state = 'ACTIVE' AND next_run_at <= NOW() + INTERVAL '5 seconds'` in bounded batches (e.g., *500 rows*), inserts `job_runs` with `UNIQUE (shard_id, job_id, scheduled_at)`, and advances `jobs.next_run_at` to the next cron slot **in the same ACID transaction**. Because `UNIQUE (shard_id, job_id, scheduled_at)` enforces uniqueness per slot, even a brief dual-poller overlap during shard failover cannot create two runs for the same cron tick.

### Leases, heartbeats, and fencing tokens (preventing split-brain)
A worker claiming a run sets `status = 'RUNNING'`, `lease_owner = worker_id`, `lease_expires_at = NOW() + 30s`, and increments a monotonic **`fencing_token`** (`fencing_token = fencing_token + 1`).
- Workers renew their lease every *10 s* while executing (`WHERE run_id = :id AND status = 'RUNNING' AND fencing_token = :tok`).
- If worker A stalls (GC pause or network partition) past `lease_expires_at`, a lease sweeper re-queues the run and worker B claims it with `fencing_token = 2`.
- When worker A wakes up and tries to mark the run `SUCCEEDED` with `fencing_token = 1`, the conditional update `WHERE run_id = :id AND fencing_token = 1` affects **0 rows** and is rejected. Passing `(run_id, fencing_token)` (and deterministic `idempotency_token = hash(job_id, scheduled_at)`) to downstream handlers lets idempotent targets reject stale writes too.

### Top-of-the-hour cron spikes & tenant fairness
Because users love `0 * * * *`, load spikes 25× at `:00`. Mitigate with:
- **Pre-fetching**: pollers materialize due runs *5–10 seconds ahead* into a Kafka buffer or Redis delayed wheel so the database never absorbs the exact-second spike. Kafka delivers at once, so workers (or the delay wheel) must hold each run until its `scheduled_at`.
- **Optional jitter**: allow non-strict cron jobs to opt into `jitter_s` (e.g., `0..30 s`) to spread starts smoothly.
- **Per-tenant concurrency caps**: enforce max in-flight runs per `tenant_id` in workers so one tenant's slow jobs cannot starve other tenants.

### Misfire policies and DST-safe cron scheduling
- Always compute `next_run_at` in the job's stored IANA timezone (`tz`) and store it in UTC—never add fixed `86400 s` across Daylight Saving Time transitions (which skips or repeats an hour).
- When a scheduler outage delays a cron job past multiple missed ticks, consult `misfire_policy`: `FIRE_ONCE` (run once now, advance to next future slot — safe default), `SKIP` (drop missed ticks, wait for next future slot), or `CATCH_UP` (replay every missed slot sequentially — required for hourly billing/ETL).

### Failure modes
| Failure | Response |
| :--- | :--- |
| Scheduler poller crashes | Coordinator lease expires (*~10 s*), assigns shard to healthy poller; `UNIQUE (job_id, scheduled_at)` prevents duplicate runs |
| Worker dies mid-execution | `lease_expires_at` expires; sweeper transitions run to `RETRYING` with exponential backoff + jitter and bumps `fencing_token` |
| Downstream target times out | Ambiguous outcome: mark attempt `TIMED_OUT`, retry with same `idempotency_token` (or halt if target is marked non-idempotent and alert) |
| Poison job crashes workers repeatedly | After `max_attempts` (e.g., *5*), mark `DEAD_LETTERED`, route to DLQ, and avoid infinite retry storms |
| Queue unavailable after DB created `job_runs` | `job_runs` rows stuck in `PENDING` past *15 s* are picked up directly by a DB-backed outbox/sweeper and re-enqueued |

---

## 6. Interview Checklist
- [ ] Daily executions, top-of-hour cron spike, and per-shard rate arithmetic shown
- [ ] Sharded due-job scans + `UNIQUE (job_id, scheduled_at)` prevent duplicate cron triggers
- [ ] Lease + monotonic `fencing_token` + `idempotency_token` guard against split-brain and retries
- [ ] Pre-fetching, jitter, and per-tenant concurrency limits absorb `:00` spikes
- [ ] IANA timezone DST handling and explicit `misfire_policy` (`FIRE_ONCE` / `SKIP` / `CATCH_UP`)
- [ ] DB-backed `PENDING` sweeper avoids DB-to-queue dual-write job loss
