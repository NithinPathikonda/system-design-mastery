"""
Conversation Memory Manager - SDE-III AI/ML Machine Coding Solution

Highlights:
- Tenant-scoped multi-turn memory with pinned system prompt (KV-cache prefix friendly).
- Strict token budget enforcement (max_context_tokens - reserved_output_tokens) with explicit
  dropped_turn_count reporting (zero silent truncation).
- Idempotent turn appends via message_id (safe retries, conflict detection).
- Lock-free external Summarizer compaction that preserves turns appended mid-flight (trims only
  seq <= through_seq), rejects concurrent compactions, handles declines cleanly, and resolves
  UNKNOWN summary timeouts via unknown_summaries() + reconcile_summary().
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class MemoryError_(Exception):
    """Base error for conversation memory manager."""


class InvalidInputError(MemoryError_):
    """Raised on invalid IDs, budgets, roles, or empty content."""


class ConversationNotFoundError(MemoryError_):
    """Raised when referencing a non-existent conversation."""


class IdempotencyConflictError(MemoryError_):
    """Raised when a message_id or compaction idempotency_key is reused with different data."""


class CompactionInProgressError(MemoryError_):
    """Raised when a compaction is already running on the same conversation."""


class SummarizationDeclinedError(MemoryError_):
    """Raised when the external summarizer definitively declines compaction."""


class SummarizationOutcomeUnknownError(MemoryError_):
    """Raised when the summarizer timed out; resolve via reconcile_summary()."""


class InvalidStateError(MemoryError_):
    """Raised when reconciling a summary job not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Public Models & Protocols
# ---------------------------------------------------------------------------


class Role(Enum):
    SYSTEM = "system"
    SUMMARY = "summary"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class Turn:
    seq: int
    role: Role
    content: str
    tokens: int
    message_id: str | None = None


@dataclass(frozen=True)
class ContextMessage:
    role: Role
    content: str
    tokens: int


@dataclass(frozen=True)
class ContextWindow:
    messages: tuple[ContextMessage, ...]
    total_tokens: int
    budget_tokens: int
    included_summary: bool
    dropped_turn_count: int


@dataclass(frozen=True)
class SummaryResponse:
    ok: bool
    summary_text: str = ""
    reason: str = ""


@dataclass(frozen=True)
class CompactionResult:
    job_id: str
    compacted_turns: int
    through_seq: int
    summary_text: str
    summary_tokens: int


TokenCounter = Callable[[str], int]


class Summarizer(Protocol):
    def summarize(
        self,
        job_id: str,
        previous_summary: str,
        turns_to_compact: Sequence[Turn],
    ) -> SummaryResponse: ...


def default_token_counter(text: str) -> int:
    """Deterministic lightweight estimator (~1 token per word, min 1 for non-empty)."""
    words = text.split()
    return len(words) if words else 0


# ---------------------------------------------------------------------------
# Internal Mutable Conversation State
# ---------------------------------------------------------------------------


ConvKey = tuple[str, str]  # (tenant_id, conversation_id)


@dataclass
class _Conversation:
    tenant_id: str
    conversation_id: str
    system_prompt: str
    system_tokens: int
    max_context_tokens: int
    reserved_output_tokens: int
    turns: list[Turn] = field(default_factory=list)
    summary_text: str = ""
    summary_tokens: int = 0
    summarized_through_seq: int = 0
    next_seq: int = 1
    summarizing: bool = False
    # message_id -> (role, content, Turn)
    seen_messages: dict[str, tuple[Role, str, Turn]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass(frozen=True)
class _UnknownSummary:
    job_id: str
    conv_key: ConvKey
    through_seq: int
    compacted_count: int
    idempotency_key: str | None


@dataclass
class _CompactionIdem:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    job_id: str
    result: CompactionResult | None = None


# ---------------------------------------------------------------------------
# Conversation Memory Manager
# ---------------------------------------------------------------------------


class ConversationMemoryManager:
    def __init__(
        self,
        summarizer: Summarizer | None = None,
        token_counter: TokenCounter = default_token_counter,
    ) -> None:
        self._summarizer = summarizer
        self._token_counter = token_counter
        self._convs: dict[ConvKey, _Conversation] = {}
        self._idem: dict[str, _CompactionIdem] = {}
        self._unknown: dict[str, _UnknownSummary] = {}
        self._seq = itertools.count(1)
        self._registry_lock = threading.Lock()

    def create_conversation(
        self,
        tenant_id: str,
        conversation_id: str,
        system_prompt: str,
        max_context_tokens: int = 4096,
        reserved_output_tokens: int = 512,
    ) -> None:
        if not tenant_id or not conversation_id:
            raise InvalidInputError("tenant_id and conversation_id must be non-empty")
        if (
            isinstance(max_context_tokens, bool)
            or isinstance(reserved_output_tokens, bool)
            or max_context_tokens <= 0
            or reserved_output_tokens < 0
            or reserved_output_tokens >= max_context_tokens
        ):
            raise InvalidInputError("invalid token budget configuration")
        # Count system tokens outside locks
        sys_tokens = self._token_counter(system_prompt)
        budget = max_context_tokens - reserved_output_tokens
        if sys_tokens > budget:
            raise InvalidInputError(
                f"system_prompt ({sys_tokens} tokens) exceeds available input budget ({budget})"
            )

        key: ConvKey = (tenant_id, conversation_id)
        with self._registry_lock:
            if key in self._convs:
                raise InvalidInputError(f"conversation {key} already exists")
            self._convs[key] = _Conversation(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                system_prompt=system_prompt,
                system_tokens=sys_tokens,
                max_context_tokens=max_context_tokens,
                reserved_output_tokens=reserved_output_tokens,
            )

    def _get_conv(self, tenant_id: str, conversation_id: str) -> _Conversation:
        with self._registry_lock:
            conv = self._convs.get((tenant_id, conversation_id))
            if conv is None:
                raise ConversationNotFoundError(
                    f"conversation '{conversation_id}' not found for tenant '{tenant_id}'"
                )
            return conv

    def unknown_summaries(self) -> list[str]:
        with self._registry_lock:
            return list(self._unknown.keys())

    def append_turn(
        self,
        tenant_id: str,
        conversation_id: str,
        role: Role,
        content: str,
        message_id: str | None = None,
    ) -> Turn:
        if role not in (Role.USER, Role.ASSISTANT):
            raise InvalidInputError("turn role must be USER or ASSISTANT")
        if not isinstance(content, str) or not content.strip():
            raise InvalidInputError("content must be non-empty")
        if message_id is not None and not message_id:
            raise InvalidInputError("message_id must be non-empty when provided")

        conv = self._get_conv(tenant_id, conversation_id)
        # Compute token count outside conversation lock
        tokens = max(1, self._token_counter(content))

        with conv.lock:
            if message_id is not None:
                seen = conv.seen_messages.get(message_id)
                if seen is not None:
                    if seen[0] is not role or seen[1] != content:
                        raise IdempotencyConflictError(
                            f"message_id '{message_id}' reused with different role/content"
                        )
                    return seen[2]
            turn = Turn(
                seq=conv.next_seq,
                role=role,
                content=content,
                tokens=tokens,
                message_id=message_id,
            )
            conv.next_seq += 1
            conv.turns.append(turn)
            if message_id is not None:
                conv.seen_messages[message_id] = (role, content, turn)
            return turn

    def build_context(self, tenant_id: str, conversation_id: str) -> ContextWindow:
        """
        Assemble context within (max_context_tokens - reserved_output_tokens):
        1. Pinned system prompt (always first for KV prefix caching).
        2. Running summary (if present and fits).
        3. Most recent turns that fit in remaining token budget.
        """
        conv = self._get_conv(tenant_id, conversation_id)
        with conv.lock:
            budget = conv.max_context_tokens - conv.reserved_output_tokens
            used = conv.system_tokens
            prefix: list[ContextMessage] = [
                ContextMessage(Role.SYSTEM, conv.system_prompt, conv.system_tokens)
            ]
            included_summary = False
            if conv.summary_text and used + conv.summary_tokens <= budget:
                prefix.append(ContextMessage(Role.SUMMARY, conv.summary_text, conv.summary_tokens))
                used += conv.summary_tokens
                included_summary = True

            kept_reversed: list[ContextMessage] = []
            for turn in reversed(conv.turns):
                if used + turn.tokens <= budget:
                    kept_reversed.append(ContextMessage(turn.role, turn.content, turn.tokens))
                    used += turn.tokens
                else:
                    break

            kept = list(reversed(kept_reversed))
            dropped = len(conv.turns) - len(kept)
            return ContextWindow(
                messages=tuple(prefix + kept),
                total_tokens=used,
                budget_tokens=budget,
                included_summary=included_summary,
                dropped_turn_count=dropped,
            )

    def compact_history(
        self,
        tenant_id: str,
        conversation_id: str,
        keep_recent_turns: int = 2,
        idempotency_key: str | None = None,
    ) -> CompactionResult:
        """Summarize oldest turns outside all locks, trimming only seq <= through_seq."""
        if self._summarizer is None:
            raise InvalidStateError("no summarizer configured")
        if isinstance(keep_recent_turns, bool) or keep_recent_turns < 0:
            raise InvalidInputError("keep_recent_turns must be >= 0")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        conv_key: ConvKey = (tenant_id, conversation_id)
        conv = self._get_conv(tenant_id, conversation_id)
        fp: tuple[object, ...] = (tenant_id, conversation_id, keep_recent_turns)

        # Phase 1: check compaction idempotency under registry lock
        with self._registry_lock:
            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different parameters"
                        )
                    if seen.status == "COMPLETED" and seen.result is not None:
                        return seen.result
                    if seen.status == "UNKNOWN":
                        raise SummarizationOutcomeUnknownError(
                            f"compaction '{seen.job_id}' is UNKNOWN; call reconcile_summary()"
                        )
                    raise CompactionInProgressError(
                        f"compaction '{seen.job_id}' is already in progress"
                    )
            job_id = f"sum-{next(self._seq)}"
            if idempotency_key is not None:
                self._idem[idempotency_key] = _CompactionIdem(fp, "IN_PROGRESS", job_id)

        # Phase 2: snapshot turns to compact and guard against concurrent compaction on same conv
        try:
            with conv.lock:
                if conv.summarizing:
                    raise CompactionInProgressError(
                        f"conversation '{conversation_id}' is already compacting"
                    )
                cutoff = len(conv.turns) - keep_recent_turns
                if cutoff <= 0:
                    res = CompactionResult(
                        job_id=job_id,
                        compacted_turns=0,
                        through_seq=conv.summarized_through_seq,
                        summary_text=conv.summary_text,
                        summary_tokens=conv.summary_tokens,
                    )
                    noop = True
                else:
                    turns_to_compact = tuple(conv.turns[:cutoff])
                    through_seq = turns_to_compact[-1].seq
                    prev_summary = conv.summary_text
                    conv.summarizing = True
                    noop = False
        except Exception:
            if idempotency_key is not None:
                with self._registry_lock:
                    rec = self._idem.get(idempotency_key)
                    if rec is not None and rec.job_id == job_id:
                        del self._idem[idempotency_key]
            raise

        if noop:
            if idempotency_key is not None:
                with self._registry_lock:
                    if idempotency_key in self._idem:
                        self._idem[idempotency_key].status = "COMPLETED"
                        self._idem[idempotency_key].result = res
            return res

        # Phase 3: external Summarizer executes strictly outside ALL locks
        try:
            resp = self._summarizer.summarize(job_id, prev_summary, turns_to_compact)
        except Exception as exc:
            with conv.lock:
                conv.summarizing = False  # never wedge conversation on timeout
            with self._registry_lock:
                self._unknown[job_id] = _UnknownSummary(
                    job_id, conv_key, through_seq, len(turns_to_compact), idempotency_key
                )
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
            raise SummarizationOutcomeUnknownError(
                f"summarizer outcome unknown for '{job_id}'; call reconcile_summary()"
            ) from exc

        if not resp.ok:
            with conv.lock:
                conv.summarizing = False
            if idempotency_key is not None:
                with self._registry_lock:
                    rec = self._idem.get(idempotency_key)
                    if rec is not None and rec.job_id == job_id:
                        del self._idem[idempotency_key]
            raise SummarizationDeclinedError(resp.reason or "summarizer declined")

        new_summary = resp.summary_text.strip()
        new_tokens = max(1, self._token_counter(new_summary)) if new_summary else 0

        # Phase 4: atomically trim ONLY turns with seq <= through_seq (preserves turns added mid-flight!)
        with conv.lock:
            applied = through_seq > conv.summarized_through_seq
            if applied:
                conv.turns = [t for t in conv.turns if t.seq > through_seq]
                conv.summary_text = new_summary
                conv.summary_tokens = new_tokens
                conv.summarized_through_seq = through_seq
            conv.summarizing = False
            # Report what the conversation holds: a newer summary may have won.
            result = CompactionResult(
                job_id=job_id,
                compacted_turns=len(turns_to_compact) if applied else 0,
                through_seq=conv.summarized_through_seq,
                summary_text=conv.summary_text,
                summary_tokens=conv.summary_tokens,
            )
        if idempotency_key is not None:
            with self._registry_lock:
                if idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "COMPLETED"
                    self._idem[idempotency_key].result = result
        return result

    def reconcile_summary(
        self,
        job_id: str,
        completed_summary: SummaryResponse | None,
    ) -> CompactionResult | None:
        """Resolve an UNKNOWN timed-out summarization job cleanly."""
        with self._registry_lock:
            pending = self._unknown.pop(job_id, None)
        if pending is None:
            raise InvalidStateError(f"summary job '{job_id}' is not pending reconciliation")

        if completed_summary is None or not completed_summary.ok:
            if pending.idempotency_key is not None:
                with self._registry_lock:
                    rec = self._idem.get(pending.idempotency_key)
                    if rec is not None and rec.job_id == job_id:
                        del self._idem[pending.idempotency_key]
            return None

        new_summary = completed_summary.summary_text.strip()
        new_tokens = max(1, self._token_counter(new_summary)) if new_summary else 0
        conv = self._get_conv(pending.conv_key[0], pending.conv_key[1])
        with conv.lock:
            applied = pending.through_seq > conv.summarized_through_seq
            if applied:
                conv.turns = [t for t in conv.turns if t.seq > pending.through_seq]
                conv.summary_text = new_summary
                conv.summary_tokens = new_tokens
                conv.summarized_through_seq = pending.through_seq
            result = CompactionResult(
                job_id=job_id,
                compacted_turns=pending.compacted_count if applied else 0,
                through_seq=conv.summarized_through_seq,
                summary_text=conv.summary_text,
                summary_tokens=conv.summary_tokens,
            )

        if pending.idempotency_key is not None:
            with self._registry_lock:
                if pending.idempotency_key in self._idem:
                    self._idem[pending.idempotency_key].status = "COMPLETED"
                    self._idem[pending.idempotency_key].result = result
        return result


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Summ:
        calls = 0
        during: Callable[[], object] | None = None

        def summarize(
            self, job_id: str, previous_summary: str, turns_to_compact: Sequence[Turn]
        ) -> SummaryResponse:
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("no answer")
            if self.during is not None:
                self.during()
            return SummaryResponse(ok=True, summary_text=" ".join(t.content for t in turns_to_compact))

    summ = Summ()
    memory = ConversationMemoryManager(summ)
    memory.create_conversation("t", "c", "sys")
    for i in range(6):
        memory.append_turn("t", "c", Role.USER, f"w{i}")
    try:
        memory.compact_history("t", "c", keep_recent_turns=1)
    except SummarizationOutcomeUnknownError:
        pass
    (job,) = memory.unknown_summaries()
    late = SummaryResponse(ok=True, summary_text="w0 w1 w2 w3 w4")
    summ.during = lambda: memory.reconcile_summary(job, late)
    stale = memory.compact_history("t", "c", keep_recent_turns=3, idempotency_key="stale")
    assert stale.compacted_turns == 0 and stale.summary_text == late.summary_text
    assert memory.compact_history("t", "c", keep_recent_turns=3, idempotency_key="stale") == stale
    text = " ".join(m.content for m in memory.build_context("t", "c").messages)
    assert all(f"w{i}" in text for i in range(6))


def _is_held_here(lock: threading.Lock) -> bool:
    """For the checks: does this thread hold `lock`? `lock.locked()` is also true for other threads."""
    if lock.acquire(timeout=1.0):
        lock.release()
        return False
    return True


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    class FakeSummarizer:
        def __init__(self, mgr_ref: list[ConversationMemoryManager]) -> None:
            self.mode = "ok"  # "ok" | "decline" | "timeout" | "slow"
            self.calls: list[str] = []
            self.started = threading.Event()
            self.release = threading.Event()
            self._mgr_ref = mgr_ref

        def summarize(
            self,
            job_id: str,
            previous_summary: str,
            turns_to_compact: Sequence[Turn],
        ) -> SummaryResponse:
            if self._mgr_ref:
                assert not _is_held_here(self._mgr_ref[0]._registry_lock), "summarizer must run outside lock"
            self.calls.append(job_id)
            if self.mode == "slow":
                self.started.set()
                self.release.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("summarizer timed out")
            if self.mode == "decline":
                return SummaryResponse(ok=False, reason="content filter blocked")
            joined = "; ".join(f"{t.role.value}:{t.content.split()[0]}" for t in turns_to_compact)
            merged = f"{previous_summary} | {joined}".strip(" |")
            return SummaryResponse(ok=True, summary_text=merged)

    mgr_ref: list[ConversationMemoryManager] = []
    summ = FakeSummarizer(mgr_ref)
    mgr = ConversationMemoryManager(summarizer=summ)
    mgr_ref.append(mgr)

    print("=== 1. Pinned system prompt, strict token budget, idempotent turns, & tenant isolation ===")
    # Budget = 20 - 5 = 15 tokens; system prompt uses 3 tokens -> 12 tokens left for turns
    mgr.create_conversation("t1", "c1", "Be helpful always", max_context_tokens=20, reserved_output_tokens=5)
    mgr.create_conversation("t2", "c1", "Tenant two prompt", max_context_tokens=20, reserved_output_tokens=5)

    t1 = mgr.append_turn("t1", "c1", Role.USER, "one two three four five", message_id="m1")
    # Retry with same message_id returns original turn without duplicating
    assert mgr.append_turn("t1", "c1", Role.USER, "one two three four five", message_id="m1") == t1
    rejects(IdempotencyConflictError, lambda: mgr.append_turn("t1", "c1", Role.USER, "different", message_id="m1"))

    mgr.append_turn("t1", "c1", Role.ASSISTANT, "alpha beta gamma delta epsilon")  # 5 tokens
    mgr.append_turn("t1", "c1", Role.USER, "six seven eight nine ten")             # 5 tokens

    ctx = mgr.build_context("t1", "c1")
    assert ctx.messages[0].role is Role.SYSTEM
    assert ctx.total_tokens <= ctx.budget_tokens == 15
    assert ctx.dropped_turn_count == 1  # oldest 5-token turn dropped explicitly
    assert mgr.build_context("t2", "c1").messages[0].content == "Tenant two prompt"

    print("=== 2. Compaction preserves turns appended mid-flight & blocks concurrent compaction ===")
    summ.mode = "slow"
    summ.started.clear()
    summ.release.clear()
    comp_out: list[CompactionResult] = []
    th = threading.Thread(
        target=lambda: comp_out.append(mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-1"))
    )
    th.start()
    assert summ.started.wait(timeout=1.0)
    # Concurrent compaction on same conversation is rejected immediately
    rejects(CompactionInProgressError, lambda: mgr.compact_history("t1", "c1", keep_recent_turns=1))
    # Appending a brand-new turn WHILE compaction is running succeeds and must NOT be lost!
    mid_turn = mgr.append_turn("t1", "c1", Role.ASSISTANT, "fresh reply mid compaction")
    summ.release.set()
    th.join()
    assert len(comp_out) == 1 and comp_out[0].compacted_turns == 2
    # Idempotent retry of cmp-1 returns original result without re-calling summarizer
    calls_before = len(summ.calls)
    assert mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-1") == comp_out[0]
    assert len(summ.calls) == calls_before
    # Context now contains SYSTEM + SUMMARY + recent turns including mid_turn
    ctx_after = mgr.build_context("t1", "c1")
    assert ctx_after.included_summary is True
    assert any(m.content == mid_turn.content for m in ctx_after.messages)

    print("=== 3. Summarizer decline preserves turns; timeout -> UNKNOWN -> reconcile_summary() ===")
    summ.mode = "decline"
    mgr.append_turn("t1", "c1", Role.USER, "another question")
    rejects(SummarizationDeclinedError, lambda: mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-dec"))
    summ.mode = "timeout"
    rejects(SummarizationOutcomeUnknownError, lambda: mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-to"))
    (unk_job,) = mgr.unknown_summaries()
    # Conversation is NOT wedged by timeout: build_context and append_turn still work cleanly
    assert mgr.build_context("t1", "c1").total_tokens <= 15
    rejects(SummarizationOutcomeUnknownError, lambda: mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-to"))
    resolved = mgr.reconcile_summary(unk_job, SummaryResponse(ok=True, summary_text="Concise summary"))
    assert resolved is not None and not mgr.unknown_summaries()
    assert mgr.compact_history("t1", "c1", keep_recent_turns=1, idempotency_key="cmp-to") == resolved

    print("Conversation Memory Manager verified!")
    _check_review_fixes()
