# AI/ML Machine Coding: LLM Agent Tool Executor
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: The model decides what to do next, but you are responsible for what really happens.
- **Picture it**: A new trainee who may only make suggestions. You check each suggestion, do it yourself, and tell them the result. You also decide how long this may go on, and anything that costs money needs your signature.
- **Key idea**: A loop: ask the model, check the tool and its arguments, run it, and show the result to the model. Steps, tokens and time have hard limits. A failed tool is only another result, so the model can react to it. A tool that changes something gets an *idempotency key*, so repeating the same call does not repeat the action.
- **Why the simple way fails**: Run whatever the model asks for until it stops. A tool keeps failing and the model tries for ever, or it asks twice for the same refund of 42.00 and the customer gets 84.00.
- **Remember**: "The model proposes, and the code decides."

---

## 1. Functional Requirements (FR)
- Loop: ask the model, run the tool it requests, feed the result back, stop at a final answer.
- Tool registry with typed argument validation.
- Tools with side effects need approval through an injected callback.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Hard limits on steps, tokens and total time.
- A tool failure is returned to the model and does not crash the loop.
- Side-effecting tools carry an idempotency key.
- Every step is recorded in a trace.

---

## 3. Recommended Design Patterns
- Command: tool calls
- Registry / factory: tools
- State: run lifecycle
- Strategy: model is a protocol, with a scripted fake

---

## 4. What the Self-Check Must Prove
- Success with two tools.
- Unknown tool, bad arguments, and a raising tool are all recoverable.
- Step limit stops an endless loop.
- Denied approval means the tool never runs.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | Model and tool interfaces, scripted fake model | Ask: which tools change something? |
| 10–25 | The loop: ask, run, add the result | Stop at a final answer |
| 25–35 | Limits on steps, tokens and time | Check before *and* after each model call |
| 35–45 | Validate arguments, return errors to the model | `True` is not a number here |
| 45–60 | Approval and idempotency keys | No approver, or a broken one, means "no" |

| Operation | Cost | Why |
|---|---|---|
| One run | O(steps) model calls | The prompt grows each step, so total tokens grow faster than steps |
| A repeated side effect | O(1) | The saved result is returned |

---

## 6. Interviewer Follow-ups
1. **How do you resume a run after a crash?**
   Save every step and its result. On restart, reuse the finished results and continue. A side-effecting call that was in progress has an unknown result: check it, or repeat it with the same idempotency key.
2. **Which tool calls can run in parallel?**
   Reads that do not depend on each other. Not calls that need another call's result, and not two writes to the same thing.
3. **How do you limit damage from prompt injection in tool output?**
   Treat tool output as data, not instructions. Give the agent few permissions, check the user's rights in code, require approval for risky actions, and avoid combining private data, untrusted text and a way to send data out.
4. **How do you test an agent whose model is not deterministic?**
   Test the loop with a scripted fake model. Test the real model by running each task several times, checking the final state and not the exact words, and requiring a minimum success rate.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/05_agent_executor/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class AgentExecutor {
        +run(user_prompt, run_id) RunResult
        +get_run(run_id) Optional
    }
    class AgentModel {
        <<interface>>
        +next_step(messages, tools) ModelResponse
    }
    class ToolRegistry {
        +register(spec)
        +get(name) ToolSpec
        +list_tools() Tuple
        +validate_arguments(spec, raw_args) Dict
    }
    class ToolSpec {
        +str name
        +str description
        +bool has_side_effects
    }
    class IdempotencyStore {
        +begin(key) Tuple
        +finish(key, result)
    }
    class RunLimits {
        +int max_steps
        +int max_tokens
        +float max_duration_s
    }
    class RunResult {
        +str run_id
        +RunState state
        +str answer
        +int steps_taken
        +int tokens_used
    }
    AgentExecutor --> AgentModel
    AgentExecutor --> ToolRegistry
    AgentExecutor --> IdempotencyStore
    AgentExecutor --> RunLimits
    ToolRegistry "1" *-- "many" ToolSpec
    AgentExecutor ..> RunResult : returns
```

### Run lifecycle states
```mermaid
stateDiagram-v2
    [*] --> RUNNING: run()
    RUNNING --> COMPLETED: final_answer returned
    RUNNING --> LIMIT_EXCEEDED: a RunLimits value is reached
    RUNNING --> FAILED: model call raised
    COMPLETED --> [*]
    LIMIT_EXCEEDED --> [*]
    FAILED --> [*]
    note right of RUNNING: a failed tool stays RUNNING, the model sees the error
```

**Say while drawing:** `AgentExecutor` checks `RunLimits` before every `next_step()` and again after it, so no tool runs once a limit is passed. No lock is held during model or tool calls. A failed tool is shown to the model as a result, and only a failed model call ends the run as `FAILED`. Side-effecting tools pass through `IdempotencyStore` via `begin()` and `finish()`, so a repeated key replays the saved `ToolResult` instead of acting twice.

