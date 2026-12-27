# AI/ML Machine Coding: Versioned Prompt Registry
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: rendering prompt templates safely and promoting new versions behind slow evaluation gates without letting a slow promotion overwrite an emergency rollback.
- **Picture it**: a pharmacy label printer with numbered, sealed recipe cards and a movable "active" clip. You never erase a printed card; you print a new version, test it, and move the clip only if nobody moved it while your test ran.
- **Key idea**: store *immutable content-hashed versions*, render placeholders in a *single regex pass* (never `str.format`), point stage aliases via an append-only history stack, and guard promotions with an optimistic *CAS counter* (`alias_changes`) after running `EvalGate` outside the lock.
- **Why the simple way fails**: editing `"production"` in place destroys audit history, `str.format` lets `{user.__class__}` leak attributes, and without a CAS check a 10-minute eval for v2 overwrites an emergency rollback to v1.
- **Remember**: "Keep versions immutable, render variables in one regex pass, and check an optimistic `alias_changes` counter before moving an alias after evaluation."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `PromptVersion` (frozen + SHA-256), `_PLACEHOLDER_RE`, `_PromptFamily` | Ask: should rendering reject extra unknown variables, and must promotions fail closed without a gate? |
| 10–25 | `register_version()` (idempotent), `get_version()`, and single-pass `render()` | Regex substitution avoids `str.format` attribute leaks and double-substitution |
| 25–40 | `promote()` with `_active_promos` guard, lock-free `EvalGate`, and `alias_changes` CAS check | Record `seen_changes` before evaluation so a rollback made mid-eval always wins |
| 40–50 | `rollback()` on `alias_history` stack and `reconcile_promotion()` for `UNKNOWN` gate timeouts | Re-check `alias_changes` inside `reconcile_promotion()` too |
| 50–60 | Fault-isolated `AuditListener` outside lock, injection tests, and promotion-vs-rollback race tests | Verify `{{other}}` in user input is not re-expanded and crashing listeners never fail promotions |

| Operation | Cost | Why |
|---|---|---|
| `register_version()` | O(T) | Regex placeholder scan and SHA-256 hash over template length `T` outside lock, then O(1) insert under lock |
| `get_version()` | O(1) | Direct lookup in `versions` dict or top of `alias_history` stack |
| `render()` | O(T + P + K + O_len) | O(1) fetch, validates `P` supplied and `K` required vars (`O((P+K) log(P+K))` only on error), then single-pass regex sub producing `O_len` chars |
| `promote()` / `reconcile_promotion()` | O(1 + listeners) + eval gate I/O | O(1) lock phases and CAS check, external `EvalGate.evaluate()` outside lock, plus copying and calling listeners |
| `rollback()` | O(1 + listeners) | Pops `alias_history` stack, bumps `alias_changes`, and notifies listeners outside lock |
| Memory | O(versions × T + alias_history + idempotency_keys) | Immutable version history, promotion stacks, and idempotency maps stay in memory |

---

## 6. Interviewer Follow-ups
1. **Why is `str.format(user_vars)` unsafe for rendering prompt templates in Python?**
   Values are not expanded again, but the template is powerful: a field such as `{user.__class__}` reads attributes. So it is unsafe when someone untrusted can influence the template. Literal braces, as in JSON examples, also break it.
2. **Why keep prompt versions strictly immutable and move stage aliases (`production` -> `v4`) instead of editing prompts in place?**
   You can always tell which text produced an answer, compare versions, and roll back by moving a pointer. An edited prompt loses its history.
3. **How do you safely roll out a new prompt version to 5% of production traffic before switching 100%?**
   Hash the user ID with a salt and send 5% to the new version, so each user stays on one. Log the version with every answer, compare quality, errors and cost, then increase step by step.
4. **Why block two concurrent promotions targeting the same `(prompt_name, alias)`?**
   The older one could finish last and overwrite the newer one. Its evaluation was also made against a production version that has since changed.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/16_prompt_registry/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class PromptRegistry {
        +register_version(name, template, model_hint, created_by, idempotency_key) PromptVersion
        +get_version(name, version, alias) PromptVersion
        +render(name, variables, version, alias) str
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
        +Optional from_version
        +int to_version
        +Optional eval_score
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
    Note over R: under the lock, claim (name, alias) and remember its alias_changes
    R->>G: evaluate(gate_id, prompt, target_alias), no lock held
    alt gate passes
        G-->>R: passed
        Note over R: under the lock, compare alias_changes again
        alt alias has not moved
            Note over R: push the version onto alias_history, then notify listeners
            R-->>C: PromotionRecord
        else a rollback happened meanwhile
            R--xC: InvalidStateError, the newer change wins
        end
    else gate fails
        G-->>R: not passed
        R--xC: EvalGateFailedError, alias unchanged
    else no answer
        G--xR: timeout
        Note over R: save _UnknownPromotion with seen_changes
        R--xC: EvalGateOutcomeUnknownError, alias unchanged
        C->>R: reconcile_promotion(gate_id, completed_gate)
        Note over R: promote only if the alias has not moved since
    end
```

**Say while drawing:** Prompt versions inside `_PromptFamily` are immutable, while aliases like `production` move atomically and push onto `alias_history` for instant `rollback()`. Snapshotting `alias_changes` before releasing the lock to call `EvalGate.evaluate()` guarantees that neither a slow promotion nor a late `reconcile_promotion()` can clobber a newer rollback or promotion.

