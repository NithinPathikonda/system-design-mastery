# AI/ML Machine Coding: Dynamic Batching Inference Server
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Callers submit single inputs and get a future.
- Run a batch when it is full or when the oldest request has waited `max_wait`.
- Support request timeouts and cancellation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Bounded queue: reject early rather than time out late.
- One bad input must not fail the others in its batch.
- Shutdown finishes accepted work and refuses new work.

---

## 3. Recommended Design Patterns
- Producer-consumer with a condition variable
- Future / promise
- Strategy: the model is an injected callable

---

## 4. What the Self-Check Must Prove
- Concurrent callers get their own result, in far fewer model calls.
- A lone request is still answered.
- Poison input, full queue, expiry, cancel and shutdown.

---

## 5. Interviewer Follow-ups
1. **How do you choose `max_wait` from a latency target?**
   Take the latency target, subtract the model time for a full batch and other overhead, and use only part of what is left. Then measure p99. With little traffic, most requests pay the full wait, so keep it small.
2. **Bisecting re-runs good inputs. When is that not acceptable?**
   When running an input twice has side effects or costs too much, for example when the GPU is already overloaded. Then validate inputs before batching and fail the batch.
3. **Input lengths vary widely. How do you reduce padding waste?**
   Group requests of similar length, and limit a batch by total tokens and not only by number of requests.
4. **Why does an LLM need continuous batching instead?**
   Each answer has a different length. A fixed batch waits for the longest one. Continuous batching removes finished requests and adds new ones after every step.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/02_inference_batcher/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class DynamicBatcher {
        +submit(payload, timeout_s) Future
        +close()
    }
    class BatchConfig {
        +int max_batch_size
        +float max_wait_s
        +int max_queue_size
    }
    class _Request {
        +In payload
        +float enqueued_at
        +float expires_at
        +Future future
    }
    DynamicBatcher --> BatchConfig
    DynamicBatcher "1" *-- "many" _Request : bounded queue
```

### Submitting and executing a batch
```mermaid
sequenceDiagram
    actor C as Caller
    participant B as DynamicBatcher
    participant W as Worker thread
    participant M as Batch model
    C->>B: submit(payload, timeout_s)
    Note over B: Acquire Condition; reject if closed or queue full; append _Request and notify
    B-->>C: Future
    W->>B: _next_batch()
    Note over B: Wait until max_batch_size reached or max_wait_s elapsed; drop expired items with RequestExpiredError; release Condition
    W->>M: Run model outside lock
    alt Model returns matching list
        M-->>W: outputs
        W-->>C: Resolve each Future independently
    else Wrong output count or model raises
        M--xW: Error or length mismatch
        W--xC: Fail every Future in batch with exception or ModelContractError
    end
```

**Say while drawing:** Callers block only on their own `Future`, while the worker holds the `Condition` just long enough to pull a batch and drop expired items. The model always runs outside the lock so new requests keep queuing during inference, and a mismatched output length fails the whole batch cleanly instead of silently misassigning answers.

