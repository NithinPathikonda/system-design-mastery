# System Design: LLM Chat Assistant

## The idea
- **Hard part**: streaming multi-turn answers across 28,000 open connections without losing replies on disconnects, duplicating retries, or wasting GPUs.
- **Picture it**: a deli counter with numbered slips and a pickup shelf. Your slip is logged once so retries never cook twice; finished pieces land on your shelf so you can resume after stepping away, or cancel to stop cooking at once.
- **Key idea**: *decoupled buffered streaming* with *idempotent turns*. Save the user message and `generations` row (`UNIQUE (conversation_id, client_msg_id)`) in one transaction, put fixed instructions first for prefix caching, stream checked chunks via a buffer, and route to smaller models under load.
- **Why the simple way fails**: tying GPU work to the socket drops replies across 28,000 streams or triggers duplicate retries that overload ~900 GPUs (1.75M output tokens/s). Sending the whole history, *20,000* tokens instead of 2,000, raises daily input from 200B to 2T.
- **Remember**: "Log turns idempotently, stream via a reconnectable buffer, keep prefixes stable, and cancel GPU work on stop."

---

## 1. Requirements & Scope
- **Functional**: multi-turn chat; streamed answers; stop and regenerate; saved history; file attachments as text.
- **Non-functional**: first token P95 < 1.5 s; no saved message lost; 99.9% availability; abusive use limited.
- **Out of scope**: tools that take actions ([agent platform](../04_agent_platform/design.md)), training.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Messages | *10M daily users × 10* | 100M/day, ~1,200/s avg, ~3,500/s peak |
| Tokens | *2,000 in, 500 out* per message | 200B in, 50B out per day |
| Output rate at peak | 3,500 × 500 | ~1.75M tokens/s |
| GPUs for output | 1.75M ÷ *2,000 tokens/s per GPU* | ~900, before prefill and spare capacity |
| Open streams | 3,500/s × *8 s* | ~28,000 |
| History | 100M × 2 messages × *2 KB* | ~400 GB/day |

**Reading the numbers**: GPUs dominate the cost. Throughput per GPU depends heavily on model and hardware, so measure it; do not trust an assumed figure for buying.

---

## 3. API Contracts & Data Schema
- `POST /v1/conversations/{id}/messages` `{content, client_msg_id}` → SSE stream
- `POST /v1/generations/{id}/stop`
- `GET /v1/conversations/{id}/messages?before=...`

```sql
conversations(conversation_id PK, user_id, title, created_at)
messages(conversation_id, seq, role, content, model_version, token_count, status,
         PRIMARY KEY (conversation_id, seq))
generations(generation_id PK, conversation_id, client_msg_id, user_seq, assistant_seq,
            status, UNIQUE (conversation_id, client_msg_id))   -- one per user turn
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[User] --> API[Chat API: auth, limits]
    API --> H[(History)]
    API --> Ctx[Context builder]
    Ctx --> SafeIn[Input safety check]
    SafeIn --> R[Model router]
    R --> S1[Small model pool]
    R --> S2[Large model pool]
    S1 --> SafeOut[Output safety check]
    S2 --> SafeOut
    SafeOut -->|SSE| U
    SafeOut --> H
```

### Key flow
```mermaid
sequenceDiagram
    actor U as User
    participant API as Chat API
    participant H as History DB
    participant S as Input / output safety
    participant P as Model pool
    U->>API: POST /v1/conversations/{id}/messages (client_msg_id)
    API->>H: one transaction: user message + generation row
    alt same client_msg_id again
        H-->>API: existing generation_id
        API-->>U: attach to its buffer from the last position
    else new turn
        H-->>API: generation_id
        API->>S: context: instructions first, summary, recent turns
        alt safety service down (public users)
            S--xAPI: no answer
            API-->>U: refuse (fail closed)
        else input is safe
            S->>P: route to the small or large model
            loop small chunks
                P->>S: tokens
                S-->>U: checked tokens over SSE, also kept in the buffer
            end
            opt GPU server dies mid-answer
                P--xAPI: server lost
                API->>P: retry on another server
                API-->>U: replace the partial text
            end
            API->>H: save the answer: complete, stopped or failed
        end
    end
```

**Say while drawing:** Inserting the user message and `generations` row with a unique `(conversation_id, client_msg_id)` in one transaction guarantees retries attach to the existing stream instead of generating a second answer. Decoupling generation into a short-lived buffer lets clients reconnect seamlessly, while `/stop` cancels GPU work immediately.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Fitting the context window
Keep the system instructions and the latest turns, then add a running summary of older ones, then retrieved earlier messages if needed. Count tokens before sending and reserve room for the answer. Keep the unchanging part first, so a serving system can reuse its cached prefix.

### Streaming that survives disconnects
Run generation independently of the connection. Append tokens to a short-lived buffer keyed by generation id; a client that reconnects resumes from its last position. Save the final message with a status of `complete`, `stopped` or `failed`. Stop frees GPU work at once.

### Retries without duplicate answers
`generations` is unique on `(conversation_id, client_msg_id)`. The user message and the generation are inserted in one transaction, so a resend finds the existing `generation_id` and attaches to it instead of starting another.

### Capacity and fairness
Batch requests continuously. Give each user a token budget and a limit on concurrent generations. Under overload: queue briefly, shorten maximum output, route to a smaller model, then refuse clearly.

### Safety
Check input and output. Streaming shows text before the whole answer is checked, so check in small chunks and be able to retract, or delay the stream a little. Treat attached files as untrusted.

### Failure modes
| Failure | Response |
| :--- | :--- |
| GPU server dies mid-answer | Mark failed; retry on another and tell the client to replace the partial text |
| History store down | Refuse new messages rather than lose them |
| Safety service down | Fail closed for public users |
| Model release is worse | Canary by user, evaluate, roll back the pointer |

---

## 6. Interview Checklist
- [ ] Token and GPU estimate with stated assumptions
- [ ] Context window strategy
- [ ] Stop, reconnect and retry handled
- [ ] Per-user budgets and overload plan
- [ ] Safety with streaming discussed
