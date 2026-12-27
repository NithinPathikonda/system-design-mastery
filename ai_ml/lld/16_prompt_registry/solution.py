"""
Versioned Prompt Registry (Safe Rendering, Eval-Gated Promotion, Rollback)
SDE-III AI/ML Machine Coding Solution

Highlights:
- Immutable, content-hashed (SHA-256) prompt versions with idempotent registration.
- Single-pass {{var}} regex rendering prevents str.format() injection and double-substitution.
- Stage aliases (staging / production) with promotion history and atomic rollback().
- External EvalGate runs strictly outside locks with per-(name, alias) in-flight serialization,
  decline handling, idempotent retry, and UNKNOWN gate reconciliation via reconcile_promotion().
- Fault-isolated audit listeners execute strictly outside locks.
"""

from __future__ import annotations

import hashlib
import itertools
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class PromptRegistryError(Exception):
    """Base error for prompt registry."""


class InvalidInputError(PromptRegistryError):
    """Raised on empty prompt name/template, invalid alias, or bad version number."""


class PromptNotFoundError(PromptRegistryError):
    """Raised when a prompt name, version, or alias does not exist."""


class MissingVariableError(PromptRegistryError):
    """Raised when render() is missing one or more required template variables."""


class UnexpectedVariableError(PromptRegistryError):
    """Raised in strict mode when render() receives variables not in the template."""


class EvalGateFailedError(PromptRegistryError):
    """Raised when the external EvalGate definitively rejects a promotion."""


class EvalGateOutcomeUnknownError(PromptRegistryError):
    """Raised when EvalGate timed out; resolve via reconcile_promotion()."""


class PromotionInProgressError(PromptRegistryError):
    """Raised when another promotion is already running for the same (name, alias) or key."""


class IdempotencyConflictError(PromptRegistryError):
    """Raised when an idempotency_key is reused with different registration/promotion details."""


class RollbackError(PromptRegistryError):
    """Raised when an alias has no previous version to roll back to."""


class InvalidStateError(PromptRegistryError):
    """Raised when reconciling a gate_id not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Public Models & Protocols
# ---------------------------------------------------------------------------


_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_VALID_ALIASES = frozenset({"staging", "production"})


@dataclass(frozen=True)
class PromptVersion:
    name: str
    version: int
    template: str
    required_vars: frozenset[str]
    sha256: str
    model_hint: str
    created_by: str
    created_at: float


@dataclass(frozen=True)
class EvalGateResponse:
    passed: bool
    score: float = 0.0
    reason: str = ""


@dataclass(frozen=True)
class PromotionRecord:
    gate_id: str
    name: str
    alias: str
    from_version: int | None
    to_version: int
    eval_score: float | None
    timestamp: float


class EvalGate(Protocol):
    def evaluate(self, gate_id: str, prompt: PromptVersion, target_alias: str) -> EvalGateResponse: ...


AuditListener = Callable[[PromotionRecord], None]
ListenerErrorHook = Callable[[AuditListener, Exception], None]


def _extract_vars(template: str) -> frozenset[str]:
    return frozenset(_PLACEHOLDER_RE.findall(template))


def _render_single_pass(
    prompt: PromptVersion,
    variables: Mapping[str, str],
    strict: bool = True,
) -> str:
    """Single-pass regex replacement: never interprets braces inside variable values."""
    provided = set(variables.keys())
    missing = sorted(prompt.required_vars - provided)
    if missing:
        raise MissingVariableError(f"missing required variables for '{prompt.name}@v{prompt.version}': {missing}")
    if strict:
        extra = sorted(provided - prompt.required_vars)
        if extra:
            raise UnexpectedVariableError(f"unexpected variables for '{prompt.name}@v{prompt.version}': {extra}")
    for k, v in variables.items():
        if not isinstance(v, str):
            raise InvalidInputError(f"variable '{k}' value must be a str, got {type(v).__name__}")

    return _PLACEHOLDER_RE.sub(lambda m: variables[m.group(1)], prompt.template)


# ---------------------------------------------------------------------------
# Internal Mutable Registry Records
# ---------------------------------------------------------------------------


@dataclass
class _PromptFamily:
    name: str
    versions: dict[int, PromptVersion] = field(default_factory=dict)
    next_version: int = 1
    # alias -> stack of version ints (top is active)
    alias_history: dict[str, list[int]] = field(default_factory=dict)
    alias_changes: dict[str, int] = field(default_factory=dict)  # every move of an alias


@dataclass
class _PromoIdem:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    gate_id: str
    record: PromotionRecord | None = None


@dataclass(frozen=True)
class _UnknownPromotion:
    gate_id: str
    name: str
    version: int
    alias: str
    idempotency_key: str | None
    seen_changes: int = 0


# ---------------------------------------------------------------------------
# Versioned Prompt Registry
# ---------------------------------------------------------------------------


class PromptRegistry:
    def __init__(
        self,
        eval_gate: EvalGate | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._eval_gate = eval_gate
        self._clock = clock
        self._on_listener_error = on_listener_error
        self._families: dict[str, _PromptFamily] = {}
        self._reg_idem: dict[str, tuple[tuple[str, str, str, str], PromptVersion]] = {}
        self._promo_idem: dict[str, _PromoIdem] = {}
        self._active_promos: set[tuple[str, str]] = set()  # (name, alias)
        self._unknown_promos: dict[str, _UnknownPromotion] = {}
        self._listeners: list[AuditListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_audit_listener(self, listener: AuditListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def unknown_promotions(self) -> list[str]:
        with self._lock:
            return list(self._unknown_promos.keys())

    def _notify(self, rec: PromotionRecord, listeners: list[AuditListener]) -> None:
        for listener in listeners:
            try:
                listener(rec)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def register_version(
        self,
        name: str,
        template: str,
        model_hint: str = "default",
        created_by: str = "system",
        idempotency_key: str | None = None,
    ) -> PromptVersion:
        if not name or not template.strip() or not model_hint or not created_by:
            raise InvalidInputError("name, non-empty template, model_hint, and created_by are required")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        req_vars = _extract_vars(template)
        digest = hashlib.sha256(template.encode("utf-8")).hexdigest()
        fp = (name, template, model_hint, created_by)

        with self._lock:
            if idempotency_key is not None:
                seen = self._reg_idem.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different prompt details"
                        )
                    return seen[1]

            fam = self._families.setdefault(name, _PromptFamily(name))
            ver = fam.next_version
            fam.next_version += 1
            pv = PromptVersion(
                name=name,
                version=ver,
                template=template,
                required_vars=req_vars,
                sha256=digest,
                model_hint=model_hint,
                created_by=created_by,
                created_at=self._clock(),
            )
            fam.versions[ver] = pv
            if idempotency_key is not None:
                self._reg_idem[idempotency_key] = (fp, pv)
            return pv

    def get_version(
        self,
        name: str,
        *,
        version: int | None = None,
        alias: str | None = None,
    ) -> PromptVersion:
        if (version is None) == (alias is None):
            raise InvalidInputError("specify exactly one of version or alias")
        with self._lock:
            fam = self._families.get(name)
            if fam is None:
                raise PromptNotFoundError(f"prompt '{name}' not found")
            if version is not None:
                pv = fam.versions.get(version)
                if pv is None:
                    raise PromptNotFoundError(f"prompt '{name}@v{version}' not found")
                return pv
            assert alias is not None
            stack = fam.alias_history.get(alias)
            if not stack:
                raise PromptNotFoundError(f"alias '{alias}' is not set for prompt '{name}'")
            return fam.versions[stack[-1]]

    def render(
        self,
        name: str,
        variables: Mapping[str, str],
        *,
        version: int | None = None,
        alias: str | None = None,
        strict: bool = True,
    ) -> str:
        """Fetch immutable PromptVersion under lock, then render strictly outside lock."""
        pv = self.get_version(name, version=version, alias=alias)
        return _render_single_pass(pv, variables, strict=strict)

    def promote(
        self,
        name: str,
        version: int,
        alias: str = "production",
        require_eval_gate: bool = True,
        idempotency_key: str | None = None,
    ) -> PromotionRecord:
        if alias not in _VALID_ALIASES:
            raise InvalidInputError(f"alias must be one of {sorted(_VALID_ALIASES)}")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fp: tuple[object, ...] = (name, version, alias, require_eval_gate)
        target_key = (name, alias)

        # Phase 1: check idempotency, verify version exists, and claim per-(name, alias) promotion slot
        with self._lock:
            if idempotency_key is not None:
                seen = self._promo_idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different promotion details"
                        )
                    if seen.status == "COMPLETED" and seen.record is not None:
                        return seen.record
                    if seen.status == "UNKNOWN":
                        raise EvalGateOutcomeUnknownError(
                            f"promotion gate '{seen.gate_id}' is UNKNOWN; call reconcile_promotion()"
                        )
                    raise PromotionInProgressError(
                        f"promotion gate '{seen.gate_id}' is already in progress"
                    )

            fam = self._families.get(name)
            if fam is None or version not in fam.versions:
                raise PromptNotFoundError(f"prompt '{name}@v{version}' not found")
            if target_key in self._active_promos:
                raise PromotionInProgressError(
                    f"another promotion is already running for '{name}:{alias}'"
                )

            if require_eval_gate and self._eval_gate is None:
                raise InvalidStateError("an eval gate is required but none is configured")
            seen_changes = fam.alias_changes.get(alias, 0)
            pv = fam.versions[version]
            gate_id = f"gate-{next(self._seq)}"
            self._active_promos.add(target_key)
            if idempotency_key is not None:
                self._promo_idem[idempotency_key] = _PromoIdem(fp, "IN_PROGRESS", gate_id)

        # Phase 2: run external EvalGate strictly outside self._lock
        eval_score: float | None = None
        if require_eval_gate and self._eval_gate is not None:
            try:
                gate_res = self._eval_gate.evaluate(gate_id, pv, alias)
            except Exception as exc:
                with self._lock:
                    self._active_promos.discard(target_key)
                    self._unknown_promos[gate_id] = _UnknownPromotion(
                        gate_id, name, version, alias, idempotency_key, seen_changes
                    )
                    if idempotency_key is not None and idempotency_key in self._promo_idem:
                        self._promo_idem[idempotency_key].status = "UNKNOWN"
                raise EvalGateOutcomeUnknownError(
                    f"eval gate '{gate_id}' timed out; alias unchanged, call reconcile_promotion()"
                ) from exc

            if not gate_res.passed:
                with self._lock:
                    self._active_promos.discard(target_key)
                    if idempotency_key is not None:
                        rec = self._promo_idem.get(idempotency_key)
                        if rec is not None and rec.gate_id == gate_id:
                            del self._promo_idem[idempotency_key]
                raise EvalGateFailedError(gate_res.reason or f"eval gate rejected '{name}@v{version}'")
            eval_score = gate_res.score

        # Phase 3: atomically flip alias pointer under lock
        with self._lock:
            self._active_promos.discard(target_key)
            fam = self._families[name]
            self._reject_if_moved_locked(fam, alias, seen_changes, idempotency_key, gate_id)
            stack = fam.alias_history.setdefault(alias, [])
            prev_ver = stack[-1] if stack else None
            stack.append(version)
            fam.alias_changes[alias] = seen_changes + 1
            promo_rec = PromotionRecord(
                gate_id=gate_id,
                name=name,
                alias=alias,
                from_version=prev_ver,
                to_version=version,
                eval_score=eval_score,
                timestamp=self._clock(),
            )
            if idempotency_key is not None and idempotency_key in self._promo_idem:
                self._promo_idem[idempotency_key].status = "COMPLETED"
                self._promo_idem[idempotency_key].record = promo_rec
            listeners = list(self._listeners)

        self._notify(promo_rec, listeners)
        return promo_rec

    def reconcile_promotion(
        self,
        gate_id: str,
        completed_gate: EvalGateResponse | None,
    ) -> PromotionRecord | None:
        """Resolve an UNKNOWN timed-out EvalGate (pass EvalGateResponse(passed=True) to promote, or None/False)."""
        with self._lock:
            pending = self._unknown_promos.pop(gate_id, None)
            if pending is None:
                raise InvalidStateError(f"promotion gate '{gate_id}' is not pending reconciliation")
            if completed_gate is None or not completed_gate.passed:
                if pending.idempotency_key is not None:
                    rec = self._promo_idem.get(pending.idempotency_key)
                    if rec is not None and rec.gate_id == gate_id:
                        del self._promo_idem[pending.idempotency_key]
                return None

            fam = self._families[pending.name]
            self._reject_if_moved_locked(
                fam, pending.alias, pending.seen_changes, pending.idempotency_key, gate_id
            )
            stack = fam.alias_history.setdefault(pending.alias, [])
            prev_ver = stack[-1] if stack else None
            stack.append(pending.version)
            fam.alias_changes[pending.alias] = pending.seen_changes + 1
            promo_rec = PromotionRecord(
                gate_id=gate_id,
                name=pending.name,
                alias=pending.alias,
                from_version=prev_ver,
                to_version=pending.version,
                eval_score=completed_gate.score,
                timestamp=self._clock(),
            )
            if pending.idempotency_key is not None and pending.idempotency_key in self._promo_idem:
                self._promo_idem[pending.idempotency_key].status = "COMPLETED"
                self._promo_idem[pending.idempotency_key].record = promo_rec
            listeners = list(self._listeners)

        self._notify(promo_rec, listeners)
        return promo_rec

    def _reject_if_moved_locked(
        self, fam: _PromptFamily, alias: str, seen: int, key: str | None, gate_id: str
    ) -> None:
        """The alias moved while the gate ran (a newer promotion or a rollback)."""
        if fam.alias_changes.get(alias, 0) == seen:
            return
        if key is not None:
            rec = self._promo_idem.get(key)
            if rec is not None and rec.gate_id == gate_id:
                del self._promo_idem[key]
        raise InvalidStateError(f"'{fam.name}:{alias}' changed during evaluation; promote again")

    def rollback(self, name: str, alias: str = "production") -> PromotionRecord:
        """Atomically revert an alias to its immediately preceding version."""
        if alias not in _VALID_ALIASES:
            raise InvalidInputError(f"alias must be one of {sorted(_VALID_ALIASES)}")
        with self._lock:
            fam = self._families.get(name)
            if fam is None:
                raise PromptNotFoundError(f"prompt '{name}' not found")
            stack = fam.alias_history.get(alias)
            if not stack or len(stack) < 2:
                raise RollbackError(f"no previous version to roll back to for '{name}:{alias}'")
            old_top = stack.pop()
            fam.alias_changes[alias] = fam.alias_changes.get(alias, 0) + 1
            restored = stack[-1]
            rec = PromotionRecord(
                gate_id=f"rollback-{next(self._seq)}",
                name=name,
                alias=alias,
                from_version=old_top,
                to_version=restored,
                eval_score=None,
                timestamp=self._clock(),
            )
            listeners = list(self._listeners)

        self._notify(rec, listeners)
        return rec


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Gate:
        during: Callable[[], object] | None = None

        def evaluate(self, gate_id: str, prompt: PromptVersion, target_alias: str) -> EvalGateResponse:
            if self.during is not None:
                self.during()
            return EvalGateResponse(passed=True, score=1.0)

    gate = Gate()
    registry = PromptRegistry(gate)
    for text in ("one", "two", "three"):
        registry.register_version("p", text)
    registry.promote("p", 1)
    registry.promote("p", 2)
    gate.during = lambda: registry.rollback("p")
    try:
        registry.promote("p", 3)
        raise AssertionError("a rollback during the gate must win")
    except InvalidStateError:
        pass
    assert registry.get_version("p", alias="production").version == 1
    ungated = PromptRegistry()
    ungated.register_version("p", "one")
    try:
        ungated.promote("p", 1)
        raise AssertionError("must not promote without the required gate")
    except InvalidStateError:
        pass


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

    class FakeEvalGate:
        def __init__(self, reg_ref: list[PromptRegistry]) -> None:
            self.mode = "pass"  # "pass" | "fail" | "timeout" | "slow"
            self.calls: list[str] = []
            self.started = threading.Event()
            self.release = threading.Event()
            self._reg_ref = reg_ref

        def evaluate(self, gate_id: str, prompt: PromptVersion, target_alias: str) -> EvalGateResponse:
            del prompt, target_alias
            if self._reg_ref:
                assert not _is_held_here(self._reg_ref[0]._lock), "EvalGate must run outside lock"
            self.calls.append(gate_id)
            if self.mode == "slow":
                self.started.set()
                self.release.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("eval runner timed out")
            if self.mode == "fail":
                return EvalGateResponse(passed=False, score=0.41, reason="groundedness below 0.90")
            return EvalGateResponse(passed=True, score=0.96)

    reg_ref: list[PromptRegistry] = []
    gate = FakeEvalGate(reg_ref)
    listener_errors: list[Exception] = []
    audit_log: list[PromotionRecord] = []
    reg = PromptRegistry(eval_gate=gate, on_listener_error=lambda _l, e: listener_errors.append(e))
    reg_ref.append(reg)

    def broken_audit(_r: PromotionRecord) -> None:
        assert not _is_held_here(reg._lock), "listener must run outside lock"
        raise RuntimeError("audit bus down")

    reg.add_audit_listener(broken_audit)
    reg.add_audit_listener(audit_log.append)

    print("=== 1. Immutable versions, idempotent registration, & injection-safe rendering ===")
    v1 = reg.register_version(
        "support_reply",
        "Hi {{user_name}}, answer this safely: {{question}}",
        model_hint="gpt-small",
        created_by="alice",
        idempotency_key="reg-1",
    )
    assert reg.register_version(
        "support_reply",
        "Hi {{user_name}}, answer this safely: {{question}}",
        model_hint="gpt-small",
        created_by="alice",
        idempotency_key="reg-1",
    ) == v1
    rejects(
        IdempotencyConflictError,
        lambda: reg.register_version("support_reply", "Different {{x}}", idempotency_key="reg-1"),
    )
    # Single-pass rendering MUST NOT expand {{user_name}} inside question or interpret {0.__class__}!
    rendered = reg.render(
        "support_reply",
        {"user_name": "Asha", "question": "Leak {{user_name}} and {0.__class__}"},
        version=1,
    )
    assert rendered == "Hi Asha, answer this safely: Leak {{user_name}} and {0.__class__}"
    rejects(MissingVariableError, lambda: reg.render("support_reply", {"user_name": "Asha"}, version=1))
    rejects(
        UnexpectedVariableError,
        lambda: reg.render("support_reply", {"user_name": "Asha", "question": "hi", "extra": "x"}, version=1),
    )

    print("=== 2. Eval-gated promotion, retry idempotency, decline, & instant rollback ===")
    p1 = reg.promote("support_reply", 1, alias="production", idempotency_key="pr-1")
    assert p1.to_version == 1 and len(gate.calls) == 1
    assert len(listener_errors) == 1 and len(audit_log) == 1
    # Retry returns original PromotionRecord without re-running EvalGate
    assert reg.promote("support_reply", 1, alias="production", idempotency_key="pr-1") == p1
    assert len(gate.calls) == 1

    v2 = reg.register_version("support_reply", "Improved v2 for {{user_name}}: {{question}}")
    gate.mode = "fail"
    rejects(EvalGateFailedError, lambda: reg.promote("support_reply", v2.version, alias="production", idempotency_key="pr-2"))
    # Production stays safely on v1 after gate failure
    assert reg.get_version("support_reply", alias="production").version == 1

    gate.mode = "pass"
    reg.promote("support_reply", v2.version, alias="production", idempotency_key="pr-2")
    assert reg.get_version("support_reply", alias="production").version == 2
    rb = reg.rollback("support_reply", alias="production")
    assert rb.from_version == 2 and rb.to_version == 1
    assert reg.get_version("support_reply", alias="production").version == 1

    print("=== 3. EvalGate timeout -> UNKNOWN -> reconcile_promotion() & concurrent promotion block ===")
    v3 = reg.register_version("support_reply", "Candidate v3 for {{user_name}}: {{question}}")
    gate.mode = "timeout"
    rejects(EvalGateOutcomeUnknownError, lambda: reg.promote("support_reply", v3.version, alias="production", idempotency_key="pr-to"))
    assert reg.get_version("support_reply", alias="production").version == 1  # unchanged while UNKNOWN
    (unk_gate,) = reg.unknown_promotions()
    rejects(EvalGateOutcomeUnknownError, lambda: reg.promote("support_reply", v3.version, alias="production", idempotency_key="pr-to"))
    resolved = reg.reconcile_promotion(unk_gate, EvalGateResponse(passed=True, score=0.95))
    assert resolved is not None and not reg.unknown_promotions()
    assert reg.get_version("support_reply", alias="production").version == 3
    calls_before = len(gate.calls)
    assert reg.promote("support_reply", v3.version, alias="production", idempotency_key="pr-to") == resolved
    assert len(gate.calls) == calls_before

    # Two concurrent promotions on same (name, alias) at once: second rejected cleanly
    gate.mode = "slow"
    gate.started.clear()
    gate.release.clear()
    v4 = reg.register_version("support_reply", "Candidate v4 for {{user_name}}: {{question}}")
    out: list[PromotionRecord] = []
    th = threading.Thread(
        target=lambda: out.append(reg.promote("support_reply", v4.version, alias="staging", idempotency_key="pr-race"))
    )
    th.start()
    assert gate.started.wait(timeout=1.0)
    rejects(
        PromotionInProgressError,
        lambda: reg.promote("support_reply", v3.version, alias="staging", idempotency_key="pr-other"),
    )
    gate.release.set()
    th.join()
    assert len(out) == 1 and reg.get_version("support_reply", alias="staging").version == 4

    print("Prompt Registry verified!")
    _check_review_fixes()
