# AI/ML Machine Coding: Continuous Batching LLM Scheduler (Paged KV-Cache)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: packing GPU decode steps tightly with paged KV-cache blocks while preempting cleanly when memory fills and handling GPU step timeouts without leaking blocks.
- **Picture it**: a city bus. At every stop some people get off and new people take the free seats at once; the bus does not wait until everyone has finished their trip. If it gets too full, the least urgent rider steps off and goes to the front of the queue for the next bus.
- **Key idea**: schedule at *iteration level* with fixed-size *paged KV blocks*, preempt lowest-priority running requests back to the front of `_waiting` when blocks run out, and run `StepExecutor.run_step()` outside the lock with explicit timeout reconciliation.
- **Why the simple way fails**: static batching 8 requests where 7 finish in 20 tokens and 1 takes 500 leaves 7 of 8 GPU slots idle for 480 steps, and pre-allocating max length wastes most KV memory.
- **Remember**: "Admit and evict requests at every token step, allocate KV memory in fixed blocks, and keep `free + allocated == total` across preemption and timeouts."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `SeqState`, `_SeqRecord`, paged KV block math (`ceil(tokens / block_size)`), `StepExecutor` | Ask: when KV memory runs out mid-decode, should we fail or preempt lowest-priority work? |
| 10–25 | `submit()` upfront capacity checks, `cancel()`, and single-flight `step()` admission | Validate `prompt + max_output` fits in total blocks and `prompt + max_output - 1` fits in one step |
| 25–40 | `_preempt_victim_locked()` freeing blocks and re-queuing preempted work at the front | Remove a preempted sequence from `scheduled` if it was already picked for this step |
| 40–50 | Lock-free `run_step()`, `_commit_step()`, `_rollback_step_locked()`, `reconcile_step()` | On GPU timeout, keep blocks held in `_unknown_step` and reject new steps until reconciled |
| 50–60 | Fault-isolated completion listeners, `verify_kv_invariant()`, preemption and timeout tests | Assert `free + sum(allocated) == total` after every preemption, decline, and timeout |

| Operation | Cost | Why |
|---|---|---|
| `submit()` | O(1) | Validates token/block bounds and appends to `_waiting` under lock |
| `cancel()` | O(W + R) | Linear membership check and `list.remove()` on `_waiting` (`W`) and `_running` (`R`) |
| `step()` | O(W log W + R × (R + W) + F × listeners) + GPU I/O | Sorts `W` waiting requests by preemption/priority/arrival; each preemption scans `R` and calls `_waiting.insert(0, ...)`; commit removes finished items from `_running` and notifies `L` listeners for `F` completed sequences |
| `reconcile_step()` | O(B × (R + W)) or O(B × R + F × listeners) | Rolls back `B` step items to `_waiting` or commits them and notifies listeners |
| `verify_kv_invariant()` | O(S) | Scans all `S` ever-submitted sequences in `_seqs` |
| Memory | O(S × avg_generated + idempotency_keys) | `_seqs` and `_idem` keep completed records in memory |

---

## 6. Interviewer Follow-ups
1. **Why does iteration-level continuous batching achieve much higher GPU utilization than static request-level batching?**
   With a static batch, finished requests leave empty places until the longest one ends. Continuous batching fills each place at the next step, so the GPU does useful work.
2. **How does paged KV-cache (PagedAttention) reduce memory fragmentation compared to contiguous `max_seq_len` pre-allocation?**
   It uses small fixed-size blocks, given out when needed and stored anywhere. Each sequence wastes less than one block, instead of reserving memory for the longest possible answer.
3. **When KV memory fills up mid-decode, why preempt (recompute or swap to CPU RAM) rather than failing the request outright?**
   Failing throws away work the user is waiting for; preempting only delays it. Recomputing costs GPU time and swapping costs data transfer, so which is better depends on the length and the hardware.
4. **Why do production serving stacks sometimes disaggregate prefill and decode onto separate GPU pools?**
   Reading a prompt is heavy on compute, while generating is limited mostly by memory bandwidth and must stay smooth. A long prompt can pause everyone else's output. Separate pools scale on their own, but the KV cache must be moved between them. Splitting long prompts into chunks is a simpler option.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/13_continuous_batching_scheduler/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ContinuousBatchingScheduler {
        +submit(prompt_tokens, max_output_tokens, priority, idempotency_key) SequenceSnapshot
        +cancel(request_id) SequenceSnapshot
        +step() StepSummary
        +reconcile_step(step_id, completed_response) Optional
        +free_kv_blocks() int
        +verify_kv_invariant() bool
        +add_completion_listener(listener)
    }
    class _SeqRecord {
        +str request_id
        +int prompt_tokens
        +int max_output_tokens
        +int priority
        +SeqState state
        +int allocated_blocks
        +int preemptions
        +snapshot() SequenceSnapshot
    }
    class _InFlightStep {
        +str step_id
        +tuple items
        +tuple preempted_ids
    }
    class StepExecutor {
        <<interface>>
        +run_step(step_id, batch) StepResponse
    }
    class ScheduledItem {
        +str request_id
        +bool is_prefill
        +int tokens_this_step
        +int generated_so_far
    }
    class StepSummary {
        +str step_id
        +tuple scheduled_ids
        +tuple finished_ids
        +tuple preempted_ids
        +int free_kv_blocks
    }
    ContinuousBatchingScheduler "1" *-- "many" _SeqRecord
    ContinuousBatchingScheduler "1" o-- "0..1" _InFlightStep
    ContinuousBatchingScheduler --> StepExecutor
    StepExecutor ..> ScheduledItem : executes
    ContinuousBatchingScheduler ..> StepSummary : returns
```

### Sequence lifecycle states
```mermaid
stateDiagram-v2
    [*] --> WAITING: submit()
    WAITING --> RUNNING: admitted in step()
    RUNNING --> PREEMPTED: its KV blocks are needed by another sequence
    PREEMPTED --> RUNNING: admitted again, prefill from the start
    RUNNING --> WAITING: its first step was declined
    RUNNING --> FINISHED: eos or max_output_tokens
    RUNNING --> FAILED: no output for this sequence
    WAITING --> CANCELLED: cancel()
    PREEMPTED --> CANCELLED: cancel()
    RUNNING --> CANCELLED: cancel(), after any step in flight
    FINISHED --> [*]
    CANCELLED --> [*]
    FAILED --> [*]
```

**Say while drawing:** `ContinuousBatchingScheduler` keeps `verify_kv_invariant()` true at every step: it grows running sequences first, takes blocks from the lowest-priority one if the pool is empty, then admits waiting requests. It releases the lock before `StepExecutor.run_step()`. If an executor step times out, blocks stay allocated and the `_InFlightStep` is kept, so no new step can start, until `reconcile_step()` commits outputs or rolls back cleanly.

