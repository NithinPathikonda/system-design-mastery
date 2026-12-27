# System Design: Online Code Judge (LeetCode / Codeforces)

## The idea
- **Hard part**: running untrusted code safely and fairly at 555 contest submissions/s without sandbox escapes or noisy neighbours skewing runtimes.
- **Picture it**: a sealed crash-test bay for unknown engines. Each engine runs alone in a locked fireproof booth with a fuel cap, stopwatch, and no outside pipes; the inspector feeds fuel through a hatch and sweeps the booth clean after.
- **Key idea**: *priority-queued microVM sandboxes* on dedicated pinned cores. Pre-warmed contest workers read the 100 GB test corpus from local NVMe, compile and run in Firecracker/gVisor + seccomp + cgroups v2 with piped stdin/stdout, and fence verdicts with `attempt`.
- **Why the simple way fails**: running 555 peak submissions/s (*2 s* each = 1,110 cores) on web API servers crashes intake, and fetching *20 MB* suites per run wastes 11.1 GB/s from object storage. Shared-kernel containers risk host escape.
- **Remember**: "Use priority queues, isolate compile and run in no-network microVMs on pinned cores, and cache tests on local NVMe."

---

## 1. Requirements & Scope
- **Functional**: browse problems; submit code in multiple languages (C++, Python, Java, Go) for full judging or run against custom sample inputs; compile and execute code against hidden test suites; return verdicts (`ACCEPTED`, `WRONG_ANSWER`, `TIME_LIMIT_EXCEEDED`, `MEMORY_LIMIT_EXCEEDED`, `RUNTIME_ERROR`, `COMPILE_ERROR`) with runtime/memory metrics; host timed coding contests with a live leaderboard.
- **Non-functional**: **strict security isolation** (untrusted code must never escape the sandbox, read hidden test files of other problems, or touch the network); deterministic runtime/memory verdicts; P95 verdict turnaround < 5 s in normal traffic and < 15 s during contest peaks; zero lost submissions across worker crashes; 99.95% submission intake availability.
- **Out of scope**: browser IDE collaborative editing, post-contest plagiarism detection ML pipelines, discussion forums.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Daily practice submissions | *2M submissions/day* ÷ 86,400 | ~23 submissions/s avg |
| Weekly contest burst | *100,000 contestants* × *6 submissions* ÷ *5,400 s* (*90 min*) | ~111/s contest avg, ~555/s peak (*5× spike*) |
| Peak judge CPU cores | 555 submissions/s × *2.0 s avg compile + run* | 1,110 active CPU cores |
| Peak judge nodes | 1,110 cores ÷ *14 judge slots/node* (*16 physical cores, 2 kept for the system*) | ~80 nodes (pre-warm *100 nodes* for headroom) |
| Hidden test-case corpus | *5,000 problems* × *20 MB avg suite* | 100 GB total (fits on local worker NVMe SSD) |
| Annual submission metadata | 2M/day × 365 × *500 B/row* | 365 GB/year in SQL |
| Annual source-code blobs | 2M/day × 365 × *4 KB avg* | 2.92 TB/year in object storage |

**Reading the numbers**: Practice load (~23 req/s) is tiny, but scheduled contests create a predictable **25× burst** (~555 submissions/s) needing ~100 dedicated compute nodes. Meanwhile, the entire test-case corpus (100 GB) fits comfortably on local NVMe disks attached to each judge worker, completely eliminating object-storage read bottlenecks during contests.

---

## 3. API Contracts & Data Schema
- `POST /v1/submissions` (`Idempotency-Key`) `{problem_id, contest_id?, language, source_code}` → `202 {submission_id, status: QUEUED}`
- `GET /v1/submissions/{id}` → `200 {submission_id, status, verdict?, runtime_ms?, memory_kb?, failed_case_index?}` (or SSE/WebSocket push when verdict lands)
- `POST /v1/runs` `{problem_id, language, source_code, custom_stdin}` → `202 {run_id}` (ephemeral custom-input run, lower priority than contest judging)
- `GET /v1/contests/{id}/leaderboard?page=1&limit=50` → `200 {entries: [{rank, user_id, score, penalty_sec}]}`

```sql
-- Submissions metadata (PostgreSQL, sharded by user_id; submission_id carries the shard number,
-- for example in the free bits of a UUID version 8).
-- Not partitioned by created_at: PostgreSQL requires a UNIQUE key to include the partition column,
-- so UNIQUE (user_id, idem_key) would no longer be possible.
submissions (
    submission_id   UUID PRIMARY KEY,
    user_id         BIGINT NOT NULL,
    problem_id      INT NOT NULL,
    contest_id      INT,
    idem_key        TEXT NOT NULL,
    language        TEXT NOT NULL,
    source_blob_key TEXT NOT NULL,          -- S3/GCS key for source code
    status          TEXT NOT NULL,          -- QUEUED | RUNNING | DONE | SYSTEM_ERROR
    verdict         TEXT,                   -- AC | WA | TLE | MLE | RE | CE
    runtime_ms      INT,
    memory_kb       INT,
    attempt         INT NOT NULL DEFAULT 0, -- fencing counter for crash retries
    created_at      TIMESTAMPTZ NOT NULL,
    judged_at       TIMESTAMPTZ,
    UNIQUE (user_id, idem_key)
);

problems (
    problem_id       INT PRIMARY KEY,
    time_limit_ms    INT NOT NULL,          -- e.g. 2000 ms (scaled by language multiplier)
    memory_limit_kb  INT NOT NULL,          -- e.g. 262144 KB (256 MB)
    testcase_version INT NOT NULL,
    testcase_sha256  TEXT NOT NULL,
    checker_type     TEXT NOT NULL          -- EXACT | FLOAT_EPS | CUSTOM_CHECKER
);

outbox_events (                             -- same shard and same transaction as the submission change
    seq_id           BIGSERIAL PRIMARY KEY,
    submission_id    UUID NOT NULL,
    event_type       TEXT NOT NULL,         -- JOB_QUEUED | VERDICT
    payload          JSONB NOT NULL,
    published_at     TIMESTAMPTZ
);

contest_standings (                         -- source of truth for the Redis leaderboard
    contest_id       INT NOT NULL,
    user_id          BIGINT NOT NULL,
    problem_id       INT NOT NULL,
    first_ac_at      TIMESTAMPTZ,
    wrong_before_ac  INT NOT NULL DEFAULT 0,
    PRIMARY KEY (contest_id, user_id, problem_id)
);
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    User[Contestants & Practice Users] --> GW[API Gateway + Per-User Rate Limiter]
    GW --> SubAPI[Submission Service]
    SubAPI -->|write source blob| Obj[(Object Storage: Source & Test Suites)]
    SubAPI -->|insert QUEUED + outbox| DB[(Submissions DB: PostgreSQL)]
    SubAPI -.->|push verdict via SSE/WS| User
    DB -->|Outbox Relay| Q[Priority Queues: Contest / Practice / Run]
    Q --> Pool[Judge Worker Pool: Dedicated CPU Nodes]
    Pool -->|read-only cache on NVMe| LocalCache[(Local NVMe Test-Case Cache)]
    LocalCache -.->|cache miss sync| Obj
    Pool -->|run untrusted code inside| Sandbox[MicroVM / Seccomp + Cgroups v2 Sandbox]
    Pool -->|conditional verdict update + outbox| DB
    DB -->|Outbox Relay| Bus[Kafka: verdict-events]
    Bus --> LB[Leaderboard Aggregator + Redis ZSET]
    Bus --> SubAPI
```

### Key flow
```mermaid
sequenceDiagram
    participant U as Contestant
    participant API as Submission Service
    participant DB as Submissions DB
    participant Q as Contest Queue
    participant W as Judge Worker
    participant SB as Isolated Sandbox
    participant LB as Leaderboard Service
    U->>API: POST /submissions (problem_id, contest_id, code, idem_key)
    API->>DB: insert QUEUED + outbox (UNIQUE user_id, idem_key)
    API-->>U: 202 submission_id (QUEUED)
    DB-->>Q: outbox relay adds the job to the contest queue
    Q->>W: lease submission job (30 s, renewed while judging)
    W->>DB: claim RUNNING, increment attempt = 1
    W->>SB: compile inside resource-capped compile sandbox
    alt compile fails
        SB-->>W: compiler stderr
        W->>DB: UPDATE status=DONE, verdict=CE WHERE attempt=1, + outbox
    else compile succeeds
        loop each test case (fail-fast on first failure)
            W->>SB: run binary with stdin, CPU/wall/RAM/PID limits, no network
            SB-->>W: stdout, exit_code, cpu_ms, peak_memory_kb
            W->>W: compare stdout with expected output via checker
        end
        W->>DB: UPDATE status=DONE, verdict=AC/WA/TLE/MLE/RE WHERE attempt=1, + outbox
    end
    alt attempt 1 is still the current attempt
        DB-->>W: 1 row updated
        W-->>Q: ack message
        DB-->>LB: outbox relay sends verdict (standings DB, then Redis ZSET)
        DB-->>API: outbox relay sends verdict
        API-->>U: push final verdict over SSE/WebSocket
    else worker stalled and the job was given to another worker
        DB-->>W: 0 rows, attempt is now 2, result dropped
    end
```

**Say while drawing:** Submission intake is fully decoupled from code execution via priority queues so a 555/s contest burst degrades gracefully into a few seconds of queue wait instead of crashing the API. Each worker compiles and executes untrusted code inside a locked-down microVM or seccomp/cgroups sandbox with zero network access, and writes the verdict conditionally on `attempt` so a stalled worker can never overwrite a retried run.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Multi-layer sandboxing for untrusted code execution
Plain Docker containers share the host Linux kernel; a single kernel privilege-escalation vulnerability or unblocked syscall lets submitted code escape to the host or read other users' submissions.
- **Defense in depth**:
  1. **Hardware/VM boundary (preferred)**: Run each submission inside a short-lived **Firecracker microVM** (each gets its own minimal Linux guest kernel, booted rapidly from pre-warmed memory snapshots) or **gVisor** user-space kernel. Even a guest-kernel exploit stays trapped inside a disposable VM with no secrets.
  2. **OS-level confinement inside the sandbox**: Enforce **Linux namespaces** (PID, mount, UTS, IPC, user, and an isolated **network namespace with no external interfaces**), a strict **seccomp-bpf** syscall allowlist (blocking `socket`, `ptrace`, `mount`, `bpf`, etc.), and **cgroups v2** caps: `memory.max` (hard RAM limit + `memory.swap.max = 0`), `pids.max` (e.g., *64*, so a fork bomb's extra forks fail), and `cpu.max` / pinned core.
  3. **Filesystem & compiler hardening**: Mount the runtime rootfs read-only, give a tiny *64 MB* `tmpfs` scratch cap, and **compile inside a separate sandbox** with a strict compile timeout (*10 s*), RAM cap (*1 GB*), and output binary cap (*64 MB*) to block C++ template recursion bombs or `#include "/dev/zero"` attacks. Never mount hidden test files inside the untrusted user process's filesystem—pipe `stdin` in and read `stdout` out from the trusted parent runner (with a max stdout byte cap to prevent output-limit floods).

### Deterministic timing, memory accounting, and verdict fairness
If one submission runs on an overloaded hypervisor core and another runs on an idle core, identical `O(N log N)` solutions randomly get `TLE`, destroying contest trust.
- **Dedicated pinned cores**: Run judge workers on homogeneous bare-metal or dedicated-CPU instances with **1 sandbox pinned to 1 physical core** (no CPU oversubscription during judging).
- **Both CPU time and wall-clock time limits**: Measure process CPU time (user + sys via `getrusage` / cgroup `cpu.stat`) against `problem.time_limit_ms`, AND enforce a hard wall-clock killer (e.g., `max(2 * time_limit_ms, 5000 ms)`) so `time.sleep(9999)` cannot hang a worker slot while consuming 0 ms CPU.
- **Peak memory measurement**: Read cgroup `memory.peak` (not periodic `/proc` sampling, which misses short allocation spikes) to catch `MLE` reliably.
- **Language-aware multipliers & fail-fast execution**: Apply calibrated per-language limits (e.g., Python/Java startup overhead vs. C++) and stop executing remaining test cases as soon as the first test case fails (`WA`/`TLE`/`MLE`/`RE`) on standard ICPC-style problems, which saves the compute for all later cases.

### Contest burst handling, priority queuing, and test-case caching
Weekly contests start at a fixed clock time and produce predictable *25×* traffic spikes.
- **Scheduled pre-warming**: Rather than waiting for reactive CPU autoscaling (which lags by *3–5 minutes*), pre-warm *100* contest judge nodes *15 minutes* before contest start and scale down smoothly *20 minutes* after the contest ends.
- **Three isolated queue tiers**: Route `contest-judge` (highest weight, dedicated reserved worker pool), `practice-judge` (medium weight), and `custom-run` (lowest weight, sheddable first under extreme load) to separate queues so practice users cannot delay contest verdicts.
- **Local NVMe test-case cache**: At contest start, workers pre-fetch the *4–6* contest problem test suites (*~100 MB* total) from object storage and verify `testcase_sha256`. During practice, workers LRU-cache suites on a *200 GB* local NVMe volume (holding the entire *100 GB* corpus), avoiding repeated object-storage downloads.
- **Per-user submission throttling**: Enforce a rate limit (e.g., *1 submission per 5 seconds* per user) and `UNIQUE (user_id, idem_key)` at the API gateway/DB to block scripts spamming duplicate submissions.

### Live contest leaderboard & crash-safe judging
- **Idempotent crash recovery**: A worker leases a submission for *30 s* and bumps `attempt` in PostgreSQL (`RUNNING`). Judging can take longer (a *10 s* compile plus many cases), so a healthy worker keeps extending its lease. This needs a queue with per-message leases, such as SQS; Kafka has no visibility timeout, so there you would build leases on the `submissions` table. If the host crashes or is OOM-killed mid-run, the queue redelivers the job to another worker (`attempt = 2`). Conditional verdict writes (`WHERE submission_id = :id AND attempt = :a AND status = 'RUNNING'`) ensure a slow zombie worker cannot overwrite a newer verdict.
- **Verdict and event together**: The verdict event is an `outbox_events` row in the same transaction as the verdict. If the worker published it separately, a crash between the two steps would lose the leaderboard update for good. If the crash comes before the queue ack, the next worker sees `DONE` and only acks.
- **Live leaderboard**: Verdict events stream via Kafka to the Leaderboard Service, which updates an idempotent `(contest_id, user_id, problem_id)` state row in PostgreSQL (first `AC` timestamp and wrong-submission count, **recalculated** from that user's submissions, because an outbox can deliver an event twice and adding 1 each time would count it twice) and pushes the user's new composite score into a **Redis Sorted Set** (`ZADD contest:{id}:board <composite_score> <user_id>`). Encoding `score = solved_count * 10^10 - penalty_seconds` lets `ZRANGE ... REV` serve any leaderboard page in $O(\log N + K)$ time.
- **Rejudging**: If a broken test case is discovered mid-contest, bump `problems.testcase_version`, enqueue all `contest_id` submissions for that problem onto a dedicated `rejudge` topic, and recompute the affected users' leaderboard scores deterministically from the DB.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Malicious submission launches fork bomb or allocates 10 GB RAM | `pids.max` and `memory.max` (`swap=0`) in cgroups v2 contain it: extra forks fail, too much memory gets the process killed, and the time limit ends the rest. The verdict is `RE`, `TLE` or `MLE`, and the host is unharmed |
| Infinite `sleep()` or blocking read consumes 0 CPU | Hard wall-clock watchdog kills the sandbox at `max(2 × time_limit, 5 s)` and records `TLE` |
| Judge worker crashes mid-submission | The lease is no longer renewed and expires after *30 s*; another worker reclaims the job with `attempt + 1`; fencing prevents stale verdict overwrites |
| Contest burst exceeds pre-warmed capacity | Priority queues protect `contest-judge` by pausing `custom-run` and throttling `practice-judge`; clients poll/listen via SSE while queue depth drains |
| Redis leaderboard cache restarts mid-contest | Rebuild the Redis `ZSET` in seconds by scanning the compact durable `contest_standings` table (~100,000 rows for one contest) |
| Buggy test case discovered during a live contest | Update test suite version in object storage + DB, invalidate worker cache via `testcase_version`, and trigger async rejudge + leaderboard recomputation |

---

## 6. Interview Checklist
- [ ] Practice baseline (~23/s), 100k-user contest burst (~555/s), peak core/node sizing (~100 nodes), and 100 GB local NVMe test-case cache arithmetic shown
- [ ] Defense-in-depth sandboxing (microVM/gVisor + namespaces + seccomp-bpf + cgroups v2 + no network + sandboxed compilation + piped stdin/stdout)
- [ ] Deterministic verdicts using pinned dedicated cores, both CPU and wall-clock timeouts, `memory.peak`, and fail-fast execution
- [ ] Separate priority queues (`contest`, `practice`, `custom-run`) and scheduled pre-warming handle predictable contest spikes
- [ ] Fencing (`attempt`) handles worker crashes cleanly; Redis `ZSET` backed by durable SQL powers real-time 100k-user leaderboards
