# System Design: AI Coding Assistant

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
    participant IDE as Editor Plugin
    participant GW as Gateway (Auth & Quota)
    participant Cache as Completion Cache
    participant Small as Fast Completion Model
    participant Chat as Chat & Tenant Repo Index

    Note over IDE: Debounce typing pause; filter secrets & ignored files; pack FIM context
    IDE->>GW: POST /v1/completions (prefix, suffix, snippets, request_id)
    GW->>Cache: Check recent completion cache
    alt Cache hit
        Cache-->>IDE: Instant inline suggestion
    else Cache miss
        GW->>Small: Stream FIM completion (prefix-cached; stop at block end)
        alt Developer keeps typing
            IDE->>GW: DELETE /v1/completions/{request_id} (cancel GPU work)
        else Model slow (> P95 budget)
            Small--xIDE: Timeout -> show nothing (never block typing)
        else Completion ready
            Small-->>IDE: Stream suggestion (async POST /v1/feedback shown/accepted)
        end
    end
    opt Repository chat turn
        IDE->>Chat: Query tenant-isolated repo index (prefer open files if stale) -> larger model
        Chat-->>IDE: Stream grounded chat answer (repo text treated as untrusted)
    end
```

**Say while drawing:** "Inline completion and repository chat take completely separate paths: completion debounces keystrokes, cancels stale requests the instant the developer types again, and uses a small fill-in-the-middle model with a strict latency cap so it never blocks typing. Chat uses a tenant-isolated repo index and falls back to open editor files when the index lags."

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
