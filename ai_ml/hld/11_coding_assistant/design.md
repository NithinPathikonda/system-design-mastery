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
