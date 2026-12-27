# AI/ML Machine Coding: ML Pipeline DAG Runner
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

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
1. **Two workers pick up the same step. How do you prevent double execution?**
   Claim the step with a conditional update and a lease. If the first worker was only slow, a fencing token stops it from committing. Write output to a path for that attempt and publish it in one final step.
2. **What makes a step unsafe to cache?**
   Hidden inputs or effects: reading "the latest" table, the current time, unseeded randomness, or sending an email. The cache key must include everything that affects the output.
3. **How do you resume after the scheduler crashes?**
   Save every state change. After restart, skip finished steps, and for steps marked running check their lease: continue watching or run them again. Steps must be safe to repeat.
4. **How do you schedule steps that need GPUs?**
   Steps declare what they need, and the scheduler starts one only when it fits. A job on several GPUs needs all of them together, otherwise two half-started jobs can block each other. Prepare data on CPU machines first.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/07_ml_pipeline_dag/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class PipelineBuilder {
        +add_step(name, fn, deps, code_version, params, retry) PipelineBuilder
        +build() Pipeline
    }
    class Pipeline {
        +Mapping steps
        +Mapping children
        +Tuple topological_order
    }
    class StepSpec {
        +str name
        +Tuple deps
        +str code_version
        +RetryPolicy retry
    }
    class RetryPolicy {
        +int max_attempts
        +float backoff_s
        +float backoff_multiplier
    }
    class DAGRunner {
        +add_listener(listener)
        +run(pipeline) PipelineRunResult
    }
    class StepCache {
        <<interface>>
        +get(key) Optional
        +put(key, blob)
    }
    class InMemoryStepCache {
        +get(key) Optional
        +put(key, blob)
    }
    class PipelineRunResult {
        +Mapping results
        +Tuple execution_order
        +succeeded() bool
    }
    PipelineBuilder ..> Pipeline : builds
    Pipeline "1" *-- "many" StepSpec
    StepSpec --> RetryPolicy
    DAGRunner --> StepCache
    StepCache <|.. InMemoryStepCache
    DAGRunner ..> PipelineRunResult : returns
```

### Step execution states
```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> CACHED: StepCache hit
    PENDING --> RUNNING: deps ready and cache miss
    PENDING --> SKIPPED: upstream dep FAILED
    RUNNING --> SUCCEEDED: fn returned
    RUNNING --> FAILED: retries exhausted
    CACHED --> [*]
    SUCCEEDED --> [*]
    FAILED --> [*]
    SKIPPED --> [*]
```

**Say while drawing:** `PipelineBuilder.build()` validates cycles and missing dependencies up front before any step executes. At runtime `DAGRunner` hashes each step's `code_version`, `params`, and parent outputs to query `StepCache`, runs independent steps concurrently outside its state lock, and marks downstream dependents `SKIPPED` if a parent ends `FAILED`.

