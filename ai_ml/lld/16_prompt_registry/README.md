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
