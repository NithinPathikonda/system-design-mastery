# AI/ML Machine Coding: ML Pipeline DAG Runner
**Difficulty**: `Hard` | **Language**: `Python 3.10+` (standard library only)

---

## 1. Functional Requirements (FR)
- Define steps with dependencies, and run independent steps in parallel.
- Retry with backoff, configured per step.
- Cache step output by hash of code version, parameters and inputs.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Cycles and missing dependencies are rejected before anything runs.
- If a step fails, its descendants are skipped and unrelated branches finish.
- A re-run only executes what changed.
- Bounded parallelism.

---

## 3. Recommended Design Patterns
- Builder: pipeline definition
- Template method or strategy: step execution
- Observer: run events

---

## 4. What the Self-Check Must Prove
- Order respects dependencies, and independent steps really overlap.
- Cycle detection.
- Failure isolation.
- Second run is fully cached; changing one parameter re-runs only that step and its descendants.

---

## 5. Interviewer Follow-ups
1. Two workers pick up the same step. How do you prevent double execution?
2. What makes a step unsafe to cache?
3. How do you resume after the scheduler crashes?
4. How do you schedule steps that need GPUs?

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/07_ml_pipeline_dag/solution.py
```
