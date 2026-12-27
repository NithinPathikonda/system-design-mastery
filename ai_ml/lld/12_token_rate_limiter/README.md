# AI/ML Machine Coding: LLM Token Rate Limiter (RPM + TPM + Concurrency)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: enforcing RPM, TPM, and concurrent-flight limits together when you only learn the real output token count after the slow LLM call finishes.
- **Picture it**: a highway weighbridge that meters trucks by cargo weight instead of truck count. At the gate it reserves the truck's maximum legal weight, lets the truck drive across, and refunds the unused margin once the final weight prints.
- **Key idea**: check RPM, TPM, and `max_concurrent` atomically under a per-tenant lock, *reserve* `input + max_output` tokens upfront, run the LLM outside the lock, and *settle* the exact difference afterward (or hold worst-case TPM on timeout until reconciled).
- **Why the simple way fails**: counting only requests per minute lets 10 calls of 10,000 tokens burn 100,000 TPM on a 20,000-TPM quota, and checking TPM only after the call lets 20 concurrent calls slip past together.
- **Remember**: "Check RPM, TPM, and concurrency atomically, reserve worst-case tokens upfront, settle actual usage after, and reconcile timeouts without holding locks."

---

## 1. Functional Requirements (FR)
- Enforce per-tenant multi-dimensional LLM limits atomically: **RPM** (requests per minute), **TPM** (tokens per minute), and **max concurrent in-flight requests**.
- Implement **reserve-before-call, settle-after-call**: reserve `input_tokens + max_output_tokens` upfront, then refund unused output tokens once actual usage is known (or debit overage if `actual > reserved`).
- Compute accurate `retry_after_s` when rejecting a request over limit.
- Expire leaked concurrency leases lazily after `lease_ttl_s` so a crashed caller never permanently starves a tenant.
- Wrap external LLM calls via `execute_with_limit()` with full timeout, decline, retry/idempotency, and concurrent duplicate protection, plus `unknown_reservations()` / `reconcile_reservation()` to resolve timed-out calls.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **All-or-nothing multi-limit check**: if TPM rejects a request, neither the RPM bucket nor the concurrency counter may be decremented.
- **Strict bound under concurrency**: 50 threads racing simultaneously on one tenant never exceed RPM, TPM, or `max_concurrent`.
- **Zero locks during external calls**: `call_fn()` runs strictly outside all limiter locks.
- **Timeout safety without wedging**: on `call_fn` timeout, the concurrency slot is freed immediately, worst-case reserved tokens remain held (preventing free-ride bypass), the call enters `UNKNOWN` (`CallOutcomeUnknownError`), and `reconcile_reservation()` later refunds unused tokens and settles idempotency.

---

## 3. Recommended Design Patterns
- **Token Bucket (Multi-Dimensional)**: paired RPM + TPM buckets refilled lazily via an injectable monotonic clock.
- **Two-Phase Quota Reservation (Reserve / Settle / Reconcile)**: handles unknown output lengths accurately without over-admitting parallel callers.
- **Per-Tenant Lock Isolation**: one tenant's contention never blocks unrelated tenants.

---

## 4. What the Self-Check Must Prove
- All-or-nothing rejection: failing TPM leaves RPM and concurrency untouched, and returns accurate `retry_after_s`.
- Reserve + settle refunds unused output tokens (capped at bucket capacity) and releases concurrency slot; double `settle()` is an idempotent no-op.
- Leased reservation expires lazily after `lease_ttl_s` so a crashed caller does not wedge `max_concurrent`.
- External call checks: decline refunds unused tokens and releases key; timeout frees concurrency slot, keeps reserved tokens held in `UNKNOWN`, blocks blind retry, and resolves cleanly via `reconcile_reservation()`; two concurrent calls with same `idempotency_key` only invoke upstream once.
- 50 parallel threads racing against tight RPM/TPM/concurrency limits never exceed any limit.
- Changing a tenant's quota keeps in-flight reservations, unknown calls and idempotency keys.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `TenantQuota`, `TokenReservation`, `_TenantBucket` with per-tenant `lock` | Ask: what happens if actual output tokens exceed the upfront estimate, or if the LLM times out? |
| 10–25 | `refill_locked(now)` (lazy RPM/TPM refill + lease TTL expiry) and atomic `reserve()` | Validate all three limits before mutating any counter; compute exact `retry_after_s` |
| 25–40 | `settle()` (refund unused tokens capped at `tpm`, or allow negative balance on overage) | Update existing tenant quotas in place so live reservations and idempotency survive |
| 40–50 | `execute_with_limit()` calling `call_fn` outside all locks + `reconcile_reservation()` | On timeout, free the concurrency lease while holding worst-case TPM until reconciled |
| 50–60 | Idempotency keys, 50-thread contention tests, and lease-expiry tests | Verify zero limit breaches across RPM, TPM, and concurrency simultaneously |

| Operation | Cost | Why |
|---|---|---|
| `configure_tenant()` | O(1) new, O(A) existing | Updating an existing tenant calls `refill_locked()`, scanning `A <= max_concurrent` active leases |
| `reserve()`, `settle()`, `reconcile_reservation()`, `snapshot()` | O(A) | Each calls `refill_locked()`, scanning `A` active leases for TTL expiry (`reserve()` also scans `A` on concurrency rejection for earliest expiry) |
| `execute_with_limit()` | O(A) + external LLM I/O | Reserves in `O(A)` under `bucket.lock`, runs `call_fn()` outside all locks, then settles in `O(A)` (`O(1)` on timeout) |
| Memory | O(tenants + total_reservations + idempotency_keys) | `_res_to_tenant` and `bucket.idem` are never pruned in this in-memory version |

---

## 6. Interviewer Follow-ups
1. **Why must you reserve `input + max_output` tokens *before* calling the LLM instead of deducting actual tokens *after*?**
   Output length is unknown before the call. If you deduct afterwards, many parallel calls pass the check together and exceed the limit.
2. **How do you implement RPM + TPM + concurrency atomically across a distributed Redis Cluster without hitting `CROSSSLOT` errors?**
   Put the tenant in a hash tag, such as `{tenant1}:rpm` and `{tenant1}:tpm`. Redis Cluster then stores those keys in the same slot, and one Lua script can check and update all three. A very large tenant is limited to one node.
3. **What should happen if actual tokens returned by the LLM exceed the reserved estimate (e.g., tokenizer mismatch)?**
   Charge the real amount, even if the balance goes below zero. The next call then waits until it refills. Track the difference, because a steady gap means your token estimate is wrong.
4. **Why release the concurrency slot on a timeout while keeping reserved TPM tokens held until reconciliation?**
   The caller has stopped waiting, so its slot can serve someone else. The provider may still be generating and charging, so the tokens must stay reserved. The provider may briefly see more parallel calls than your limit.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/12_token_rate_limiter/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class TokenRateLimiter {
        +configure_tenant(tenant_id, quota)
        +reserve(tenant_id, estimated_tokens) TokenReservation
        +settle(reservation_id, actual_tokens)
        +execute_with_limit(tenant_id, input_tokens, max_output_tokens, call_fn, idempotency_key) LLMCallResult
        +reconcile_reservation(reservation_id, actual_tokens, completed_result) Optional
        +snapshot(tenant_id) TenantUsageSnapshot
        +unknown_reservations(tenant_id) list
    }
    class _TenantBucket {
        +TenantQuota quota
        +float rpm_tokens
        +float tpm_tokens
        +Lock lock
        +refill_locked(now)
    }
    class TenantQuota {
        +int rpm
        +int tpm
        +int max_concurrent
        +float lease_ttl_s
    }
    class TokenReservation {
        +str reservation_id
        +str tenant_id
        +int reserved_tokens
        +float expires_at
    }
    class _UnknownReservation {
        +str reservation_id
        +str tenant_id
        +int reserved_tokens
    }
    class LLMCallResult {
        +bool ok
        +int actual_tokens
        +str output
        +str reason
    }
    TokenRateLimiter "1" *-- "many" _TenantBucket : one lock per tenant
    _TenantBucket --> TenantQuota
    _TenantBucket "1" *-- "many" _UnknownReservation
    TokenRateLimiter ..> TokenReservation : issues
    TokenRateLimiter ..> LLMCallResult : returns
```

### Two-phase token reservation, settlement and reconciliation
```mermaid
sequenceDiagram
    actor C as Caller
    participant RL as TokenRateLimiter
    participant B as _TenantBucket
    participant M as Model callable
    C->>RL: execute_with_limit(tenant_id, input_tokens, max_output_tokens, call_fn, idempotency_key)
    RL->>B: under the tenant lock: refill_locked(now), check all three limits
    alt a limit is reached
        B-->>RL: nothing taken
        RL--xC: RateLimitExceededError with a retry time
    else room for all three
        B-->>RL: 1 request + worst-case tokens + 1 slot taken
        RL->>M: call_fn with the reservation_id, no lock held
        alt answered
            M-->>RL: LLMCallResult ok
            RL->>B: free the slot, return unused tokens
            RL-->>C: LLMCallResult
        else declined
            M-->>RL: not ok
            RL->>B: free the slot, return unused tokens
            RL--xC: UpstreamDeclinedError
        else no answer
            M--xRL: timeout
            RL->>B: free the slot, keep the tokens taken in _UnknownReservation
            RL--xC: CallOutcomeUnknownError
            C->>RL: reconcile_reservation(reservation_id, actual_tokens, completed_result)
            RL->>B: correct the tokens to the real usage
        end
    end
```

**Say while drawing:** Each tenant has its own `_TenantBucket` lock so one noisy tenant never blocks another, and RPM, TPM, and concurrency checks happen in one atomic reservation before releasing the lock. On timeout the concurrency slot is freed while worst-case tokens stay held in `_UnknownReservation` until `reconcile_reservation()` settles actual usage.

