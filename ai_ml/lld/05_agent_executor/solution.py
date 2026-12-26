"""
LLM Agent Tool Executor - AI/ML Machine Coding Solution

Runs a bounded model-tool loop with typed argument validation, approval gates
for side-effecting tools, idempotency keys, hard step/token/time limits, and a
complete step-by-step execution trace. Models and tools here are local fakes.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum, auto
import hashlib
import json
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple
import uuid

Clock = Callable[[], float]


# --- Exceptions ---------------------------------------------------------------

class AgentError(Exception):
    """Base error for the agent executor."""


class ToolRegistrationError(AgentError):
    """Raised when a tool definition is invalid or already registered."""


class ToolValidationError(AgentError):
    """Raised when a tool does not exist or its arguments fail validation."""


class ApprovalDeniedError(AgentError):
    """Raised when a side-effecting tool is not approved to run."""


class LimitExceededError(AgentError):
    """Raised when a run hits its step, token, or wall-clock limit."""

    def __init__(self, message: str, run_result: RunResult) -> None:
        super().__init__(message)
        self.run_result = run_result


class StepLimitExceededError(LimitExceededError):
    pass


class TokenLimitExceededError(LimitExceededError):
    pass


class TimeoutExceededError(LimitExceededError):
    pass


# --- Value objects & run state ------------------------------------------------

class RunState(Enum):
    PENDING = auto()
    RUNNING = auto()
    COMPLETED = auto()
    LIMIT_EXCEEDED = auto()
    FAILED = auto()


class MessageRole(Enum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True)
class Message:
    role: MessageRole
    content: str
    tool_call_id: Optional[str] = None
    tool_name: Optional[str] = None


@dataclass(frozen=True)
class ArgSpec:
    name: str
    expected_type: type
    required: bool = True
    default: Any = None


@dataclass(frozen=True)
class ToolCall:
    """Command emitted by the model requesting a single tool invocation."""

    call_id: str
    tool_name: str
    arguments: Mapping[str, Any]
    idempotency_key: Optional[str] = None


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    tool_name: str
    ok: bool
    output: Any = None
    error: Optional[str] = None
    idempotency_key: Optional[str] = None
    replayed: bool = False


@dataclass(frozen=True)
class ModelResponse:
    tokens_used: int
    final_answer: Optional[str] = None
    tool_call: Optional[ToolCall] = None


@dataclass(frozen=True)
class TraceStep:
    step_index: int
    event: str
    detail: str
    tokens_used: int
    elapsed_s: float
    idempotency_key: Optional[str] = None


@dataclass(frozen=True)
class RunLimits:
    max_steps: int = 10
    max_tokens: int = 10_000
    max_duration_s: float = 30.0


@dataclass(frozen=True)
class RunResult:
    run_id: str
    state: RunState
    answer: Optional[str]
    steps_taken: int
    tokens_used: int
    elapsed_s: float
    trace: Tuple[TraceStep, ...]
    error: Optional[str] = None


ToolHandler = Callable[[Mapping[str, Any], Optional[str]], Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: Tuple[ArgSpec, ...]
    handler: ToolHandler
    has_side_effects: bool = False


ApprovalCallback = Callable[[ToolCall, ToolSpec], bool]


# --- Model protocol (Strategy) ------------------------------------------------

class AgentModel(Protocol):
    def next_step(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> ModelResponse: ...


# --- Tool registry & validation -----------------------------------------------

def _matches_type(value: Any, expected_type: type) -> bool:
    if expected_type is bool:
        return isinstance(value, bool)
    if expected_type is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, expected_type)


class ToolRegistry:
    """Thread-safe registry and validator for agent tools."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolSpec] = {}
        self._lock = threading.Lock()

    def register(self, spec: ToolSpec) -> None:
        if not spec.name:
            raise ToolRegistrationError("tool name must be non-empty")
        seen_args: set[str] = set()
        for arg in spec.args:
            if arg.name in seen_args:
                raise ToolRegistrationError(f"duplicate arg '{arg.name}' on tool '{spec.name}'")
            seen_args.add(arg.name)
        with self._lock:
            if spec.name in self._tools:
                raise ToolRegistrationError(f"tool '{spec.name}' is already registered")
            self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        with self._lock:
            spec = self._tools.get(name)
        if spec is None:
            raise ToolValidationError(f"unknown tool '{name}'")
        return spec

    def list_tools(self) -> Tuple[ToolSpec, ...]:
        with self._lock:
            return tuple(self._tools.values())

    @staticmethod
    def validate_arguments(spec: ToolSpec, raw_args: Mapping[str, Any]) -> Dict[str, Any]:
        if not isinstance(raw_args, Mapping):
            raise ToolValidationError(f"arguments for '{spec.name}' must be a mapping")
        by_name = {arg.name: arg for arg in spec.args}
        unknown = sorted(set(raw_args.keys()) - set(by_name.keys()))
        if unknown:
            raise ToolValidationError(f"unexpected argument(s) for '{spec.name}': {', '.join(unknown)}")

        validated: Dict[str, Any] = {}
        for arg in spec.args:
            if arg.name in raw_args:
                value = raw_args[arg.name]
                if not _matches_type(value, arg.expected_type):
                    raise ToolValidationError(
                        f"argument '{arg.name}' for '{spec.name}' expects "
                        f"{arg.expected_type.__name__}, got {type(value).__name__}"
                    )
                validated[arg.name] = value
            elif arg.required:
                raise ToolValidationError(f"missing required argument '{arg.name}' for '{spec.name}'")
            else:
                validated[arg.name] = arg.default
        return validated


# --- Idempotency store --------------------------------------------------------

class IdempotencyStore:
    """
    Caches results of completed side-effecting tool calls by idempotency key.
    Waiters for an in-flight key wait on a per-key Event without holding the store lock.
    """

    def __init__(self) -> None:
        self._completed: Dict[str, ToolResult] = {}
        self._in_flight: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def begin(self, key: str) -> Tuple[Optional[ToolResult], bool]:
        """Returns (cached_result, should_execute). Never holds the lock across execution."""
        while True:
            with self._lock:
                if key in self._completed:
                    return self._completed[key], False
                waiter = self._in_flight.get(key)
                if waiter is None:
                    self._in_flight[key] = threading.Event()
                    return None, True
            waiter.wait()

    def finish(self, key: str, result: Optional[ToolResult]) -> None:
        with self._lock:
            if result is not None:
                self._completed[key] = result
            event = self._in_flight.pop(key, None)
            if event is not None:
                event.set()


def derive_idempotency_key(run_id: str, call: ToolCall, args: Mapping[str, Any]) -> str:
    """
    A key from the model is only a hint. Models repeat values like "1", so the key is
    always scoped to the run, tool and arguments. Otherwise one user's action could be
    skipped and answered with another user's result.
    """
    hint = call.idempotency_key or call.call_id
    canonical = json.dumps([run_id, hint, call.tool_name, args], sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:24]


# --- Agent executor -----------------------------------------------------------

class AgentExecutor:
    """
    Drives the model -> tool -> observation loop with hard limits and tracing.
    Shared state locks are never held while calling the model, approval hook, or tools.
    """

    def __init__(
        self,
        model: AgentModel,
        registry: ToolRegistry,
        approval_callback: Optional[ApprovalCallback] = None,
        limits: Optional[RunLimits] = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self._model = model
        self._registry = registry
        self._approval_callback = approval_callback
        self._limits = limits or RunLimits()
        self._clock = clock
        self._idempotency = IdempotencyStore()
        self._runs: Dict[str, RunResult] = {}
        self._lock = threading.Lock()

    def get_run(self, run_id: str) -> Optional[RunResult]:
        with self._lock:
            return self._runs.get(run_id)

    def _save_run(self, result: RunResult) -> None:
        with self._lock:
            self._runs[result.run_id] = result

    def run(self, user_prompt: str, run_id: Optional[str] = None) -> RunResult:
        rid = run_id or uuid.uuid4().hex[:12]
        start_time = self._clock()
        messages: List[Message] = [Message(MessageRole.USER, user_prompt)]
        trace: List[TraceStep] = []
        tokens_used = 0
        steps_taken = 0

        def elapsed() -> float:
            return self._clock() - start_time

        def record(event: str, detail: str, idempotency_key: Optional[str] = None) -> None:
            trace.append(
                TraceStep(
                    step_index=steps_taken,
                    event=event,
                    detail=detail,
                    tokens_used=tokens_used,
                    elapsed_s=elapsed(),
                    idempotency_key=idempotency_key,
                )
            )

        def fail_limit(exc_cls: type[LimitExceededError], reason: str) -> None:
            record("limit_exceeded", reason)
            result = RunResult(
                run_id=rid,
                state=RunState.LIMIT_EXCEEDED,
                answer=None,
                steps_taken=steps_taken,
                tokens_used=tokens_used,
                elapsed_s=elapsed(),
                trace=tuple(trace),
                error=reason,
            )
            self._save_run(result)
            raise exc_cls(reason, result)

        self._save_run(RunResult(rid, RunState.RUNNING, None, 0, 0, 0.0, ()))
        record("run_started", user_prompt)

        while True:
            if elapsed() >= self._limits.max_duration_s:
                fail_limit(
                    TimeoutExceededError,
                    f"exceeded max_duration_s ({self._limits.max_duration_s}s)",
                )
            if steps_taken >= self._limits.max_steps:
                fail_limit(
                    StepLimitExceededError,
                    f"exceeded max_steps ({self._limits.max_steps})",
                )

            steps_taken += 1
            tools_snapshot = self._registry.list_tools()

            # Model call runs completely outside any lock.
            try:
                response = self._model.next_step(tuple(messages), tools_snapshot)
            except Exception as err:
                record("model_error", str(err))
                failed = RunResult(
                    run_id=rid,
                    state=RunState.FAILED,
                    answer=None,
                    steps_taken=steps_taken,
                    tokens_used=tokens_used,
                    elapsed_s=elapsed(),
                    trace=tuple(trace),
                    error=str(err),
                )
                self._save_run(failed)
                raise
            tokens_used += max(0, response.tokens_used)

            if tokens_used > self._limits.max_tokens:
                fail_limit(
                    TokenLimitExceededError,
                    f"exceeded max_tokens ({tokens_used} > {self._limits.max_tokens})",
                )
            if elapsed() >= self._limits.max_duration_s:
                fail_limit(
                    TimeoutExceededError,
                    f"exceeded max_duration_s ({self._limits.max_duration_s}s)",
                )

            if response.tool_call is None:
                answer = response.final_answer or ""
                messages.append(Message(MessageRole.ASSISTANT, answer))
                record("final_answer", answer)
                result = RunResult(
                    run_id=rid,
                    state=RunState.COMPLETED,
                    answer=answer,
                    steps_taken=steps_taken,
                    tokens_used=tokens_used,
                    elapsed_s=elapsed(),
                    trace=tuple(trace),
                )
                self._save_run(result)
                return result

            call = response.tool_call
            messages.append(
                Message(
                    role=MessageRole.ASSISTANT,
                    content=f"call:{call.tool_name}",
                    tool_call_id=call.call_id,
                    tool_name=call.tool_name,
                )
            )
            tool_result = self._execute_tool_call(
                rid, call, record, lambda: elapsed() >= self._limits.max_duration_s
            )
            observation = json.dumps(
                {
                    "ok": tool_result.ok,
                    "output": tool_result.output,
                    "error": tool_result.error,
                    "replayed": tool_result.replayed,
                },
                sort_keys=True,
                default=str,
            )
            messages.append(
                Message(
                    role=MessageRole.TOOL,
                    content=observation,
                    tool_call_id=call.call_id,
                    tool_name=call.tool_name,
                )
            )

    def _execute_tool_call(
        self,
        run_id: str,
        call: ToolCall,
        record: Callable[[str, str, Optional[str]], None],
        is_expired: Callable[[], bool],
    ) -> ToolResult:
        try:
            spec = self._registry.get(call.tool_name)
            validated = self._registry.validate_arguments(spec, call.arguments)
        except ToolValidationError as err:
            record("tool_validation_error", f"{call.tool_name}: {err}", call.idempotency_key)
            return ToolResult(call.call_id, call.tool_name, ok=False, error=str(err))

        idem_key: Optional[str] = None
        if spec.has_side_effects:
            idem_key = derive_idempotency_key(run_id, call, validated)
            approved = self._request_approval(call, spec, idem_key)
            if not approved:
                msg = f"approval denied for side-effecting tool '{spec.name}'"
                record("approval_denied", msg, idem_key)
                return ToolResult(
                    call.call_id,
                    spec.name,
                    ok=False,
                    error=msg,
                    idempotency_key=idem_key,
                )
            record("approval_granted", f"{spec.name} approved", idem_key)
            if is_expired():
                # A human may approve after the deadline. Do not act on a run that is already over.
                msg = f"run deadline passed while waiting for approval of '{spec.name}'"
                record("approval_too_late", msg, idem_key)
                return ToolResult(call.call_id, spec.name, ok=False, error=msg, idempotency_key=idem_key)

            cached, should_run = self._idempotency.begin(idem_key)
            if not should_run and cached is not None:
                replayed = ToolResult(
                    call_id=call.call_id,
                    tool_name=spec.name,
                    ok=cached.ok,
                    output=cached.output,
                    error=cached.error,
                    idempotency_key=idem_key,
                    replayed=True,
                )
                record("tool_replayed", f"{spec.name} replayed from idempotency store", idem_key)
                return replayed

            result_to_cache: Optional[ToolResult] = None
            try:
                # Tool runs outside all locks.
                output = spec.handler(validated, idem_key)
                result_to_cache = ToolResult(
                    call.call_id, spec.name, ok=True, output=output, idempotency_key=idem_key
                )
                record("tool_succeeded", f"{spec.name} -> {output}", idem_key)
                return result_to_cache
            except Exception as err:
                record("tool_error", f"{spec.name}: {err}", idem_key)
                return ToolResult(
                    call.call_id, spec.name, ok=False, error=str(err), idempotency_key=idem_key
                )
            finally:
                self._idempotency.finish(idem_key, result_to_cache)

        try:
            # Read-only tool runs outside all locks.
            output = spec.handler(validated, None)
            record("tool_succeeded", f"{spec.name} -> {output}", None)
            return ToolResult(call.call_id, spec.name, ok=True, output=output)
        except Exception as err:
            record("tool_error", f"{spec.name}: {err}", None)
            return ToolResult(call.call_id, spec.name, ok=False, error=str(err))

    def _request_approval(self, call: ToolCall, spec: ToolSpec, idem_key: str) -> bool:
        if self._approval_callback is None:
            return False  # fail closed when no approver is configured
        annotated_call = ToolCall(
            call_id=call.call_id,
            tool_name=call.tool_name,
            arguments=call.arguments,
            idempotency_key=idem_key,
        )
        try:
            return bool(self._approval_callback(annotated_call, spec))
        except Exception:
            return False  # denied, or the approval system is broken: fail closed either way


# --- Scripted fake model ------------------------------------------------------

class ScriptedModel:
    """Deterministic fake model driven by a step function or a fixed script."""

    def __init__(
        self,
        steps: Optional[Sequence[ModelResponse]] = None,
        responder: Optional[Callable[[Sequence[Message]], ModelResponse]] = None,
    ) -> None:
        self._steps = list(steps or [])
        self._responder = responder
        self._cursor = 0
        self._lock = threading.Lock()

    def next_step(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> ModelResponse:
        if self._responder is not None:
            return self._responder(messages)
        with self._lock:
            idx = self._cursor
            self._cursor += 1
        return self._steps[idx]


# --- Self-check ---------------------------------------------------------------

if __name__ == "__main__":
    print("=== 1. Success with two tools (read-only + approved side effect with idempotency key) ===")
    refund_keys: List[Optional[str]] = []

    def lookup_order(args: Mapping[str, Any], _key: Optional[str]) -> Dict[str, Any]:
        return {"order_id": args["order_id"], "amount_cents": 4200}

    def issue_refund(args: Mapping[str, Any], idempotency_key: Optional[str]) -> Dict[str, Any]:
        refund_keys.append(idempotency_key)
        return {"refunded_order": args["order_id"], "amount_cents": args["amount_cents"]}

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="lookup_order",
            description="Fetch order details",
            args=(ArgSpec("order_id", str),),
            handler=lookup_order,
            has_side_effects=False,
        )
    )
    registry.register(
        ToolSpec(
            name="issue_refund",
            description="Refund an order",
            args=(ArgSpec("order_id", str), ArgSpec("amount_cents", int)),
            handler=issue_refund,
            has_side_effects=True,
        )
    )

    seen_approvals: List[Tuple[str, Optional[str]]] = []

    def approve_all(call: ToolCall, spec: ToolSpec) -> bool:
        seen_approvals.append((spec.name, call.idempotency_key))
        return True

    model = ScriptedModel(
        steps=[
            ModelResponse(20, tool_call=ToolCall("c1", "lookup_order", {"order_id": "ord-9"})),
            ModelResponse(
                25,
                tool_call=ToolCall(
                    "c2",
                    "issue_refund",
                    {"order_id": "ord-9", "amount_cents": 4200},
                    idempotency_key="refund-ord-9",
                ),
            ),
            # Duplicate side-effect call with the same idempotency key must replay without re-running.
            ModelResponse(
                15,
                tool_call=ToolCall(
                    "c3",
                    "issue_refund",
                    {"order_id": "ord-9", "amount_cents": 4200},
                    idempotency_key="refund-ord-9",
                ),
            ),
            ModelResponse(10, final_answer="Refunded order ord-9 for 4200 cents."),
        ]
    )
    executor = AgentExecutor(model, registry, approval_callback=approve_all)
    result = executor.run("Refund ord-9", run_id="run-1")
    assert result.state is RunState.COMPLETED
    assert result.answer == "Refunded order ord-9 for 4200 cents."
    assert result.steps_taken == 4 and result.tokens_used == 70
    assert len(refund_keys) == 1  # executed once, replayed on duplicate key
    assert seen_approvals[0] == ("issue_refund", refund_keys[0])
    assert any(s.event == "tool_replayed" and s.idempotency_key == refund_keys[0] for s in result.trace)
    assert executor.get_run("run-1") == result

    print("=== 2. Unknown tool, bad arguments, and a raising tool are all recoverable ===")
    def flaky_tool(args: Mapping[str, Any], _key: Optional[str]) -> str:
        if args["fail"]:
            raise RuntimeError("downstream timeout")
        return "recovered"

    registry.register(
        ToolSpec(
            name="flaky",
            description="Fails when requested",
            args=(ArgSpec("fail", bool), ArgSpec("count", int, required=False, default=1)),
            handler=flaky_tool,
        )
    )

    observed_errors: List[str] = []

    def recovery_script(messages: Sequence[Message]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.role is MessageRole.TOOL]
        if tool_msgs:
            payload = json.loads(tool_msgs[-1].content)
            if not payload["ok"]:
                observed_errors.append(payload["error"])
        turn = len(tool_msgs)
        if turn == 0:
            return ModelResponse(10, tool_call=ToolCall("e1", "does_not_exist", {}))
        if turn == 1:
            # Passing bool where int is expected must be rejected by strict type validation.
            return ModelResponse(10, tool_call=ToolCall("e2", "flaky", {"fail": True, "count": True}))
        if turn == 2:
            return ModelResponse(10, tool_call=ToolCall("e3", "flaky", {"fail": True}))
        if turn == 3:
            return ModelResponse(10, tool_call=ToolCall("e4", "flaky", {"fail": False}))
        return ModelResponse(10, final_answer="All errors handled and recovered.")

    res = AgentExecutor(ScriptedModel(responder=recovery_script), registry).run("Try tools")
    assert res.state is RunState.COMPLETED
    assert res.answer == "All errors handled and recovered."
    assert len(observed_errors) == 3
    assert "unknown tool" in observed_errors[0]
    assert "expects int, got bool" in observed_errors[1]
    assert "downstream timeout" in observed_errors[2]

    print("=== 3. Step, token, and time limits stop runaway loops ===")
    endless = ScriptedModel(
        responder=lambda _msgs: ModelResponse(5, tool_call=ToolCall("loop", "lookup_order", {"order_id": "1"}))
    )
    try:
        AgentExecutor(endless, registry, limits=RunLimits(max_steps=3)).run("Loop forever")
        raise AssertionError("expected StepLimitExceededError")
    except StepLimitExceededError as err:
        assert err.run_result.state is RunState.LIMIT_EXCEEDED
        assert err.run_result.steps_taken == 3
        assert err.run_result.trace[-1].event == "limit_exceeded"

    try:
        AgentExecutor(endless, registry, limits=RunLimits(max_steps=10, max_tokens=12)).run("Too many tokens")
        raise AssertionError("expected TokenLimitExceededError")
    except TokenLimitExceededError as err:
        assert err.run_result.state is RunState.LIMIT_EXCEEDED
        assert err.run_result.tokens_used == 15

    fake_now = [0.0]

    def ticking_model(_msgs: Sequence[Message]) -> ModelResponse:
        fake_now[0] += 2.0
        return ModelResponse(1, tool_call=ToolCall("t", "lookup_order", {"order_id": "1"}))

    try:
        AgentExecutor(
            ScriptedModel(responder=ticking_model),
            registry,
            limits=RunLimits(max_steps=10, max_duration_s=3.5),
            clock=lambda: fake_now[0],
        ).run("Slow run")
        raise AssertionError("expected TimeoutExceededError")
    except TimeoutExceededError as err:
        assert err.run_result.state is RunState.LIMIT_EXCEEDED
        assert err.run_result.elapsed_s >= 3.5

    print("=== 4. Denied approval means side-effecting tool never runs ===")
    delete_calls = [0]

    def delete_account(args: Mapping[str, Any], _key: Optional[str]) -> str:
        delete_calls[0] += 1
        return f"deleted {args['user_id']}"

    registry.register(
        ToolSpec(
            name="delete_account",
            description="Permanently delete a user",
            args=(ArgSpec("user_id", str),),
            handler=delete_account,
            has_side_effects=True,
        )
    )

    def after_denial(messages: Sequence[Message]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.role is MessageRole.TOOL]
        if not tool_msgs:
            return ModelResponse(10, tool_call=ToolCall("d1", "delete_account", {"user_id": "u-7"}))
        payload = json.loads(tool_msgs[-1].content)
        assert not payload["ok"] and "approval denied" in payload["error"]
        return ModelResponse(10, final_answer="Account was not deleted because approval was denied.")

    denied_res = AgentExecutor(
        ScriptedModel(responder=after_denial),
        registry,
        approval_callback=lambda _call, _spec: False,
    ).run("Delete u-7")
    assert delete_calls[0] == 0
    assert denied_res.state is RunState.COMPLETED
    assert any(s.event == "approval_denied" and s.idempotency_key is not None for s in denied_res.trace)

    # Fail closed when approval_callback is omitted.
    no_approver_res = AgentExecutor(ScriptedModel(responder=after_denial), registry).run("Delete u-7")
    assert delete_calls[0] == 0
    assert no_approver_res.state is RunState.COMPLETED

    print("=== 5. Locks are not held while tools execute ===")
    started_slow = threading.Event()
    release_slow = threading.Event()
    fast_finished_while_slow_blocked = False

    def slow_tool(_args: Mapping[str, Any], _key: Optional[str]) -> str:
        started_slow.set()
        assert release_slow.wait(timeout=2.0)
        return "slow-done"

    def fast_tool(_args: Mapping[str, Any], _key: Optional[str]) -> str:
        return "fast-done"

    conc_registry = ToolRegistry()
    conc_registry.register(ToolSpec("slow", "blocks", (), slow_tool))
    conc_registry.register(ToolSpec("fast", "instant", (), fast_tool))

    def per_prompt_model(messages: Sequence[Message]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.role is MessageRole.TOOL]
        if tool_msgs:
            return ModelResponse(1, final_answer=json.loads(tool_msgs[-1].content)["output"])
        tool_name = messages[0].content
        return ModelResponse(1, tool_call=ToolCall(f"c-{tool_name}", tool_name, {}))

    shared_exec = AgentExecutor(ScriptedModel(responder=per_prompt_model), conc_registry)
    slow_out: List[RunResult] = []
    t_slow = threading.Thread(target=lambda: slow_out.append(shared_exec.run("slow")))
    t_slow.start()
    assert started_slow.wait(timeout=2.0)
    fast_res = shared_exec.run("fast")
    fast_finished_while_slow_blocked = fast_res.answer == "fast-done"
    release_slow.set()
    t_slow.join(timeout=2.0)
    assert fast_finished_while_slow_blocked and slow_out[0].answer == "slow-done"

    print("=== 6. Keys never collide across runs or tools; approval problems fail closed ===")
    sent: List[str] = []
    mail_registry = ToolRegistry()
    for tool in ("email", "sms"):
        mail_registry.register(
            ToolSpec(tool, "send", (ArgSpec("to", str),),
                     lambda args, _key, tool=tool: sent.append(f"{tool}:{args['to']}"), has_side_effects=True)
        )

    def send(tool: str, to: str) -> ModelResponse:
        return ModelResponse(1, tool_call=ToolCall("1", tool, {"to": to}, idempotency_key="1"))

    done = ModelResponse(1, final_answer="done")
    mailer = AgentExecutor(
        ScriptedModel([send("email", "ann"), send("sms", "ann"), done, send("email", "bob"), done]),
        mail_registry,
        approval_callback=lambda _call, _spec: True,
    )
    mailer.run("first user")
    mailer.run("second user")
    assert sent == ["email:ann", "sms:ann", "email:bob"]

    def broken_approver(_call: ToolCall, _spec: ToolSpec) -> bool:
        raise RuntimeError("approval service is down")

    sent.clear()
    res = AgentExecutor(ScriptedModel([send("email", "ann"), done]), mail_registry, broken_approver).run("x")
    assert res.state is RunState.COMPLETED and sent == []

    late_clock = [0.0]

    def late_approver(_call: ToolCall, _spec: ToolSpec) -> bool:
        late_clock[0] = 100.0
        return True

    try:
        AgentExecutor(ScriptedModel([send("email", "ann"), done]), mail_registry, late_approver,
                      clock=lambda: late_clock[0]).run("x")
        raise AssertionError("expected TimeoutExceededError")
    except TimeoutExceededError:
        assert sent == []

    print("Agent tool executor verified!")
