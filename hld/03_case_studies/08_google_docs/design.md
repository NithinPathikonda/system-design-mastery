# System Design: Collaborative Editor (Google Docs style)

## The idea
- **Hard part**: letting people type at the same moment without waiting, and still ending with the same text everywhere.
- **Picture it**: one secretary who holds the master copy, with several people phoning in changes. You say "delete word 3", but somebody else has just added a word before it. The secretary knows that you had not heard about it yet, and deletes word 4.
- **Key idea**: one owner per document puts all operations in one order and adjusts each one against those its author had not seen (*operational transformation*). The alternative, a *CRDT*, gives every character a lasting id.
- **Why the simple way fails**: start with `abc`. Alice inserts `X` at position 1 and Bob deletes position 2 (`c`). If Alice's edit is applied first, Bob's removes `b` and leaves `aXc`. If Bob's is applied first, the result is `aXb`. Two people now see two different documents.
- **Remember**: "One owner puts the edits in order and adjusts each one for what its author had not seen yet."

---

## 1. Requirements & Scope
- **Functional**: several people edit one document at the same time; see each other's cursors; history and restore; comments; sharing permissions; offline editing.
- **Non-functional**: your own typing appears instantly; others see it in *< 200 ms* in the same region; everyone ends with the **same** document; no confirmed edit is lost.
- **Out of scope**: rich layout engine, export formats.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Busy document | *50 editors × 2 batched operations/s* | 100 ops/s in, up to ~5,000 messages/s out |
| Whole service | *1M active editors × 2 ops/s* | 2M ops/s |
| Operation log | 2M ops/s × *100 B* | ~200 MB/s at that peak |
| Open connections | 1M ÷ *100,000 per server* | ~10+ gateway servers |

**Reading the numbers**: one document is small work, so give each document to a single owner. The total is large, so spread documents over many owners.

---

## 3. API Contracts & Data Schema
- `GET /v1/documents/{id}` → latest snapshot and its version
- WebSocket: `join {doc_id, since_version}`, `op {base_version, client_op_id, changes}`, `ack {version}`, `cursor {position}`

```sql
documents(doc_id PK, owner_id, latest_version, snapshot_key)
ops(doc_id, version, user_id, client_op_id, changes, created_at,
    PRIMARY KEY (doc_id, version),
    UNIQUE (doc_id, user_id, client_op_id))   -- a resent edit is applied once
permissions(doc_id, principal_id, role)
snapshots(doc_id, version, object_key)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    A[Editor A] -->|WebSocket| GW[Gateways]
    B[Editor B] -->|WebSocket| GW
    GW --> S[Document server: one owner per document]
    S --> Log[(Operation log)]
    S --> Snap[Snapshot worker] --> Obj[(Snapshots)]
    S -.->|cursors, not stored| GW
    GW --> Auth[(Permissions)]
```

### Key flow
```mermaid
sequenceDiagram
    actor A as Editor A
    participant S as Document server (owner)
    participant Log as Operation log
    actor B as Editor B
    A->>S: op (base_version=10, client_op_id, changes)
    Note over S: check write permission
    Note over S: latest is 11, so transform the op against version 11
    S->>Log: append as version 12, before any ack
    alt owner crashes or the write fails
        Log--xS: error / no answer
        Note over A,S: no ack: reconnect, a new owner replays the log, A resends the same client_op_id
    else client_op_id is already in the log
        Log-->>S: version it already has
        S-->>A: ack (original version)
    else appended
        Log-->>S: saved
        S-->>A: ack (version 12)
        S->>B: broadcast op version 12
        Note over B: transform it against own unconfirmed edits, then apply
    end
```

**Say while drawing:** One owner per document gives every edit a single order. It writes to the log before acknowledging, and the unique `client_op_id` makes a resend after a crash return the original version instead of applying the edit twice.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Why edits conflict
Text is `abc`. Alice inserts `X` at position 1 while Bob deletes position 2 (`c`). Applied naively in different orders, copies differ or the wrong letter disappears.

### OT or CRDT
| | Operational transformation (OT) | CRDT |
| :--- | :--- | :--- |
| Idea | Adjust an operation against ones it did not see | Give characters lasting ids so order never conflicts |
| Server | Usually a central one orders operations | Not required, though often used |
| Cost | Transform rules are hard to get right | Extra metadata and deleted-item markers |
| Fits | Online editor with a server | Offline-first and peer-to-peer (Yjs, Automerge) |

With OT and one server: the client sends `(base_version, op)`. The server transforms the op against everything after `base_version`, gives it the next version, stores it, and broadcasts. The client transforms incoming ops against its own unconfirmed ones. Each client keeps at most one batch in flight and buffers the rest.

### One owner per document
Route by `doc_id`. The owner holds the current state in memory and writes each operation to the log **before** acknowledging. If it dies, a new owner loads the last snapshot and replays the log. The primary key `(doc_id, version)` rejects a stale owner trying to write the same version.

The unique key on `client_op_id` handles a resend: suppose version 500 was saved and put in a snapshot, but the owner died before acknowledging. The new owner does not replay it, so without this key the client's resend would insert the same edit again as 501. Return the original version instead. If you prune old operations, keep their ids for at least as long as a client may resend.

### Snapshots and history
Store a snapshot every *N* operations, so opening does not replay everything. Keep operations for history and undo; undo means a new operation that reverses *your* change without removing others'.

### Offline
The client queues operations. On reconnect it sends them with the old base version; the server transforms them. A very long gap can produce surprising results, so show the user what changed.

### Permissions
Check on join and on every operation. When access is removed, disconnect that user's sessions.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Owner crashes | Re-assign, replay from log; clients resend unconfirmed ops (same `client_op_id`) |
| Client reconnects | Ask for operations after its last version |
| Very popular document | Separate read-only viewers from editors and batch updates to viewers |
| Copies differ | Compare checksums at a version; reload the snapshot |

---

## 6. Interview Checklist
- [ ] Gave a concrete conflict example
- [ ] Compared OT and CRDT fairly
- [ ] Operation stored before acknowledgement
- [ ] Snapshots and replay
- [ ] Cursors treated as temporary data
