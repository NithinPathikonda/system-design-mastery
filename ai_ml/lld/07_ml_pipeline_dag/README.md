# AI/ML Machine Coding: ML Pipeline DAG Runner
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: Running steps in the right order, at the same time where possible, and not doing finished work again.
- **Picture it**: Getting dressed. Socks come before shoes, but the shirt can go on at any time. If you cannot find your shoes, you still put on the shirt.
- **Key idea**: The steps form a graph without circles, a *DAG*. A step is ready when everything it depends on is done, and all ready steps can run together. Its result is stored under a hash of its code, its parameters and its inputs. If none of these changed, the stored result is used.
- **Why the simple way fails**: Run all steps one after another, every time. With ten steps of *10 minutes*, changing only the last one costs 100 minutes again. With stored results it costs about 10.
- **Remember**: "Ready means all parents are done, and the cache key contains everything that can change the result."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `StepSpec` and the builder | Ask: may steps run at the same time, and how many? |
| 10–25 | Sort the steps and find a cycle | Kahn's algorithm. Nothing runs before this passes |
| 25–40 | Run ready steps in a pool | A step is ready when all its parents are done |
| 40–50 | Failures: skip what depends on it | Other branches go on |
| 50–60 | Cache key and the "one parameter changed" test | Code, parameters and inputs all belong in the key |

| Operation | Cost | Why |
|---|---|---|
| Check the graph | O((V + E) log V) | `V` steps and `E` dependencies. Without sorting names for a fixed order it is O(V + E) |
| A fully cached run | Hashing and loading the data, plus scheduling | No step runs. Each `wait()` sorts all waiting steps, so a very wide graph costs up to O(V² log V) |

---

## 6. Interviewer Follow-ups
1. **Two workers pick up the same step. How do you prevent double execution?**
   Claim the step with a conditional update and a lease. If the first worker was only slow, a fencing token stops it from committing. Write output to a path for that attempt and publish it in one final step.
2. **What makes a step unsafe to cache?**
   Hidden inputs or effects: reading "the latest" table, the current time, unseeded randomness, or sending an email. The cache key must include everything that affects the output.
3. **How do you resume after the scheduler crashes?**
   Save every state change. After restart, skip finished steps, and for steps marked running check their lease: continue watching or run them again. Steps must be safe to repeat.
4. **How do you schedule steps that need GPUs?**
   Steps declare what they need, and the scheduler starts one only when it fits. A job on several GPUs needs all of them together, otherwise two half-started jobs can block each other. Prepare data on CPU machines first.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/07_ml_pipeline_dag/solution.py
```

---

## 8. Diagrams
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
        +bool succeeded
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
    [*] --> CACHED: deps done, StepCache hit
    [*] --> RUNNING: deps done, cache miss
    [*] --> SKIPPED: an upstream step FAILED
    RUNNING --> SUCCEEDED: fn returned, output cached
    RUNNING --> FAILED: every retry failed
    CACHED --> [*]
    SUCCEEDED --> [*]
    FAILED --> [*]
    SKIPPED --> [*]
```

**Say while drawing:** `PipelineBuilder.build()` validates cycles and missing dependencies up front before any step executes. At runtime `DAGRunner` hashes each step's `code_version`, `params`, and parent outputs to query `StepCache`, runs independent steps at the same time with no lock held, and marks downstream dependents `SKIPPED` if a parent ends `FAILED`.

