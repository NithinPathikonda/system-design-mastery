# AI/ML Machine Coding: Conversation Memory Manager
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: fitting long chats inside a fixed token budget while summarizing old messages asynchronously without blocking or losing new messages that arrive mid-summary.
- **Picture it**: a courtroom stenographer keeping recent verbatim transcript pages beside a running summary of earlier testimony. While an assistant summarizes pages 1 through 40, the stenographer keeps typing page 41 and only removes pages up to 40 once the summary returns.
- **Key idea**: assemble `[SYSTEM, SUMMARY, newest fitting turns]` within `max_context - reserved_output`, run `Summarizer` outside per-conversation locks, and trim only turns with `seq <= through_seq` using a monotonic watermark.
- **Why the simple way fails**: clearing the whole turn list after a 3-second summarizer call deletes turns 41 and 42 that arrived while the summary was running, and a timeout wipes the conversation if you drop turns early.
- **Remember**: "Summarize old turns outside the lock using a monotonic `through_seq` watermark, and trim original turns only after the summary commits."

---

## 1. Functional Requirements (FR)
- Manage multi-turn chat histories scoped by `(tenant_id, conversation_id)` with a pinned immutable system prompt.
- Append turns idempotently using `message_id` (safe retries, conflict rejection on mismatched payload).
- Build a bounded `ContextWindow` fitting strictly within `max_context_tokens - reserved_output_tokens`, keeping the pinned system prompt first (for KV-cache prefix reuse), then the running summary, then the newest turns—explicitly reporting `dropped_turn_count` rather than silently truncating.
- Compact older turns into a rolling summary via an external `Summarizer` while keeping the newest `keep_recent_turns` verbatim.
- Handle `Summarizer` timeouts, declines, retries, and concurrent compaction calls safely without losing newly appended turns or wedging the conversation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during external calls**: `Summarizer.summarize()` and optional `TokenCounter` / listeners execute strictly outside conversation locks.
- **No lost turns during compaction**: turns appended while an async/in-flight summary runs are strictly preserved because compaction only trims turns with `seq <= through_seq`.
- **External call resilience**: tested for `Summarizer` timeout -> `UNKNOWN` -> `reconcile_summary()`, `Summarizer` decline (turns preserved), idempotent retry without double summarization, and two concurrent compactions at once (`CompactionInProgressError`).
- **Tenant isolation**: conversations under `(tenant_a, conv_1)` and `(tenant_b, conv_1)` never share turns or summaries.

---

## 3. Recommended Design Patterns
- **State + Windowing Policy**: combines pinned prefix, rolling summary, and recency window within a strict token budget.
- **Protocol / Strategy**: pluggable `TokenCounter` and external `Summarizer`.
- **Reconciliation State Machine**: tracks timed-out summary jobs (`unknown_summaries()` / `reconcile_summary()`) without blocking normal reads or appends.

---

## 4. What the Self-Check Must Prove
- Token budget strictly respected (`total_tokens <= max_context_tokens - reserved_output_tokens`), pinned system prompt always first, `dropped_turn_count` accurate.
- Idempotent `append_turn()` with `message_id` prevents duplicate turns on retry and rejects conflicting reuse.
- Compaction runs `Summarizer` outside the lock, preserves turns appended *during* summarization, and rejects a concurrent second compaction on the same conversation.
- `Summarizer` decline leaves history intact; `Summarizer` timeout records `UNKNOWN` without wedging `build_context()` or `append_turn()`, and `reconcile_summary()` settles it cleanly.
- Cross-tenant conversations with the same `conversation_id` are fully isolated.
- A slow or reconciled older compaction never overwrites a newer summary.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Turn`, `ContextMessage`, `ContextWindow`, `_Conversation` with per-conversation `lock` | Ask: must the system prompt always fit, and should new turns keep arriving during compaction? |
| 10–25 | `create_conversation()`, idempotent `append_turn()`, and `build_context()` | Keep `[SYSTEM, SUMMARY, recent turns]` in prefix-cache-friendly order |
| 25–40 | `compact_history()` snapshotting up to `through_seq` and calling `Summarizer` outside locks | Trim only turns with `seq <= through_seq` when committing |
| 40–50 | Watermark guard (`through_seq > summarized_through_seq`) and `reconcile_summary()` | Reset `conv.summarizing = False` on timeout so later compactions are never wedged |
| 50–60 | Cross-tenant isolation, idempotent compaction, concurrency and timeout tests | Verify turns appended mid-summary survive and older summaries never overwrite newer ones |

| Operation | Cost | Why |
|---|---|---|
| `create_conversation()` / `append_turn()` | O(len(text)) | Runs `token_counter()` outside locks, then O(1) amortized dict/list update under lock |
| `build_context()` | O(K) (worst-case O(T)) | Walks `conv.turns` backward until `K` turns fill the token budget, then reverses them |
| `compact_history()` | O(C + T_after + len(summary)) + summarizer I/O | Copies `C` older turns under lock, summarizes outside locks, and filters `T_after` turns by `seq > through_seq` on commit |
| `reconcile_summary()` | O(T_after + len(summary)) | Re-counts summary tokens outside lock and filters `T_after` turns if `through_seq` is newer (`O(1)` on `None`/failed) |
| Memory | O(conversations + active_turns + seen_messages + compaction_idem) | Compacted turns are trimmed, while `seen_messages` and `_idem` stay in memory |

---

## 6. Interviewer Follow-ups
1. **Why keep the pinned system prompt and running summary *before* recent turns in the context window?**
   Serving systems can reuse work for a prompt start that did not change. The system prompt never changes and the summary changes only when history is compacted, so new turns at the end keep the start reusable.
2. **What happens if a new user message arrives while a background summarization job is still running?**
   It gets a higher sequence number. The job removes only turns up to the number it started with, so the new message stays.
3. **How do you detect and recover if a rolling summary starts losing critical facts over 50+ turns?**
   Ask test questions about old facts and compare with the full history. Keep important facts in a structured store, and rebuild the summary from the original turns instead of summarising a summary.
4. **When does episodic vector memory (retrieving old turns by embedding) outperform a rolling summary?**
   When the user asks for one exact detail from long ago, or from another conversation. A summary is better for the general thread. Many systems use both.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/11_conversation_memory/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ConversationMemoryManager {
        +create_conversation(tenant_id, conversation_id, system_prompt, max_context_tokens, reserved_output_tokens)
        +append_turn(tenant_id, conversation_id, role, content, message_id) Turn
        +build_context(tenant_id, conversation_id) ContextWindow
        +compact_history(tenant_id, conversation_id, keep_recent_turns, idempotency_key) CompactionResult
        +reconcile_summary(job_id, completed_summary) Optional
        +unknown_summaries() list
    }
    class _Conversation {
        +str tenant_id
        +str conversation_id
        +str system_prompt
        +int max_context_tokens
        +bool summarizing
        +Lock lock
    }
    class Turn {
        +int seq
        +Role role
        +str content
        +int tokens
    }
    class ContextWindow {
        +tuple messages
        +int total_tokens
        +int budget_tokens
        +bool included_summary
        +int dropped_turn_count
    }
    class Summarizer {
        <<interface>>
        +summarize(job_id, previous_summary, turns_to_compact) SummaryResponse
    }
    class CompactionResult {
        +str job_id
        +int compacted_turns
        +int through_seq
        +str summary_text
    }
    ConversationMemoryManager "1" *-- "many" _Conversation : one lock per conversation
    _Conversation "1" *-- "many" Turn
    ConversationMemoryManager --> Summarizer
    ConversationMemoryManager ..> ContextWindow : builds
    ConversationMemoryManager ..> CompactionResult : returns
```

### Non-blocking history compaction and reconciliation
```mermaid
sequenceDiagram
    actor C as Caller
    participant M as ConversationMemoryManager
    participant S as Summarizer
    C->>M: compact_history(tenant_id, conversation_id, keep_recent_turns, idempotency_key)
    Note over M: under the conversation lock, copy the old turns and set summarizing
    M->>S: summarize(job_id, previous_summary, turns_to_compact), no lock held
    Note over M: append_turn() keeps working meanwhile
    alt answered
        S-->>M: SummaryResponse ok
        Note over M: under the lock, store the summary and drop only turns up to through_seq
        M-->>C: CompactionResult
    else declined
        S-->>M: not ok
        Note over M: clear summarizing, keep every turn
        M--xC: SummarizationDeclinedError
    else no answer
        S--xM: timeout
        Note over M: clear summarizing, keep every turn, save _UnknownSummary
        M--xC: SummarizationOutcomeUnknownError
        C->>M: reconcile_summary(job_id, completed_summary)
        Note over M: apply it only if no newer summary has won, or drop it
    end
```

**Say while drawing:** Each `_Conversation` owns its own `Lock`, and `compact_history()` snapshots turns up to `through_seq` before releasing the lock so new messages from `append_turn()` are never lost or blocked during summarization. If the summarizer times out, original turns stay intact until `reconcile_summary()` confirms or clears the pending job.

