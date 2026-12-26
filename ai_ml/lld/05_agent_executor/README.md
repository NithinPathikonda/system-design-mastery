# AI/ML Machine Coding: LLM Agent Tool Executor
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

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

## 5. Interviewer Follow-ups
1. **How do you resume a run after a crash?**
   Save every step and its result. On restart, reuse the finished results and continue. A side-effecting call that was in progress has an unknown result: check it, or repeat it with the same idempotency key.
2. **Which tool calls can run in parallel?**
   Reads that do not depend on each other. Not calls that need another call's result, and not two writes to the same thing.
3. **How do you limit damage from prompt injection in tool output?**
   Treat tool output as data, not instructions. Give the agent few permissions, check the user's rights in code, require approval for risky actions, and avoid combining private data, untrusted text and a way to send data out.
4. **How do you test an agent whose model is not deterministic?**
   Test the loop with a scripted fake model. Test the real model by running each task several times, checking the final state and not the exact words, and requiring a minimum success rate.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/05_agent_executor/solution.py
```
