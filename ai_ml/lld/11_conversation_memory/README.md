# AI/ML Machine Coding: Conversation Memory Manager
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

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

## 5. Interviewer Follow-ups
1. **Why keep the pinned system prompt and running summary *before* recent turns in the context window?**
   Serving systems can reuse work for a prompt start that did not change. The system prompt never changes and the summary changes only when history is compacted, so new turns at the end keep the start reusable.
2. **What happens if a new user message arrives while a background summarization job is still running?**
   It gets a higher sequence number. The job removes only turns up to the number it started with, so the new message stays.
3. **How do you detect and recover if a rolling summary starts losing critical facts over 50+ turns?**
   Ask test questions about old facts and compare with the full history. Keep important facts in a structured store, and rebuild the summary from the original turns instead of summarising a summary.
4. **When does episodic vector memory (retrieving old turns by embedding) outperform a rolling summary?**
   When the user asks for one exact detail from long ago, or from another conversation. A summary is better for the general thread. Many systems use both.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/11_conversation_memory/solution.py
```

---

## 7. Diagrams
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
        +unknown_summaries() tuple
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
    Note over M: Under conversation lock snapshot older turns up to through_seq; set summarizing true; unlock
    Note over M: Concurrent append_turn() calls continue without waiting for summarizer
    M->>S: summarize(job_id, previous_summary, turns_to_compact)
    alt Summarizer succeeds
        S-->>M: SummaryResponse ok
        Note over M: Under lock store summary, prune turns with seq <= through_seq, clear summarizing
        M-->>C: CompactionResult
    else Summarizer declines
        S-->>M: ok false
        Note over M: Clear summarizing; keep all original turns intact
        M--xC: SummarizationDeclinedError
    else Summarizer times out
        S--xM: Timeout
        Note over M: Record _UnknownSummary; original turns remain untouched
        M--xC: SummarizationOutcomeUnknownError
        C->>M: reconcile_summary(job_id, completed_summary)
        Note over M: Commit summary and prune turns <= through_seq, or discard if failed
    end
```

**Say while drawing:** Each `_Conversation` owns its own `Lock`, and `compact_history()` snapshots turns up to `through_seq` before releasing the lock so new messages from `append_turn()` are never lost or blocked during summarization. If the summarizer times out, original turns stay intact until `reconcile_summary()` confirms or clears the pending job.

