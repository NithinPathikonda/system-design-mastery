# System Design Architecture: Distributed ML Training Platform

## The idea
- **Hard part**: keeping 512 GPUs working together for weeks, although one of their 64 machines fails about every 11 hours.
- **Picture it**: an orchestra that can only play when everybody is there. Do not open the hall for half of it. When one player falls ill, all stop, a substitute sits down, and they go on from the last mark in the score.
- **Key idea**: *gang scheduling* gives a job all its GPUs or none. *Asynchronous checkpoints* are the marks in the score, and warm spare machines are the substitutes.
- **Why the simple way fails**: starting with whatever is free. Two jobs that need 512 GPUs can hold 256 each and wait for each other forever. And without checkpoints, a two-week run meets about 30 failures and starts from zero each time. With one every 30 minutes, a failure costs about 15 minutes of work on average, plus the restart.
- **Remember**: "All or nothing when it starts, save often in the background, and measure useful training time, not busy GPUs."

---

## 1. Requirements & Scope
- **Functional**: submit and manage training jobs from 1 to 512 GPUs across 500 ML engineers; enforce team quotas, fair sharing, and preemption; detect node/GPU failures and auto-resume from checkpoints; track lineage (code, data, config, environment) and publish artifacts to a model registry.
- **Non-functional**: high effective GPU goodput (useful training time, not just busy time); zero deadlocks on multi-node gang jobs; automatic crash recovery on multi-week runs; reproducible experiments; 99.9% control-plane availability.
- **Out of scope**: online model serving, raw dataset collection/labeling, hardware datacenter procurement.

---

## 2. Scale & Back-of-the-Envelope Estimation
Inputs in *italics* are assumptions to confirm with the interviewer.

| Item | Calculation | Result |
| :--- | :--- | :--- |
| Cluster size | *2,000 GPUs* ÷ *8 GPUs/node* | 250 GPU nodes |
| Largest job footprint | *512 GPUs* ÷ 8 GPUs/node (512 ÷ 2,000) | 64 nodes (25.6% of cluster) |
| Job submission rate | *3,000 jobs/day* ÷ 1,440 min/day, *peak ×10* | ~2 avg, ~20 peak jobs/min |
| 512-GPU job failure rate | *720 h node MTBF* ÷ 64 nodes | ~11.25 h MTBF (~30 crashes / 14 d) |
| Checkpoint copy (GPU → RAM) | *1 TB* ÷ 64 nodes at *30 GB/s* PCIe | ~15.6 GB/node (< 2 s stall) |
| Checkpoint flush (RAM → storage) | *1 TB* ÷ *20 GB/s* shared storage | ~50 s background write |
| Optimal sync checkpoint interval | √(2 × *50 s* × *11.25 h*) (Young-Daly) | ~34 min (~15–30 min with async) |
| Data read bandwidth (512 GPUs) | 512 × *200 MB/s* (multimodal) or *20 MB/s* (text) | ~102 GB/s (or ~10 GB/s text) |
| Active checkpoint storage | *20 large/med jobs* × *200 GB* × *5 retained* | ~20 TB hot (+ object archive) |

**Reading the numbers**: control-plane QPS (~20 jobs/min) is tiny, so the scheduler can afford careful topology-aware bin-packing. The real bottlenecks are **frequent hardware failures at 64-node scale (~2 per day)**, **1 TB checkpoint I/O**, **fragmentation of 8-GPU nodes**, and **keeping 512 GPUs fed at up to ~100 GB/s**.

---

## 3. API Contracts & Data Schema
- `POST /v1/jobs` `{team_id, priority_tier, gpus, image_digest, git_sha, dataset_version, config_hash, checkpoint_uri, max_retries}` → `202 {job_id}`
- `GET /v1/jobs/{job_id}` → `{status, allocated_nodes, latest_checkpoint, goodput_pct, step}`
- `POST /v1/jobs/{job_id}/cancel` → triggers graceful checkpoint and release
- Internal events: `node.unhealthy`, `job.preempted`, `checkpoint.committed`

```sql
jobs(job_id PK, team_id, user_id, priority_tier, gpus_requested, status,
     git_sha, image_digest, dataset_version, config_hash, created_at)
quotas(team_id PK, guaranteed_gpus, max_borrow_gpus, weight)
checkpoints(checkpoint_id PK, job_id, global_step, storage_uri,
            manifest_hash, status, created_at)
node_health(node_id PK, rack_id, gpu_count, state, last_xid_error, updated_at)
```
`checkpoints.status` moves from `WRITING` to `COMMITTED` only after every rank finishes writing its shard and the manifest is flushed, preventing half-written checkpoints from ever being loaded on resume.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Eng[500 ML Engineers] --> API[Job Submission API]
    API --> Meta[("Job & Lineage Store")]
    API --> Sched["Gang & Fair-Share Scheduler"]

    subgraph Compute["GPU Cluster (250 Nodes / 2,000 GPUs)"]
        Sched -->|"atomic gang + topology"| Nodes[GPU Worker Nodes]
        Nodes -->|"NVLink / IB RDMA"| Nodes
        Nodes --> Health["Node Health & XID Agent"]
        Health -->|"cordon & replace"| Sched
    end

    subgraph Storage["Data & Checkpoints"]
        Lake[("Sharded Training Lake")] --> Cache[Node-Local NVMe Cache]
        Cache --> Nodes
        Nodes -->|"async RAM to storage"| Ckpt[("Parallel FS / Object Store")]
        Ckpt --> Meta
    end

    subgraph Observability["Profiling & Registry"]
        Nodes --> Metrics["GPU Util & NCCL Profiler"]
        Ckpt --> Reg[Model Registry]
    end
```

**Recovery budget (512-GPU crash)**: node health agent detects GPU XID or NCCL timeout in *~30 s*, scheduler swaps in a warm spare node in *~60 s*, ranks reload latest 1 TB checkpoint at *~20 GB/s* in *~50 s*, and training resumes in **~2–3 minutes**.

### Key flow
```mermaid
sequenceDiagram
    actor E as ML engineer
    participant API as Job API + metadata
    participant S as Gang scheduler
    participant N as GPU nodes (64)
    participant C as Checkpoint storage
    E->>API: POST /v1/jobs (512 GPUs, git_sha, image_digest, dataset_version)
    API-->>E: 202 job_id
    API->>S: queue the job with its team quota and priority
    Note over S: place all 512 GPUs at once or none, under few leaf switches
    S->>N: start every rank
    loop every 15-30 min
        N->>API: checkpoint WRITING
        Note over N: copy GPU memory to host RAM (under 2 s), keep training
        N->>C: each rank writes its shard in the background
        N->>API: rank 0 writes the manifest, then COMMITTED, only after all ranks finish
    end
    opt a GPU or node fails
        N--xS: health agent reports it (~30 s)
        S->>N: cordon the node, add a warm spare, restart the whole gang (~60 s)
        N->>C: load the latest COMMITTED checkpoint (~50 s)
        Note over N,C: a half-written checkpoint is ignored
    end
```

**Say while drawing:** Gang scheduling prevents partial-allocation deadlocks across 64 nodes, and async two-stage checkpointing copies GPU memory to host RAM in under two seconds so training doesn't stall on storage I/O. When a GPU throws an XID error, the health agent swaps in a warm spare and every rank reloads the last atomically committed manifest.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Gang scheduling and preventing deadlocks
Distributed training runs synchronous collectives (`AllReduce`, `AllGather`) across every rank. If Job A holds 256 of the 512 GPUs it needs and Job B holds the other 256, neither can start its collective ring and both sit idle forever—a classic circular-wait deadlock.
- **All-or-nothing gang scheduling**: the scheduler (e.g., Kubernetes with Kueue/Volcano or Slurm) allocates all `N` GPUs as a single atomic unit (`PodGroup`) or none at all.
- **Topology-aware placement**: pack all 64 nodes of a 512-GPU job under the fewest possible InfiniBand/RoCE leaf switches so collective traffic stays off oversubscribed spine links.
- **Anti-starvation**: when a 512-GPU job reaches the head of the queue, place a **reservation** on freeing nodes so a steady stream of 1-GPU jobs cannot starve it forever, while allowing short jobs with bounded runtime to backfill gaps before the reservation window opens.

### Quotas, fair sharing, preemption and fragmentation
- **Hierarchical quotas**: each team receives a **guaranteed quota** plus permission to **borrow** unused cluster GPUs, allocated by weighted fair share across active teams.
- **Preemption**: jobs running on *borrowed* capacity or low-priority research tiers can be preempted when a team reclaims its guaranteed quota or a high-priority production run arrives. Send `SIGTERM` with a *2–5 min* grace window so the job writes a final checkpoint before exiting; enforce a minimum run window before re-preemption to avoid thrashing.
- **Fragmentation**: scattering 1-GPU research jobs across 64 different 8-GPU nodes leaves plenty of total free GPUs yet zero empty 8-GPU nodes for multi-node jobs. Prevent this by **bin-packing** small jobs tightly onto already-partial nodes (keeping full 8-GPU nodes clean for gang jobs), dedicating a small-job partition, and compacting preemptible 1-GPU pods when a large gang is waiting.

### Data, tensor, and pipeline parallelism
Pick the simplest parallelism that fits memory and maximizes goodput:
- **Data Parallelism (DP / DDP / FSDP-ZeRO)**: split the batch across GPUs. Standard DDP replicates model weights; FSDP/ZeRO shards weights, gradients, and optimizer states across GPUs to save memory. Start here whenever a single layer fits on one GPU.
- **Tensor Parallelism (TP)**: split individual matrix multiplies and attention heads across GPUs. Because every transformer layer needs high-bandwidth all-reduce synchronization, keep TP **inside a single 8-GPU node** over NVLink/NVSwitch.
- **Pipeline Parallelism (PP)**: assign groups of layers to different nodes and stream micro-batches through stages. Inter-node communication is only small point-to-point activation transfers, so use PP **across nodes** when a model is too big for one node, using interleaved micro-batch schedules to shrink pipeline bubbles.
- **3D Parallelism**: combine `TP` (intra-node) × `PP` (inter-node for huge models) × `DP/FSDP` (across replicas to scale batch size).

### Checkpoint interval: overhead vs. lost work
Checkpointing too often wastes GPU time on I/O; checkpointing too rarely loses hours of 512-GPU compute when a node fails every ~11 hours.
- **Young-Daly trade-off**: for synchronous write time `t_ckpt` and job `MTBF`, optimal interval `T* ≈ √(2 × t_ckpt × MTBF)` (here ~34 min for a 50 s synchronous write).
- **Async two-stage checkpointing**: copy state from GPU HBM into pinned host RAM in <2 s so training resumes immediately, then flush host RAM to parallel/object storage in the background (~50 s). That cuts training stall overhead below 1%, allowing *15–30 min* intervals so crashes lose minimal work.
- **Atomic commits & fast recovery**: each rank writes its own shard in parallel to a temp path, and rank 0 commits the manifest only after all ranks succeed. Keep a small pool of **warm spare nodes** pre-screened by GPU health checks so a failed node is swapped out automatically instead of failing the two-week run.

### Input pipeline and diagnosing low GPU utilization
When GPU utilization sits at 40%, do not guess—inspect a synchronized timeline trace (PyTorch Profiler + DCGM + NCCL telemetry) to separate the three main culprits:
1. **Input starvation**: GPUs wait for batches. Fix by storing data in large sequential shards (Parquet/WebDataset, never millions of tiny object reads), running multi-worker CPU prefetchers with pinned host memory, caching hot shards on node-local NVMe SSDs, and using deterministic shard-offset checkpointing so resumes pick up at the exact batch.
2. **Communication stalls**: GPUs wait in `AllReduce`. Fix by overlapping gradient all-reduce with backward compute, fixing topology placement across switches, and replacing straggler GPUs (thermal throttling or degraded IB links).
3. **Host/kernel overhead**: frequent CPU-GPU sync points (e.g., logging `.item()` every step) or tiny batch sizes. Fix by increasing micro-batch/gradient accumulation, fusing kernels, and logging asynchronously.

### Reproducibility: code, data, config and environment
Every run records an immutable manifest so any checkpoint can be recreated or audited months later:
- **Code**: exact Git commit SHA (reject dirty local trees for shared/production runs).
- **Environment**: immutable container image digest (`@sha256:...`), plus recorded CUDA, cuDNN, NCCL, and driver versions.
- **Data**: versioned dataset manifest hash and deterministic shard/shuffle seed saved in checkpoints.
- **Config**: full resolved hyperparameter YAML/JSON and RNG seeds.
- Note that strict bitwise GPU determinism can reduce throughput; keep **statistical reproducibility** as default and expose an opt-in deterministic mode for debugging and compliance audits.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Single GPU/node fails mid-run (XID error) | Health agent cordons bad node, swaps in a warm spare, and restarts gang from latest `COMMITTED` checkpoint |
| Silent straggler GPU slows all 512 GPUs | Per-rank step-time outlier detector isolates slow node, checkpoints, cordons node, and replaces it |
| Crash during checkpoint write | Uncommitted temp files ignored; job resumes cleanly from previous `COMMITTED` manifest |
| Storage throughput degrades | Async checkpoint backpressure skips non-critical intervals while local NVMe cache absorbs training reads |
| Scheduler / control plane outage | Running GPU jobs keep training undisturbed; new submissions queue until control plane recovers |
| Preempted job fails to exit in grace period | Hard kill after grace timeout; job resumes from its prior periodic checkpoint with bounded work lost |

---

## 6. Interview Checklist
- [ ] Gang scheduling explained with exact partial-allocation deadlock scenario
- [ ] Quotas, fair sharing, graceful preemption, and node bin-packing for fragmentation covered
- [ ] Clear criteria for Data vs. Tensor (intra-node) vs. Pipeline (inter-node) parallelism
- [ ] Checkpoint frequency derived quantitatively from failure rate and async write overhead
- [ ] Low GPU utilization debugged systematically (I/O vs. collective comms vs. host sync)
- [ ] End-to-end reproducibility pins code SHA, image digest, dataset snapshot, and config
