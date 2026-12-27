# System Design: AI Coding Assistant

## The idea
- **Hard part**: returning helpful inline code suggestions in under 500 ms across 35,000 peak requests/s without blocking typing or leaking private repository code.
- **Picture it**: a workshop apprentice watching you build a chair. They wait for a brief pause before handing you the next screw, pull their hand back the instant you grab another tool, and pick from the nearby toolbox—while a master builder handles big blueprint questions.
- **Key idea**: *split fast completion from repository chat*. Debounce keystrokes, cancel stale calls on new typing, send budgeted cursor/open-file context to a small fill-in-the-middle model with prefix caching, and keep chat on a larger model over a tenant-isolated repo index.
- **Why the simple way fails**: firing on every keystroke (*5×* more calls = 175,000/s peak) wastes GPUs on typed-past guesses. Sending *20,000* input tokens instead of *2,000* jumps daily input 10×—from 2 trillion to 20 trillion tokens/day—blowing 500 ms.
- **Remember**: "Separate fast debounced fill-in-the-middle completion from tenant-isolated repo chat, cancel stale requests, and never block typing."

---

## 1. Requirements & Scope
- **Functional**: inline completion while typing; chat about the repository; respect ignored files.
- **Non-functional**: completion P95 < 500 ms; customer code not used for training unless agreed; tenants isolated.
- **Out of scope**: agents that run commands ([agent platform](../04_agent_platform/design.md)).

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Completions | *5M developers × 200 requests/day* | 1B/day, ~12,000/s avg, ~35,000/s peak |
| Input tokens | 1B × *2,000* | 2 trillion/day |
| Output tokens at peak | 35,000 × *50* | ~1.75M/s |

**Reading the numbers**: input dominates, so reusing cached prompt prefixes and sending less context matter most. Small fast models suit completion; larger ones suit chat.

---

## 3. API Contracts & Data Schema
- `POST /v1/completions` `{prefix, suffix, language, snippets, request_id}` → stream
- `DELETE /v1/completions/{request_id}` (cancel)
- `POST /v1/feedback` `{request_id, shown, accepted}`

```text
repo index: tenant_id, repo_id, path, chunk, content_hash, embedding
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    IDE[Editor plugin: debounce, gather context] --> GW[Gateway: auth, quota]
    GW --> Cache[(Recent completion cache)]
    GW --> Small[Fast completion model]
    IDE -->|chat| Chat[Chat service]
    Chat --> Idx[(Repository index per tenant)]
    Chat --> Big[Larger model]
    GW --> Metrics[(Acceptance metrics)]
```

### Key flow
```mermaid
sequenceDiagram
    participant IDE as Editor plugin
    participant GW as Gateway (auth, quota)
    participant C as Completion cache
    participant S as Fast completion model
    participant Chat as Chat service + repo index
    Note over IDE: wait for a typing pause, skip ignored files, filter secrets
    IDE->>GW: POST /v1/completions (prefix, suffix, snippets, request_id)
    GW->>C: look up
    alt cache hit
        C-->>GW: completion
        GW-->>IDE: show it
    else miss
        GW->>S: fill in the middle
        alt completion is ready
            S-->>GW: tokens, stop at the end of the block
            GW-->>IDE: stream the suggestion
        else developer keeps typing
            IDE->>GW: DELETE /v1/completions/{request_id}
            GW->>S: cancel the GPU work
        else model is too slow
            S--xGW: timeout
            Note over IDE: show nothing, never block typing
        end
    end
    opt repository question
        IDE->>Chat: question
        Note over Chat: search only this tenant's index, treat repo text as untrusted
        Chat-->>IDE: answer from the larger model
    end
```

**Say while drawing:** Inline completion and repository chat take completely separate paths: completion debounces keystrokes, cancels stale requests the instant the developer types again, and uses a small fill-in-the-middle model with a strict latency cap so it never blocks typing. Chat uses a tenant-isolated repo index and falls back to open editor files when the index lags.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Choosing context
The model cannot take the whole repository. Send code before and after the cursor, open and recently edited files, imported definitions, and similar snippets, ranked and cut to a token budget. Code after the cursor needs a model trained for **fill-in-the-middle**.

### Latency
Wait for a short pause in typing before asking, cancel the old request when the user types on, serve from a nearby region, cache the prompt prefix, and stop at a sensible end such as the end of a block. **Speculative decoding** (a small model drafts, the large one checks) can speed output.

### Repository index
Split by function or class, embed, and update only files whose hash changed. Keep it per tenant and enforce access at query time. Delete it when the repository or licence goes.

### Privacy and safety
Do not store prompts by default, filter secrets before sending, and treat repository text as untrusted for chat: a comment can contain instructions.

### Measuring
Acceptance rate is easy to game with tiny suggestions. Also measure how much accepted code **remains** later, latency, and correctness on coding tasks with tests.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Model slow | Show nothing; never block typing |
| Index stale | Prefer open files from the editor |
| Request flood | Per-user quota and cancellation |
| Bad model release | Canary, compare acceptance and latency, roll back |

---

## 6. Interview Checklist
- [ ] Separate paths for completion and chat
- [ ] Context selection within a budget
- [ ] Debounce and cancel
- [ ] Tenant isolation and privacy
- [ ] Better metric than raw acceptance
