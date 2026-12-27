"""
Continuous Batching LLM Scheduler (Paged KV-Cache & Preemption)
SDE-III AI/ML Machine Coding Solution

Highlights:
- Iteration-level continuous batching: finished requests leave immediately and waiting requests
  join on the very next GPU forward pass.
- Paged KV-cache block allocator with strict conservation invariant:
  free_blocks + allocated_blocks == total_kv_blocks.
- Preemption under KV memory pressure prevents deadlocks during decode and re-queues victims.
- External StepExecutor and completion listeners run strictly outside the scheduler lock.
- Handles StepExecutor timeout (UNKNOWN -> reconcile_step()), decline, concurrent step() calls,
  idempotent submit(), and safe mid-step cancellation.
"""

from __future__ import annotations

import itertools
import math
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class SchedulerError(Exception):
    """Base error for continuous batching scheduler."""


class InvalidInputError(SchedulerError):
    """Raised on invalid token counts, block sizes, or IDs."""


class PromptTooLongError(SchedulerError):
    """Raised when a single request's prompt+min output cannot fit in total KV cache."""


class RequestNotFoundError(SchedulerError):
    """Raised when referencing an unknown request_id."""


class IdempotencyConflictError(SchedulerError):
    """Raised when an idempotency_key is reused with different prompt/max_output/priority."""


class StepInProgressError(SchedulerError):
    """Raised when step() is called while another step is running or awaiting reconciliation."""


class StepDeclinedError(SchedulerError):
    """Raised when the GPU StepExecutor definitively rejects a batch step."""


class StepOutcomeUnknownError(SchedulerError):
    """Raised when a GPU step timed out; resolve via reconcile_step()."""


class InvalidStateError(SchedulerError):
    """Raised when reconciling a step_id not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Public Models & Protocols
# ---------------------------------------------------------------------------


class SeqState(Enum):
    WAITING = auto()
    RUNNING = auto()
    PREEMPTED = auto()
    FINISHED = auto()
    CANCELLED = auto()
    FAILED = auto()


@dataclass(frozen=True)
class SequenceSnapshot:
    request_id: str
    prompt_tokens: int
    max_output_tokens: int
    priority: int
    state: SeqState
    generated_tokens: tuple[int, ...]
    allocated_blocks: int
    preemptions: int


@dataclass(frozen=True)
class ScheduledItem:
    request_id: str
    is_prefill: bool
    tokens_this_step: int
    generated_so_far: int


@dataclass(frozen=True)
class TokenOutput:
    token_id: int
    is_eos: bool = False


@dataclass(frozen=True)
class StepResponse:
    ok: bool
    outputs: Mapping[str, TokenOutput] = field(default_factory=dict)
    reason: str = ""


@dataclass(frozen=True)
class StepSummary:
    step_id: str
    scheduled_ids: tuple[str, ...]
    finished_ids: tuple[str, ...]
    preempted_ids: tuple[str, ...]
    free_kv_blocks: int


class StepExecutor(Protocol):
    def run_step(
        self,
        step_id: str,
        batch: Sequence[ScheduledItem],
    ) -> StepResponse: ...


CompletionListener = Callable[[SequenceSnapshot], None]
ListenerErrorHook = Callable[[CompletionListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable Sequence & Step State
# ---------------------------------------------------------------------------


@dataclass
class _SeqRecord:
    request_id: str
    arrival_order: int
    prompt_tokens: int
    max_output_tokens: int
    priority: int
    state: SeqState = SeqState.WAITING
    prefilled: bool = False
    generated: list[int] = field(default_factory=list)
    allocated_blocks: int = 0
    preemptions: int = 0
    cancel_requested: bool = False

    def snapshot(self) -> SequenceSnapshot:
        return SequenceSnapshot(
            request_id=self.request_id,
            prompt_tokens=self.prompt_tokens,
            max_output_tokens=self.max_output_tokens,
            priority=self.priority,
            state=self.state,
            generated_tokens=tuple(self.generated),
            allocated_blocks=self.allocated_blocks,
            preemptions=self.preemptions,
        )


@dataclass(frozen=True)
class _InFlightStep:
    step_id: str
    items: tuple[ScheduledItem, ...]
    newly_admitted_ids: frozenset[str]
    blocks_added: Mapping[str, int]
    preempted_ids: tuple[str, ...]


# ---------------------------------------------------------------------------
# Continuous Batching Scheduler
# ---------------------------------------------------------------------------


class ContinuousBatchingScheduler:
    def __init__(
        self,
        executor: StepExecutor,
        max_batch_size: int = 4,
        max_tokens_per_step: int = 256,
        total_kv_blocks: int = 16,
        block_size: int = 16,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        for name, val in (
            ("max_batch_size", max_batch_size),
            ("max_tokens_per_step", max_tokens_per_step),
            ("total_kv_blocks", total_kv_blocks),
            ("block_size", block_size),
        ):
            if isinstance(val, bool) or val <= 0:
                raise InvalidInputError(f"{name} must be a positive integer")

        self._executor = executor
        self._max_batch_size = max_batch_size
        self._max_tokens_per_step = max_tokens_per_step
        self._total_kv_blocks = total_kv_blocks
        self._block_size = block_size
        self._on_listener_error = on_listener_error

        self._free_blocks = total_kv_blocks
        self._seqs: dict[str, _SeqRecord] = {}
        self._waiting: list[str] = []
        self._running: list[str] = []
        self._idem: dict[str, tuple[tuple[int, int, int], str]] = {}
        self._stepping = False
        self._unknown_step: _InFlightStep | None = None
        self._listeners: list[CompletionListener] = []
        self._req_seq = itertools.count(1)
        self._step_seq = itertools.count(1)
        self._lock = threading.Lock()

    def _blocks_for(self, total_tokens: int) -> int:
        return math.ceil(total_tokens / self._block_size)

    def add_completion_listener(self, listener: CompletionListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def free_kv_blocks(self) -> int:
        with self._lock:
            return self._free_blocks

    def unknown_steps(self) -> list[str]:
        with self._lock:
            return [] if self._unknown_step is None else [self._unknown_step.step_id]

    def get_sequence(self, request_id: str) -> SequenceSnapshot:
        with self._lock:
            rec = self._seqs.get(request_id)
            if rec is None:
                raise RequestNotFoundError(f"request '{request_id}' not found")
            return rec.snapshot()

    def verify_kv_invariant(self) -> bool:
        with self._lock:
            used = sum(s.allocated_blocks for s in self._seqs.values())
            return self._free_blocks >= 0 and (self._free_blocks + used == self._total_kv_blocks)

    def _notify(self, snapshots: list[SequenceSnapshot], listeners: list[CompletionListener]) -> None:
        for snap in snapshots:
            for listener in listeners:
                try:
                    listener(snap)
                except Exception as exc:
                    if self._on_listener_error is not None:
                        try:
                            self._on_listener_error(listener, exc)
                        except Exception:
                            pass

    def submit(
        self,
        prompt_tokens: int,
        max_output_tokens: int,
        priority: int = 0,
        idempotency_key: str | None = None,
    ) -> SequenceSnapshot:
        if (
            isinstance(prompt_tokens, bool)
            or isinstance(max_output_tokens, bool)
            or isinstance(priority, bool)
            or prompt_tokens <= 0
            or max_output_tokens <= 0
        ):
            raise InvalidInputError("prompt_tokens and max_output_tokens must be positive integers")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        # Must fit prompt + full max_output in KV cache when running alone (prevents unrunnable queue jam)
        max_needed_blocks = self._blocks_for(prompt_tokens + max_output_tokens)
        if max_needed_blocks > self._total_kv_blocks:
            raise PromptTooLongError(
                f"request needs up to {max_needed_blocks} KV blocks, pool has {self._total_kv_blocks}"
            )
        if prompt_tokens > self._max_tokens_per_step:
            raise PromptTooLongError(
                f"prompt_tokens ({prompt_tokens}) exceeds max_tokens_per_step ({self._max_tokens_per_step})"
            )

        # After preemption the prompt plus generated tokens are prefilled again,
        # so that largest size must fit in one step or it could never resume.
        if prompt_tokens + max_output_tokens - 1 > self._max_tokens_per_step:
            raise PromptTooLongError("prompt plus output cannot be re-prefilled in one step")
        fp = (prompt_tokens, max_output_tokens, priority)
        with self._lock:
            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different parameters"
                        )
                    return self._seqs[seen[1]].snapshot()

            order = next(self._req_seq)
            rid = f"seq-{order}"
            rec = _SeqRecord(rid, order, prompt_tokens, max_output_tokens, priority)
            self._seqs[rid] = rec
            self._waiting.append(rid)
            if idempotency_key is not None:
                self._idem[idempotency_key] = (fp, rid)
            return rec.snapshot()

    def cancel(self, request_id: str) -> SequenceSnapshot:
        with self._lock:
            rec = self._seqs.get(request_id)
            if rec is None:
                raise RequestNotFoundError(f"request '{request_id}' not found")
            if rec.state in (SeqState.FINISHED, SeqState.CANCELLED, SeqState.FAILED):
                return rec.snapshot()
            in_step = self._stepping or self._unknown_step is not None
            if in_step and rec.state is SeqState.RUNNING:
                # Defer freeing until in-flight GPU step finishes so blocks stay valid during kernel
                rec.cancel_requested = True
                return rec.snapshot()
            if request_id in self._waiting:
                self._waiting.remove(request_id)
            if request_id in self._running:
                self._running.remove(request_id)
            self._free_blocks += rec.allocated_blocks
            rec.allocated_blocks = 0
            rec.state = SeqState.CANCELLED
            return rec.snapshot()

    def _preempt_victim_locked(self, protected_rid: str) -> str | None:
        """Evict the lowest-priority / most-recently-arrived running sequence (other than protected_rid)."""
        candidates = [rid for rid in self._running if rid != protected_rid]
        if not candidates:
            return None
        victim_id = min(
            candidates,
            key=lambda rid: (self._seqs[rid].priority, -self._seqs[rid].arrival_order),
        )
        victim = self._seqs[victim_id]
        self._running.remove(victim_id)
        self._free_blocks += victim.allocated_blocks
        victim.allocated_blocks = 0
        victim.prefilled = False  # recompute KV on re-admission
        victim.state = SeqState.PREEMPTED
        victim.preemptions += 1
        self._waiting.insert(0, victim_id)
        return victim_id

    def step(self) -> StepSummary | None:
        """
        Plan one continuous-batching iteration under lock, execute GPU StepExecutor outside lock,
        then commit outputs and immediately free KV blocks of completed sequences.
        """
        with self._lock:
            if self._stepping or self._unknown_step is not None:
                raise StepInProgressError(
                    "a GPU step is currently running or awaiting reconcile_step()"
                )
            if not self._running and not self._waiting:
                return None

            blocks_added: dict[str, int] = {}
            preempted_ids: list[str] = []
            newly_admitted: set[str] = set()
            scheduled: list[ScheduledItem] = []
            tokens_budget_used = 0

            # 1. Schedule already-running decode sequences (allocating new KV blocks or preempting)
            idx = 0
            while idx < len(self._running):
                rid = self._running[idx]
                rec = self._seqs[rid]
                if tokens_budget_used + 1 > self._max_tokens_per_step:
                    break
                next_total_tokens = rec.prompt_tokens + len(rec.generated) + 1
                needed_blocks = self._blocks_for(next_total_tokens) - rec.allocated_blocks
                while needed_blocks > self._free_blocks:
                    victim = self._preempt_victim_locked(protected_rid=rid)
                    if victim is None:
                        break
                    preempted_ids.append(victim)
                    # A victim already placed in this batch must be taken out of it.
                    if any(item.request_id == victim for item in scheduled):
                        scheduled = [item for item in scheduled if item.request_id != victim]
                        tokens_budget_used -= 1
                    blocks_added.pop(victim, None)
                    # Adjust index if victim preceded rid in self._running
                    idx = self._running.index(rid)
                if needed_blocks > self._free_blocks:
                    # Cannot happen for valid requests since prompt+max_output <= total_kv_blocks
                    idx += 1
                    continue
                if needed_blocks > 0:
                    self._free_blocks -= needed_blocks
                    rec.allocated_blocks += needed_blocks
                    blocks_added[rid] = blocks_added.get(rid, 0) + needed_blocks
                scheduled.append(ScheduledItem(rid, is_prefill=False, tokens_this_step=1, generated_so_far=len(rec.generated)))
                tokens_budget_used += 1
                idx += 1

            # 2. Admit waiting / preempted sequences while batch size, token budget, and KV blocks permit
            self._waiting.sort(
                key=lambda rid: (
                    0 if self._seqs[rid].state is SeqState.PREEMPTED else 1,
                    -self._seqs[rid].priority,
                    self._seqs[rid].arrival_order,
                )
            )
            remaining_waiting: list[str] = []
            for rid in self._waiting:
                rec = self._seqs[rid]
                prefill_tokens = rec.prompt_tokens + len(rec.generated)
                # Allocate enough KV blocks for prefill + first output token
                blocks_needed = self._blocks_for(prefill_tokens + 1)
                if (
                    len(self._running) < self._max_batch_size
                    and tokens_budget_used + prefill_tokens <= self._max_tokens_per_step
                    and blocks_needed <= self._free_blocks
                ):
                    self._free_blocks -= blocks_needed
                    rec.allocated_blocks = blocks_needed
                    rec.state = SeqState.RUNNING
                    self._running.append(rid)
                    newly_admitted.add(rid)
                    blocks_added[rid] = blocks_added.get(rid, 0) + blocks_needed
                    scheduled.append(
                        ScheduledItem(
                            rid,
                            is_prefill=True,
                            tokens_this_step=prefill_tokens,
                            generated_so_far=len(rec.generated),
                        )
                    )
                    tokens_budget_used += prefill_tokens
                else:
                    remaining_waiting.append(rid)
            self._waiting = remaining_waiting

            if not scheduled:
                return None

            step_id = f"step-{next(self._step_seq)}"
            flight = _InFlightStep(
                step_id=step_id,
                items=tuple(scheduled),
                newly_admitted_ids=frozenset(newly_admitted),
                blocks_added=blocks_added,
                preempted_ids=tuple(preempted_ids),
            )
            self._stepping = True

        # 3. Execute GPU forward pass strictly outside self._lock
        try:
            resp = self._executor.run_step(flight.step_id, flight.items)
        except Exception as exc:
            with self._lock:
                self._stepping = False
                self._unknown_step = flight
            raise StepOutcomeUnknownError(
                f"GPU step '{flight.step_id}' outcome unknown; call reconcile_step()"
            ) from exc

        if not resp.ok:
            with self._lock:
                self._rollback_step_locked(flight)
                self._stepping = False
            raise StepDeclinedError(resp.reason or "GPU executor declined step")

        return self._commit_step(flight, resp)

    def _rollback_step_locked(self, flight: _InFlightStep) -> None:
        """Undo newly added KV blocks and re-queue newly admitted sequences without leaking blocks."""
        for rid, added in flight.blocks_added.items():
            rec = self._seqs[rid]
            rec.allocated_blocks -= added
            self._free_blocks += added
        for rid in flight.newly_admitted_ids:
            rec = self._seqs[rid]
            if rid in self._running:
                self._running.remove(rid)
            if rec.cancel_requested:
                rec.state = SeqState.CANCELLED
            else:
                # A preempted request keeps its place ahead of requests that never ran.
                rec.state = SeqState.PREEMPTED if rec.preemptions else SeqState.WAITING
                self._waiting.insert(0, rid)

        for item in flight.items:  # apply cancellations that were waiting for this step
            rec = self._seqs[item.request_id]
            if rec.cancel_requested and rec.state is not SeqState.CANCELLED:
                if rec.request_id in self._running:
                    self._running.remove(rec.request_id)
                self._free_blocks += rec.allocated_blocks
                rec.allocated_blocks = 0
                rec.state = SeqState.CANCELLED
            elif rec.cancel_requested and rec.request_id in self._waiting:
                self._waiting.remove(rec.request_id)

    def _commit_step(self, flight: _InFlightStep, resp: StepResponse) -> StepSummary:
        finished_ids: list[str] = []
        completed_snaps: list[SequenceSnapshot] = []

        with self._lock:
            for item in flight.items:
                rec = self._seqs[item.request_id]
                if rec.cancel_requested:
                    if item.request_id in self._running:
                        self._running.remove(item.request_id)
                    self._free_blocks += rec.allocated_blocks
                    rec.allocated_blocks = 0
                    rec.state = SeqState.CANCELLED
                    continue

                out = resp.outputs.get(item.request_id)
                if out is None:
                    # Missing output for a scheduled sequence -> mark FAILED and reclaim blocks
                    if item.request_id in self._running:
                        self._running.remove(item.request_id)
                    self._free_blocks += rec.allocated_blocks
                    rec.allocated_blocks = 0
                    rec.state = SeqState.FAILED
                    continue

                rec.prefilled = True
                rec.generated.append(out.token_id)
                if out.is_eos or len(rec.generated) >= rec.max_output_tokens:
                    if item.request_id in self._running:
                        self._running.remove(item.request_id)
                    self._free_blocks += rec.allocated_blocks
                    rec.allocated_blocks = 0
                    rec.state = SeqState.FINISHED
                    finished_ids.append(item.request_id)
                    completed_snaps.append(rec.snapshot())

            self._stepping = False
            summary = StepSummary(
                step_id=flight.step_id,
                scheduled_ids=tuple(it.request_id for it in flight.items),
                finished_ids=tuple(finished_ids),
                preempted_ids=flight.preempted_ids,
                free_kv_blocks=self._free_blocks,
            )
            listeners = list(self._listeners)

        self._notify(completed_snaps, listeners)
        return summary

    def reconcile_step(
        self,
        step_id: str,
        completed_response: StepResponse | None,
    ) -> StepSummary | None:
        """Resolve an UNKNOWN timed-out GPU step (commit outputs if finished, or roll back cleanly)."""
        with self._lock:
            if self._unknown_step is None or self._unknown_step.step_id != step_id:
                raise InvalidStateError(f"step '{step_id}' is not pending reconciliation")
            flight = self._unknown_step
            self._unknown_step = None
            self._stepping = True  # no new step until this one is applied
            if completed_response is None or not completed_response.ok:
                self._rollback_step_locked(flight)
                self._stepping = False
                return None
        return self._commit_step(flight, completed_response)


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Exec:
        mode = "ok"

        def run_step(self, step_id: str, batch: Sequence[ScheduledItem]) -> StepResponse:
            if self.mode == "timeout":
                raise TimeoutError("no answer")
            return StepResponse(ok=True, outputs={i.request_id: TokenOutput(1) for i in batch})

    small = ContinuousBatchingScheduler(Exec(), total_kv_blocks=3, block_size=2, max_tokens_per_step=8)
    low = small.submit(1, 5, priority=0).request_id
    small.step()
    high = small.submit(1, 3, priority=9).request_id
    while (summary := small.step()) is not None:
        assert not set(summary.preempted_ids) & set(summary.scheduled_ids)
        assert small.verify_kv_invariant()
    assert small.get_sequence(low).state is SeqState.FINISHED
    assert small.get_sequence(high).state is SeqState.FINISHED

    executor = Exec()
    scheduler = ContinuousBatchingScheduler(executor)
    request = scheduler.submit(2, 5).request_id
    executor.mode = "timeout"
    try:
        scheduler.step()
    except StepOutcomeUnknownError:
        pass
    scheduler.cancel(request)
    (step_id,) = scheduler.unknown_steps()
    scheduler.reconcile_step(step_id, StepResponse(ok=True, outputs={request: TokenOutput(1, True)}))
    assert scheduler.get_sequence(request).state is SeqState.CANCELLED
    assert scheduler.verify_kv_invariant()

    # A preempted request keeps its place at the front even when its comeback step is rolled back.
    flaky = Exec()
    tight = ContinuousBatchingScheduler(flaky, total_kv_blocks=3, block_size=2, max_tokens_per_step=8)
    first = tight.submit(1, 5, priority=0).request_id
    tight.step()
    tight.submit(1, 3, priority=9)
    while tight.get_sequence(first).state is not SeqState.PREEMPTED:
        tight.step()
    while tight.get_sequence(first).state is SeqState.PREEMPTED:
        flaky.mode = "ok" if tight._running else "timeout"
        try:
            tight.step()
        except StepOutcomeUnknownError:
            break
    (step_id,) = tight.unknown_steps()
    tight.reconcile_step(step_id, None)
    assert tight.get_sequence(first).state is SeqState.PREEMPTED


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

    class FakeGPUExecutor:
        def __init__(self, sched_ref: list[ContinuousBatchingScheduler]) -> None:
            self.mode = "ok"  # "ok" | "decline" | "timeout" | "slow"
            self.eos_at: dict[str, int] = {}  # request_id -> 1-based token index to emit EOS
            self.started = threading.Event()
            self.release = threading.Event()
            self._sched_ref = sched_ref

        def run_step(self, step_id: str, batch: Sequence[ScheduledItem]) -> StepResponse:
            del step_id
            if self._sched_ref:
                assert not _is_held_here(self._sched_ref[0]._lock), "GPU executor must run outside lock"
            if self.mode == "slow":
                self.started.set()
                self.release.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("GPU kernel RPC timed out")
            if self.mode == "decline":
                return StepResponse(ok=False, reason="CUDA OOM transient decline")
            outputs: dict[str, TokenOutput] = {}
            for item in batch:
                tok_num = item.generated_so_far + 1
                is_eos = self.eos_at.get(item.request_id) == tok_num
                outputs[item.request_id] = TokenOutput(token_id=1000 + tok_num, is_eos=is_eos)
            return StepResponse(ok=True, outputs=outputs)

    sched_ref: list[ContinuousBatchingScheduler] = []
    gpu = FakeGPUExecutor(sched_ref)
    listener_errors: list[Exception] = []
    finished_events: list[SequenceSnapshot] = []

    sched = ContinuousBatchingScheduler(
        executor=gpu,
        max_batch_size=2,
        max_tokens_per_step=64,
        total_kv_blocks=4,   # tight KV memory: 4 blocks * 4 tokens = 16 token slots total
        block_size=4,
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    sched_ref.append(sched)

    def broken_listener(_s: SequenceSnapshot) -> None:
        assert not _is_held_here(sched._lock), "listener must run outside lock"
        raise RuntimeError("telemetry down")

    sched.add_completion_listener(broken_listener)
    sched.add_completion_listener(finished_events.append)

    print("=== 1. Continuous batching: short request frees KV blocks & waiting joins next step ===")
    s_short = sched.submit(prompt_tokens=3, max_output_tokens=1, idempotency_key="req-short")
    assert sched.submit(prompt_tokens=3, max_output_tokens=1, idempotency_key="req-short") == s_short
    rejects(IdempotencyConflictError, lambda: sched.submit(prompt_tokens=2, max_output_tokens=1, idempotency_key="req-short"))
    s_long = sched.submit(prompt_tokens=3, max_output_tokens=4)
    s_wait = sched.submit(prompt_tokens=3, max_output_tokens=1)
    rejects(PromptTooLongError, lambda: sched.submit(prompt_tokens=20, max_output_tokens=1))

    # Step 1: admits s_short + s_long (max_batch_size=2). s_short finishes on step 1!
    sum1 = sched.step()
    assert sum1 is not None and s_short.request_id in sum1.finished_ids
    assert s_wait.request_id not in sum1.scheduled_ids
    assert sched.verify_kv_invariant()
    assert len(listener_errors) == 1 and len(finished_events) == 1

    # Step 2: s_wait IMMEDIATELY joins while s_long is still decoding!
    sum2 = sched.step()
    assert sum2 is not None and s_wait.request_id in sum2.scheduled_ids and s_long.request_id in sum2.scheduled_ids
    assert s_wait.request_id in sum2.finished_ids
    while sched.step() is not None:
        pass
    assert sched.get_sequence(s_long.request_id).state is SeqState.FINISHED
    assert sched.free_kv_blocks() == 4 and sched.verify_kv_invariant()

    print("=== 2. KV-cache pressure triggers preemption & resumes cleanly without deadlock ===")
    # 4 blocks * 4 tokens = 16 tokens total.
    # Two sequences each with prompt=7, max_output=5:
    # At admission: each needs ceil((7+1)/4) = 2 blocks -> 2+2 = 4 blocks (0 free!).
    # On step 2 (total tokens = 9 -> needs 3rd block): MUST preempt victim so older one advances!
    p1 = sched.submit(prompt_tokens=7, max_output_tokens=5, priority=1)
    p2 = sched.submit(prompt_tokens=7, max_output_tokens=5, priority=0)
    preempt_seen = False
    for _ in range(20):
        st = sched.step()
        if st is None:
            break
        if st.preempted_ids:
            preempt_seen = True
        assert sched.verify_kv_invariant()
    assert preempt_seen is True
    assert sched.get_sequence(p1.request_id).state is SeqState.FINISHED
    assert sched.get_sequence(p2.request_id).state is SeqState.FINISHED
    assert sched.get_sequence(p2.request_id).preemptions >= 1
    assert sched.free_kv_blocks() == 4

    print("=== 3. External StepExecutor: decline, timeout -> UNKNOWN -> reconcile, & concurrent step() ===")
    q_err = sched.submit(prompt_tokens=3, max_output_tokens=2)
    gpu.mode = "decline"
    rejects(StepDeclinedError, sched.step)
    assert sched.free_kv_blocks() == 4 and sched.verify_kv_invariant()

    gpu.mode = "timeout"
    rejects(StepOutcomeUnknownError, sched.step)
    (unk_step,) = sched.unknown_steps()
    rejects(StepInProgressError, sched.step)  # blocked until UNKNOWN step is reconciled
    # Reconcile as NOT executed -> rolls back blocks cleanly, sequence stays WAITING
    assert sched.reconcile_step(unk_step, None) is None
    assert not sched.unknown_steps() and sched.free_kv_blocks() == 4

    # Two concurrent step() calls at once: 2nd rejected with StepInProgressError, plus mid-step cancel
    gpu.mode = "slow"
    gpu.started.clear()
    gpu.release.clear()
    step_out: list[StepSummary | None] = []
    th = threading.Thread(target=lambda: step_out.append(sched.step()))
    th.start()
    assert gpu.started.wait(timeout=1.0)
    rejects(StepInProgressError, sched.step)
    sched.cancel(q_err.request_id)  # deferred cancel while mid-step
    gpu.release.set()
    th.join()
    assert sched.get_sequence(q_err.request_id).state is SeqState.CANCELLED
    assert sched.free_kv_blocks() == 4 and sched.verify_kv_invariant()

    print("Continuous Batching Scheduler verified!")
    _check_review_fixes()
