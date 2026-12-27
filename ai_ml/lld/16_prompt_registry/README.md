# AI/ML Machine Coding: Versioned Prompt Registry
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Register immutable, content-hashed (`SHA-256`) prompt template versions with automatic `{{variable}}` placeholder extraction and idempotent registration.
- Render templates safely in a **single pass** (preventing both Python `str.format()` attribute-traversal injection and recursive double-substitution of user values containing `{{other_var}}`), enforcing required variables and optional strict extra-variable checks.
- Manage mutable stage aliases (`staging`, `production`) pointing to immutable versions, with full promotion history and instant `rollback()`.
- Gate promotions behind an optional external `EvalGate` (automated regression suite) with timeout, decline, retry, concurrent-promotion protection, and `UNKNOWN` gate reconciliation.
- Notify promotion/rollback listeners outside locks with full exception isolation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Zero locks during external calls**: `EvalGate.evaluate()` and audit listeners run strictly outside the registry lock.
- **Injection-safe rendering**: user values containing `{0.__class__}` or `{{secret}}` are treated purely as literal text.
- **No concurrent promotion races**: at most one promotion per `(prompt_name, alias)` may be in flight at once (`PromotionInProgressError`), preventing an older slow eval gate from overwriting a newer promotion.
- **External call resilience**: tested for `EvalGate` decline (alias unchanged), `EvalGate` timeout -> `UNKNOWN` -> `reconcile_promotion()`, idempotent retry without re-running evals, and two concurrent promotions at once.

---

## 3. Recommended Design Patterns
- **Immutable Version + Mutable Alias Pointer**: versions never mutate once published; `promote()` and `rollback()` atomically move alias pointers.
- **Strategy / Gate Protocol**: pluggable `EvalGate` decouples evaluation infrastructure from prompt storage.
- **Observer Pattern**: fault-isolated audit listeners notified lock-free after alias commits.

---

## 4. What the Self-Check Must Prove
- Immutable versioning, `SHA-256` digests, idempotent `register_version()`, and safe single-pass rendering (user value `"{{other}} {0.__class__}"` is NOT expanded or evaluated).
- Missing required variable raises `MissingVariableError`; unexpected extra variable raises `UnexpectedVariableError` in strict mode.
- Eval-gated promotion runs outside the lock; decline leaves `production` on the previous version; `rollback()` restores the prior version atomically.
- External `EvalGate` checks: timeout -> `UNKNOWN` -> `reconcile_promotion()` (resolving both pass and fail), idempotent retry without re-running gate, and two concurrent promotions on the same `(name, alias)` rejected cleanly.
- Crashing audit listener does not fail `promote()` or `rollback()`.
- A rollback or newer promotion made while a gate is running or unknown wins; promotion fails closed if a gate is required but not configured.

---

## 5. Interviewer Follow-ups
1. **Why is `str.format(user_vars)` unsafe for rendering prompt templates in Python?**
   Values are not expanded again, but the template is powerful: a field such as `{user.__class__}` reads attributes. So it is unsafe when someone untrusted can influence the template. Literal braces, as in JSON examples, also break it.
2. **Why keep prompt versions strictly immutable and move stage aliases (`production` -> `v4`) instead of editing prompts in place?**
   You can always tell which text produced an answer, compare versions, and roll back by moving a pointer. An edited prompt loses its history.
3. **How do you safely roll out a new prompt version to 5% of production traffic before switching 100%?**
   Hash the user ID with a salt and send 5% to the new version, so each user stays on one. Log the version with every answer, compare quality, errors and cost, then increase step by step.
4. **Why block two concurrent promotions targeting the same `(prompt_name, alias)`?**
   The older one could finish last and overwrite the newer one. Its evaluation was also made against a production version that has since changed.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/16_prompt_registry/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class PromptRegistry {
        +register_version(name, template, model_hint, created_by, idempotency_key) PromptVersion
        +get_version(name) PromptVersion
        +render(name, variables) str
        +promote(name, version, alias, require_eval_gate, idempotency_key) PromotionRecord
        +reconcile_promotion(gate_id, completed_gate) Optional
        +rollback(name, alias) PromotionRecord
        +add_audit_listener(listener)
    }
    class _PromptFamily {
        +str name
        +int next_version
    }
    class PromptVersion {
        +str name
        +int version
        +str template
        +frozenset required_vars
        +str sha256
        +str model_hint
    }
    class EvalGate {
        <<interface>>
        +evaluate(gate_id, prompt, target_alias) EvalGateResponse
    }
    class PromotionRecord {
        +str gate_id
        +str name
        +str alias
        +int from_version
        +int to_version
        +float eval_score
    }
    class _UnknownPromotion {
        +str gate_id
        +str name
        +int version
        +str alias
        +int seen_changes
    }
    PromptRegistry "1" *-- "many" _PromptFamily
    _PromptFamily "1" *-- "many" PromptVersion : immutable versions
    PromptRegistry --> EvalGate
    PromptRegistry "1" *-- "many" _UnknownPromotion
    PromptRegistry ..> PromotionRecord : returns
```

### Gated alias promotion with race protection and reconciliation
```mermaid
sequenceDiagram
    actor C as Caller
    participant R as PromptRegistry
    participant G as EvalGate
    C->>R: promote(name, version, alias, require_eval_gate, idempotency_key)
    Note over R: Under lock snapshot alias_changes counter and reserve idempotency slot; unlock
    R->>G: evaluate(gate_id, prompt, target_alias)
    alt Gate passes and alias_changes unchanged
        G-->>R: EvalGateResponse passed
        Note over R: Under lock point alias to version, push alias_history, unlock and notify listeners
        R-->>C: PromotionRecord
    else Alias moved concurrently during eval
        G-->>R: EvalGateResponse passed
        Note over R: _reject_if_moved_locked detects stale seen_changes; refuses to clobber newer alias
        R--xC: InvalidStateError
    else Gate fails
        G-->>R: passed false
        R--xC: EvalGateFailedError; alias stays unchanged
    else Gate times out
        G--xR: Timeout
        Note over R: Save _UnknownPromotion with seen_changes
        R--xC: EvalGateOutcomeUnknownError
        C->>R: reconcile_promotion(gate_id, completed_gate)
        Note over R: Apply promotion only if alias_changes still matches seen_changes
    end
```

**Say while drawing:** Prompt versions inside `_PromptFamily` are immutable, while aliases like `prod` move atomically and push onto `alias_history` for instant `rollback()`. Snapshotting `alias_changes` before releasing the lock to call `EvalGate.evaluate()` guarantees that neither a slow promotion nor a late `reconcile_promotion()` can clobber a newer rollback or promotion.

