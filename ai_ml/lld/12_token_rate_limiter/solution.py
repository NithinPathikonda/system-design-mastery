"""
LLM Token Rate Limiter (RPM + TPM + Concurrency, Reserve & Reconcile)
SDE-III AI/ML Machine Coding Solution

Highlights:
- All-or-nothing atomic check-and-reserve across RPM, TPM, and max_concurrent per tenant.
- Reserve-before-call (input + max_output_tokens), settle-actual-after-call (refund unused
  output tokens capped at bucket capacity, or deduct overage).
- Lazy lease expiration prevents a crashed caller from permanently leaking concurrency slots.
- External call wrapper runs strictly outside locks and tests timeout, decline, idempotent
  retry, and two concurrent requests at once, with unknown_reservations() + reconcile_reservation().
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class RateLimiterError(Exception):
    """Base error for LLM token rate limiter."""


class InvalidConfigError(RateLimiterError):
    """Raised on invalid tenant quota limits or token counts."""


class TenantNotFoundError(RateLimiterError):
    """Raised when a tenant has no configured quota."""


class RateLimitExceededError(RateLimiterError):
    """Raised when RPM, TPM, or concurrency limit is exceeded."""

    def __init__(self, limit_kind: str, retry_after_s: float, message: str) -> None:
        super().__init__(message)
        self.limit_kind = limit_kind
        self.retry_after_s = retry_after_s


class ReservationNotFoundError(RateLimiterError):
    """Raised when settling or reconciling an unknown reservation ID."""


class UpstreamDeclinedError(RateLimiterError):
    """Raised when the upstream LLM definitively declines a request."""


class CallOutcomeUnknownError(RateLimiterError):
    """Raised when an upstream LLM call timed out; resolve via reconcile_reservation()."""


class RequestInProgressError(RateLimiterError):
    """Raised when a duplicate idempotency_key is already executing."""


class IdempotencyConflictError(RateLimiterError):
    """Raised when an idempotency_key is reused with different tenant/token arguments."""


# ---------------------------------------------------------------------------
# Public Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TenantQuota:
    rpm: int                 # requests per minute (bucket capacity & 60s refill)
    tpm: int                 # tokens per minute (bucket capacity & 60s refill)
    max_concurrent: int      # max simultaneous in-flight requests
    lease_ttl_s: float = 60.0

    def __post_init__(self) -> None:
        for name, val in (("rpm", self.rpm), ("tpm", self.tpm), ("max_concurrent", self.max_concurrent)):
            if isinstance(val, bool) or val <= 0:
                raise InvalidConfigError(f"{name} must be a positive integer")
        if isinstance(self.lease_ttl_s, bool) or self.lease_ttl_s <= 0:
            raise InvalidConfigError("lease_ttl_s must be > 0")


@dataclass(frozen=True)
class TokenReservation:
    reservation_id: str
    tenant_id: str
    reserved_tokens: int
    expires_at: float


@dataclass(frozen=True)
class LLMCallResult:
    ok: bool
    actual_tokens: int
    output: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.actual_tokens, bool) or self.actual_tokens < 0:
            raise InvalidConfigError("actual_tokens must be >= 0")


@dataclass(frozen=True)
class TenantUsageSnapshot:
    rpm_available: float
    tpm_available: float
    active_concurrent: int
    unknown_count: int


# ---------------------------------------------------------------------------
# Internal Mutable Per-Tenant State
# ---------------------------------------------------------------------------


@dataclass
class _ActiveReservation:
    reservation_id: str
    reserved_tokens: int
    expires_at: float
    settled: bool = False


@dataclass
class _UnknownReservation:
    reservation_id: str
    tenant_id: str
    reserved_tokens: int
    idempotency_key: str | None


@dataclass
class _IdemRecord:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    reservation_id: str
    result: LLMCallResult | None = None


@dataclass
class _TenantBucket:
    quota: TenantQuota
    rpm_tokens: float
    tpm_tokens: float
    last_refill: float
    active: dict[str, _ActiveReservation] = field(default_factory=dict)
    unknown: dict[str, _UnknownReservation] = field(default_factory=dict)
    idem: dict[str, _IdemRecord] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def refill_locked(self, now: float) -> None:
        elapsed = max(0.0, now - self.last_refill)
        if elapsed > 0.0:
            self.rpm_tokens = min(
                float(self.quota.rpm),
                self.rpm_tokens + elapsed * (self.quota.rpm / 60.0),
            )
            self.tpm_tokens = min(
                float(self.quota.tpm),
                self.tpm_tokens + elapsed * (self.quota.tpm / 60.0),
            )
            self.last_refill = now
        # Lazily expire leaked concurrency reservations (worst-case tokens stay consumed)
        expired_ids = [rid for rid, r in self.active.items() if now >= r.expires_at]
        for rid in expired_ids:
            del self.active[rid]


# ---------------------------------------------------------------------------
# Token Rate Limiter
# ---------------------------------------------------------------------------


class TokenRateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._tenants: dict[str, _TenantBucket] = {}
        self._res_to_tenant: dict[str, str] = {}
        self._registry_lock = threading.Lock()
        self._seq = itertools.count(1)

    def configure_tenant(self, tenant_id: str, quota: TenantQuota) -> None:
        if not tenant_id:
            raise InvalidConfigError("tenant_id must be non-empty")
        now = self._clock()
        with self._registry_lock:
            existing = self._tenants.get(tenant_id)
            if existing is not None:
                # Update in place: a new bucket would forget reservations and
                # idempotency keys, and would hand out a fresh full allowance.
                with existing.lock:
                    existing.refill_locked(now)
                    existing.quota = quota
                    existing.rpm_tokens = min(existing.rpm_tokens, float(quota.rpm))
                    existing.tpm_tokens = min(existing.tpm_tokens, float(quota.tpm))
                return
            self._tenants[tenant_id] = _TenantBucket(
                quota=quota,
                rpm_tokens=float(quota.rpm),
                tpm_tokens=float(quota.tpm),
                last_refill=now,
            )

    def _get_bucket(self, tenant_id: str) -> _TenantBucket:
        with self._registry_lock:
            bucket = self._tenants.get(tenant_id)
            if bucket is None:
                raise TenantNotFoundError(f"tenant '{tenant_id}' is not configured")
            return bucket

    def snapshot(self, tenant_id: str) -> TenantUsageSnapshot:
        bucket = self._get_bucket(tenant_id)
        with bucket.lock:
            bucket.refill_locked(self._clock())
            return TenantUsageSnapshot(
                rpm_available=bucket.rpm_tokens,
                tpm_available=bucket.tpm_tokens,
                active_concurrent=len(bucket.active),
                unknown_count=len(bucket.unknown),
            )

    def unknown_reservations(self, tenant_id: str) -> list[str]:
        bucket = self._get_bucket(tenant_id)
        with bucket.lock:
            return list(bucket.unknown.keys())

    def reserve(
        self,
        tenant_id: str,
        estimated_tokens: int,
    ) -> TokenReservation:
        """All-or-nothing atomic check and reservation across concurrency, RPM, and TPM."""
        if isinstance(estimated_tokens, bool) or estimated_tokens <= 0:
            raise InvalidConfigError("estimated_tokens must be a positive integer")
        bucket = self._get_bucket(tenant_id)
        with bucket.lock:
            res = self._reserve_locked(bucket, tenant_id, estimated_tokens)
        with self._registry_lock:
            self._res_to_tenant[res.reservation_id] = tenant_id
        return res

    def _reserve_locked(
        self,
        bucket: _TenantBucket,
        tenant_id: str,
        estimated_tokens: int,
    ) -> TokenReservation:
        now = self._clock()
        bucket.refill_locked(now)
        if estimated_tokens > bucket.quota.tpm:
            raise RateLimitExceededError(
                "tpm",
                60.0,
                f"request size {estimated_tokens} exceeds tenant TPM capacity {bucket.quota.tpm}",
            )
        if len(bucket.active) >= bucket.quota.max_concurrent:
            soonest = min(r.expires_at for r in bucket.active.values())
            raise RateLimitExceededError(
                "concurrency",
                max(0.01, soonest - now),
                f"tenant '{tenant_id}' at max_concurrent ({bucket.quota.max_concurrent})",
            )
        if bucket.rpm_tokens < 1.0:
            wait_s = (1.0 - bucket.rpm_tokens) / (bucket.quota.rpm / 60.0)
            raise RateLimitExceededError("rpm", wait_s, f"tenant '{tenant_id}' exceeded RPM")
        if bucket.tpm_tokens < float(estimated_tokens):
            deficit = float(estimated_tokens) - bucket.tpm_tokens
            wait_s = deficit / (bucket.quota.tpm / 60.0)
            raise RateLimitExceededError("tpm", wait_s, f"tenant '{tenant_id}' exceeded TPM")

        # All 3 checks passed -> commit all 3 atomically
        bucket.rpm_tokens -= 1.0
        bucket.tpm_tokens -= float(estimated_tokens)
        rid = f"res-{next(self._seq)}"
        expires_at = now + bucket.quota.lease_ttl_s
        bucket.active[rid] = _ActiveReservation(rid, estimated_tokens, expires_at)
        return TokenReservation(rid, tenant_id, estimated_tokens, expires_at)

    def settle(self, reservation_id: str, actual_tokens: int) -> None:
        """Release concurrency slot and refund unused tokens (or debit overage). Idempotent."""
        if isinstance(actual_tokens, bool) or actual_tokens < 0:
            raise InvalidConfigError("actual_tokens must be >= 0")
        with self._registry_lock:
            tenant_id = self._res_to_tenant.get(reservation_id)
        if tenant_id is None:
            raise ReservationNotFoundError(f"reservation '{reservation_id}' not found")
        bucket = self._get_bucket(tenant_id)
        with bucket.lock:
            active = bucket.active.pop(reservation_id, None)
            if active is None:
                return  # already settled or expired (idempotent)
            now = self._clock()
            bucket.refill_locked(now)
            diff = active.reserved_tokens - actual_tokens
            if diff > 0:
                bucket.tpm_tokens = min(float(bucket.quota.tpm), bucket.tpm_tokens + float(diff))
            elif diff < 0:
                # Overage: allow bucket to go slightly negative to throttle subsequent bursts fairly
                bucket.tpm_tokens += float(diff)

    def execute_with_limit(
        self,
        tenant_id: str,
        input_tokens: int,
        max_output_tokens: int,
        call_fn: Callable[[str], LLMCallResult],
        idempotency_key: str | None = None,
    ) -> LLMCallResult:
        """Reserve quota, call upstream LLM strictly outside locks, and settle or mark UNKNOWN."""
        if (
            isinstance(input_tokens, bool)
            or isinstance(max_output_tokens, bool)
            or input_tokens < 0
            or max_output_tokens <= 0
        ):
            raise InvalidConfigError("require input_tokens >= 0 and max_output_tokens > 0")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidConfigError("idempotency_key must be non-empty when provided")

        estimated = input_tokens + max_output_tokens
        fp: tuple[object, ...] = (tenant_id, input_tokens, max_output_tokens)
        bucket = self._get_bucket(tenant_id)

        # Phase 1: check idempotency and reserve all 3 limits atomically under bucket.lock
        with bucket.lock:
            if idempotency_key is not None:
                seen = bucket.idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different parameters"
                        )
                    if seen.status == "COMPLETED" and seen.result is not None:
                        return seen.result
                    if seen.status == "UNKNOWN":
                        raise CallOutcomeUnknownError(
                            f"reservation '{seen.reservation_id}' is UNKNOWN; reconcile before retrying"
                        )
                    raise RequestInProgressError(
                        f"reservation '{seen.reservation_id}' is already in progress"
                    )

            reservation = self._reserve_locked(bucket, tenant_id, estimated)
            if idempotency_key is not None:
                bucket.idem[idempotency_key] = _IdemRecord(fp, "IN_PROGRESS", reservation.reservation_id)

        with self._registry_lock:
            self._res_to_tenant[reservation.reservation_id] = tenant_id

        # Phase 2: invoke upstream LLM strictly outside ALL locks
        try:
            result = call_fn(reservation.reservation_id)
        except Exception as exc:
            # Ambiguous timeout: release concurrency slot so tenant isn't wedged,
            # keep worst-case reserved TPM held, and track in bucket.unknown for reconciliation!
            with bucket.lock:
                bucket.active.pop(reservation.reservation_id, None)
                bucket.unknown[reservation.reservation_id] = _UnknownReservation(
                    reservation.reservation_id, tenant_id, estimated, idempotency_key
                )
                if idempotency_key is not None and idempotency_key in bucket.idem:
                    bucket.idem[idempotency_key].status = "UNKNOWN"
            raise CallOutcomeUnknownError(
                f"upstream call outcome unknown for '{reservation.reservation_id}'; call reconcile_reservation()"
            ) from exc

        # Phase 3: settle actual tokens and update idempotency state
        if not result.ok:
            with bucket.lock:
                bucket.active.pop(reservation.reservation_id, None)
                bucket.refill_locked(self._clock())
                refund = max(0, estimated - result.actual_tokens)
                bucket.tpm_tokens = min(float(bucket.quota.tpm), bucket.tpm_tokens + float(refund))
                if idempotency_key is not None:
                    rec = bucket.idem.get(idempotency_key)
                    if rec is not None and rec.reservation_id == reservation.reservation_id:
                        del bucket.idem[idempotency_key]
            raise UpstreamDeclinedError(result.reason or "upstream LLM declined call")

        with bucket.lock:
            bucket.active.pop(reservation.reservation_id, None)
            bucket.refill_locked(self._clock())
            diff = estimated - result.actual_tokens
            if diff > 0:
                bucket.tpm_tokens = min(float(bucket.quota.tpm), bucket.tpm_tokens + float(diff))
            elif diff < 0:
                bucket.tpm_tokens += float(diff)
            if idempotency_key is not None and idempotency_key in bucket.idem:
                bucket.idem[idempotency_key].status = "COMPLETED"
                bucket.idem[idempotency_key].result = result
        return result

    def reconcile_reservation(
        self,
        reservation_id: str,
        actual_tokens: int,
        completed_result: LLMCallResult | None = None,
    ) -> LLMCallResult | None:
        """
        Resolve an UNKNOWN timed-out reservation once true upstream billing/outcome is known:
        - Refunds unused reserved tokens (or debits overage) based on `actual_tokens`.
        - If `completed_result` (ok=True) is provided, marks idempotency COMPLETED so retries
          return it without calling upstream again; if None, clears idempotency for a safe retry.
        """
        if isinstance(actual_tokens, bool) or actual_tokens < 0:
            raise InvalidConfigError("actual_tokens must be >= 0")
        with self._registry_lock:
            tenant_id = self._res_to_tenant.get(reservation_id)
        if tenant_id is None:
            raise ReservationNotFoundError(f"reservation '{reservation_id}' not found")
        bucket = self._get_bucket(tenant_id)
        with bucket.lock:
            pending = bucket.unknown.pop(reservation_id, None)
            if pending is None:
                raise ReservationNotFoundError(f"reservation '{reservation_id}' is not pending reconciliation")
            bucket.refill_locked(self._clock())
            diff = pending.reserved_tokens - actual_tokens
            if diff > 0:
                bucket.tpm_tokens = min(float(bucket.quota.tpm), bucket.tpm_tokens + float(diff))
            elif diff < 0:
                bucket.tpm_tokens += float(diff)
            if pending.idempotency_key is not None and pending.idempotency_key in bucket.idem:
                if completed_result is not None and completed_result.ok:
                    bucket.idem[pending.idempotency_key].status = "COMPLETED"
                    bucket.idem[pending.idempotency_key].result = completed_result
                else:
                    del bucket.idem[pending.idempotency_key]
            return completed_result if (completed_result is not None and completed_result.ok) else None


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    limiter = TokenRateLimiter()
    quota = TenantQuota(rpm=10, tpm=1000, max_concurrent=2)
    limiter.configure_tenant("t", quota)

    def timeout(reservation_id: str) -> LLMCallResult:
        raise TimeoutError("no answer")

    try:
        limiter.execute_with_limit("t", 1, 1, timeout, idempotency_key="k")
    except CallOutcomeUnknownError:
        pass
    limiter.configure_tenant("t", quota)
    assert len(limiter.unknown_reservations("t")) == 1
    assert limiter.snapshot("t").tpm_available < 1000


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

    now = [0.0]
    limiter = TokenRateLimiter(clock=lambda: now[0])
    limiter.configure_tenant("t1", TenantQuota(rpm=5, tpm=1000, max_concurrent=2, lease_ttl_s=30.0))

    print("=== 1. All-or-nothing rejection, refund on settle, & double-settle idempotency ===")
    r1 = limiter.reserve("t1", 800)
    # Only 200 TPM left -> requesting 300 must fail TPM WITHOUT consuming RPM or concurrency!
    try:
        limiter.reserve("t1", 300)
        raise AssertionError("expected RateLimitExceededError")
    except RateLimitExceededError as exc:
        assert exc.limit_kind == "tpm" and exc.retry_after_s > 0
    snap = limiter.snapshot("t1")
    assert snap.rpm_available == 4.0 and snap.tpm_available == 200.0 and snap.active_concurrent == 1

    # Settling r1 with actual_tokens=300 refunds 500 tokens (200 + 500 = 700) and frees concurrency
    limiter.settle(r1.reservation_id, actual_tokens=300)
    limiter.settle(r1.reservation_id, actual_tokens=300)  # idempotent double-settle must NOT refund twice
    snap2 = limiter.snapshot("t1")
    assert snap2.tpm_available == 700.0 and snap2.active_concurrent == 0

    print("=== 2. Lazy lease expiration prevents crashed caller from wedging max_concurrent ===")
    _l1 = limiter.reserve("t1", 100)
    _l2 = limiter.reserve("t1", 100)
    rejects(RateLimitExceededError, lambda: limiter.reserve("t1", 100))  # at max_concurrent=2
    now[0] += 30.0  # leases expire cleanly
    _l3 = limiter.reserve("t1", 100)
    limiter.settle(_l3.reservation_id, 100)

    print("=== 3. External call: decline, timeout -> UNKNOWN -> reconcile, retry, & 2 at once ===")
    now[0] += 60.0  # full refill: rpm=5, tpm=1000, active=0
    calls: list[str] = []

    def ok_call(rid: str) -> LLMCallResult:
        assert not _is_held_here(limiter._get_bucket("t1").lock), "call_fn must run outside lock"
        calls.append(rid)
        return LLMCallResult(ok=True, actual_tokens=200, output="hello")

    # Decline refunds unused reserved tokens and releases idempotency key
    rejects(
        UpstreamDeclinedError,
        lambda: limiter.execute_with_limit(
            "t1", 100, 400, lambda _r: LLMCallResult(ok=False, actual_tokens=0, reason="policy"),
            idempotency_key="k-dec",
        ),
    )
    assert limiter.snapshot("t1").tpm_available == 1000.0 and limiter.snapshot("t1").active_concurrent == 0

    # Timeout frees concurrency slot, keeps 500 TPM held in UNKNOWN, blocks blind retry, & reconciles
    def timeout_call(_rid: str) -> LLMCallResult:
        raise TimeoutError("provider timed out")

    rejects(
        CallOutcomeUnknownError,
        lambda: limiter.execute_with_limit("t1", 100, 400, timeout_call, idempotency_key="k-to"),
    )
    assert limiter.snapshot("t1").active_concurrent == 0
    assert limiter.snapshot("t1").tpm_available == 500.0  # 500 held until reconciled
    (unk_id,) = limiter.unknown_reservations("t1")
    rejects(
        CallOutcomeUnknownError,
        lambda: limiter.execute_with_limit("t1", 100, 400, ok_call, idempotency_key="k-to"),
    )
    # Reconcile: provider actually used 150 tokens and produced output -> refunds 350 TPM!
    settled = limiter.reconcile_reservation(unk_id, actual_tokens=150, completed_result=LLMCallResult(True, 150, "done"))
    assert settled is not None and limiter.snapshot("t1").tpm_available == 850.0
    assert not limiter.unknown_reservations("t1")
    # Retrying k-to now returns settled result without calling upstream or burning RPM/TPM
    rpm_before = limiter.snapshot("t1").rpm_available
    assert limiter.execute_with_limit("t1", 100, 400, ok_call, idempotency_key="k-to") == settled
    assert limiter.snapshot("t1").rpm_available == rpm_before and len(calls) == 0

    # Two concurrent calls with the same idempotency_key at once: only 1 invokes upstream
    gate = threading.Event()
    started = threading.Event()

    def slow_call(rid: str) -> LLMCallResult:
        calls.append(rid)
        started.set()
        gate.wait(timeout=2.0)
        return LLMCallResult(ok=True, actual_tokens=100, output="race-ok")

    out_race: list[LLMCallResult] = []
    th = threading.Thread(
        target=lambda: out_race.append(
            limiter.execute_with_limit("t1", 50, 50, slow_call, idempotency_key="k-race")
        )
    )
    th.start()
    assert started.wait(timeout=1.0)
    rejects(
        RequestInProgressError,
        lambda: limiter.execute_with_limit("t1", 50, 50, slow_call, idempotency_key="k-race"),
    )
    gate.set()
    th.join()
    assert len(calls) == 1 and len(out_race) == 1
    assert limiter.execute_with_limit("t1", 50, 50, slow_call, idempotency_key="k-race") == out_race[0]

    print("=== 4. Concurrency: 50 threads race on RPM=10, TPM=1000, max_concurrent=5 ===")
    conc = TokenRateLimiter(clock=lambda: 0.0)  # frozen clock: zero refill during race
    conc.configure_tenant("hot", TenantQuota(rpm=10, tpm=1000, max_concurrent=5))
    barrier = threading.Barrier(50)
    admitted: list[TokenReservation] = []
    a_lock = threading.Lock()

    def try_reserve() -> None:
        barrier.wait()
        try:
            r = conc.reserve("hot", 150)  # 1000 // 150 = 6 max by TPM, but max_concurrent=5!
            with a_lock:
                admitted.append(r)
        except RateLimitExceededError:
            pass

    threads = [threading.Thread(target=try_reserve) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(admitted) == 5  # strictly bounded by max_concurrent=5
    assert conc.snapshot("hot").tpm_available == 250.0  # 1000 - 5*150 = 250 exact!

    print("LLM Token Rate Limiter verified!")
    _check_review_fixes()
