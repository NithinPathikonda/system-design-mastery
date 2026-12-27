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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `submit()` that returns a future | Ask: what is the latency target, and how large can a batch be? |
| 10–30 | One worker: wait for "full" or "too old" | The clock starts with the oldest request |
| 30–40 | Limited queue, expiry, cancel | Refuse early instead of answering too late |
| 40–50 | Split the batch after an error | Only the bad request fails |
| 50–60 | Close, and a test with 200 callers | Count the model calls: they must be far fewer than 200 |

| Operation | Cost | Why |
|---|---|---|
| Submit | O(1) | Add to a queue and wake the worker |
| One bad input in a batch of `b` | O(log b) extra levels | Up to about `2 × log₂ b` extra model calls |

---

## 6. Interviewer Follow-ups
1. **How do you choose `max_wait` from a latency target?**
   Take the latency target, subtract the model time for a full batch and other overhead, and use only part of what is left. Then measure p99. With little traffic, most requests pay the full wait, so keep it small.
2. **Bisecting re-runs good inputs. When is that not acceptable?**
   When running an input twice has side effects or costs too much, for example when the GPU is already overloaded. Then validate inputs before batching and fail the batch.
3. **Input lengths vary widely. How do you reduce padding waste?**
   Group requests of similar length, and limit a batch by total tokens and not only by number of requests.
4. **Why does an LLM need continuous batching instead?**
   Each answer has a different length. A fixed batch waits for the longest one. Continuous batching removes finished requests and adds new ones after every step.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/02_inference_batcher/solution.py
```

---

## 8. Diagrams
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
        +Optional expires_at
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
    alt closed or queue full
        B--xC: ServerClosedError or QueueFullError
    else accepted
        Note over B: append _Request under the Condition and notify
        B-->>C: Future
    end
    W->>B: _next_batch()
    Note over B: wait for max_batch_size, or max_wait_s after the oldest request arrived
    B-->>W: batch, lock released
    Note over W: skip cancelled requests, fail expired ones with RequestExpiredError
    W->>M: run the model outside the lock
    alt one output per input
        M-->>W: outputs
        W-->>C: set each Future
    else wrong number of outputs
        M-->>W: too few or too many
        W--xC: ModelContractError for the whole batch
    else model raises
        M--xW: error
        Note over W: split the batch in half and run each half again
        W--xC: only the bad request gets the error
    end
```

**Say while drawing:** Callers block only on their own `Future`, while the worker holds the `Condition` just long enough to pull a batch. Expired items are dropped after that, before the model runs. The model always runs outside the lock so new requests keep queuing during inference, and if the model raises, the batch is split in half until only the bad request fails. A wrong number of outputs fails the whole batch, because nobody can tell which answer belongs to whom.

