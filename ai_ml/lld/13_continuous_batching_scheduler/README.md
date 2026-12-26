# AI/ML Machine Coding: Continuous Batching LLM Scheduler (Paged KV-Cache)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Schedule incoming LLM inference requests with iteration-level **continuous batching**: finished requests exit the batch immediately on the exact iteration they emit EOS or reach `max_output_tokens`, and waiting requests join on the next iteration.
- Manage a bounded **paged KV-cache block pool** (`total_kv_blocks × block_size` tokens), allocating blocks lazily as sequences grow and reclaiming them immediately on completion or cancellation.
- Enforce `max_batch_size` and `max_tokens_per_step` (prefill + decode token budget per GPU forward pass).
- Handle memory pressure during decode via **preemption**: evict the newest/lowest-priority running sequence back to the waiting queue, freeing its KV blocks so older sequences make progress without memory deadlock.
- Support idempotent `submit()`, mid-flight `cancel()`, and safe external `StepExecutor` execution (timeout, decline, concurrent `step()` rejection, and `reconcile_step()` for `UNKNOWN` steps).

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during GPU step or callbacks**: `StepExecutor.run_step()` and completion listeners run strictly outside the scheduler lock.
- **Exact KV-block conservation**: `free_blocks + sum(allocated_blocks) == total_kv_blocks` holds after every completion, preemption, cancellation, decline, and reconciled timeout.
- **No memory deadlock**: when all free KV blocks are exhausted during decode, preempting a victim sequence guarantees progress as long as a single sequence fits within `total_kv_blocks`.
- **External call resilience**: tested for `StepExecutor` timeout -> `UNKNOWN` -> `reconcile_step()`, `StepExecutor` decline, idempotent `submit()` retries, and two concurrent `step()` calls (`StepInProgressError`).

---

## 3. Recommended Design Patterns
- **Scheduler + Resource Pool**: tracks paged KV block allocations alongside priority/FCFS waiting and running queues.
- **State Machine**: explicit `SeqState` (`WAITING`, `RUNNING`, `PREEMPTED`, `FINISHED`, `CANCELLED`, `FAILED`).
- **Command / Step Reconciliation**: tracks timed-out GPU steps (`unknown_steps()` / `reconcile_step()`) so no blocks are leaked and no tokens are lost.

---

## 4. What the Self-Check Must Prove
- Short sequence finishes early and frees its KV blocks while a longer sequence is still decoding, letting a waiting sequence immediately join the next iteration (core continuous batching win).
- KV-cache memory pressure triggers preemption of the victim sequence without deadlock, and the preempted sequence later resumes and completes cleanly.
- Exact KV-block conservation across completions, mid-step cancellations, and 30 concurrent submissions.
- External GPU `StepExecutor` checks: decline rolls back cleanly; timeout moves step to `UNKNOWN`, blocks concurrent `step()`, and resolves cleanly via `reconcile_step()` (both completed and aborted cases).
- Fault-isolated completion listener runs outside the lock without failing `step()`.
- A request preempted while building a batch is removed from that batch; `prompt + max_output - 1` must fit in one step's token budget so a preempted request can always resume.

---

## 5. Interviewer Follow-ups
1. **Why does iteration-level continuous batching achieve much higher GPU utilization than static request-level batching?**
   With a static batch, finished requests leave empty places until the longest one ends. Continuous batching fills each place at the next step, so the GPU does useful work.
2. **How does paged KV-cache (PagedAttention) reduce memory fragmentation compared to contiguous `max_seq_len` pre-allocation?**
   It uses small fixed-size blocks, given out when needed and stored anywhere. Each sequence wastes less than one block, instead of reserving memory for the longest possible answer.
3. **When KV memory fills up mid-decode, why preempt (recompute or swap to CPU RAM) rather than failing the request outright?**
   Failing throws away work the user is waiting for; preempting only delays it. Recomputing costs GPU time and swapping costs data transfer, so which is better depends on the length and the hardware.
4. **Why do production serving stacks sometimes disaggregate prefill and decode onto separate GPU pools?**
   Reading a prompt is heavy on compute, while generating is limited mostly by memory bandwidth and must stay smooth. A long prompt can pause everyone else's output. Separate pools scale on their own, but the KV cache must be moved between them. Splitting long prompts into chunks is a simpler option.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/13_continuous_batching_scheduler/solution.py
```
