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
