# AI/ML Machine Coding: Dynamic Batching Inference Server
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.10+` (standard library only)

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
1. How do you choose `max_wait` from a latency target?
2. Bisecting re-runs good inputs. When is that not acceptable?
3. Input lengths vary widely. How do you reduce padding waste?
4. Why does an LLM need continuous batching instead?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/02_inference_batcher/solution.py
```
