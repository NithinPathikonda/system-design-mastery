"""
Semantic Cache for LLMs - SDE-III AI/ML Machine Coding Solution

Highlights:
- Two-tier lookup: O(1) exact normalized prompt fast-path + cosine similarity vector lookup.
- Strict isolation by (tenant_id, model_version, system_prompt_hash); temperature > 0 bypasses cache.
- Bounded capacity with LRU eviction and TTL expiration via injectable monotonic clock.
- Single-flight coalescing prevents cache stampedes on concurrent misses without holding locks.
- Embedder fail-open degradation, LLM decline rejection (never cached), idempotent retries,
  and UNKNOWN timeout tracking resolved via unknown_computations() + reconcile_computation().
"""

from __future__ import annotations

import hashlib
import itertools
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class SemanticCacheError(Exception):
    """Base error for semantic cache."""


class InvalidInputError(SemanticCacheError):
    """Raised on invalid threshold, capacity, TTL, or empty tenant/model/prompt."""


class EmbeddingError(SemanticCacheError):
    """Raised when the embedder fails and fail_open_on_embedder_error is False."""


class ComputeDeclinedError(SemanticCacheError):
    """Raised when the upstream LLM definitively declines the request."""


class ComputeOutcomeUnknownError(SemanticCacheError):
    """Raised when an upstream LLM call timed out; resolve via reconcile_computation()."""


class CacheWaitTimeoutError(SemanticCacheError):
    """Raised when a single-flight follower times out waiting for the in-flight leader."""


class IdempotencyConflictError(SemanticCacheError):
    """Raised when an idempotency_key is reused with different tenant/model/prompt."""


class InvalidStateError(SemanticCacheError):
    """Raised when reconciling a request_id not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Models & External Protocols
# ---------------------------------------------------------------------------


class LookupSource(Enum):
    EXACT_CACHE = auto()
    SEMANTIC_CACHE = auto()
    COMPUTED = auto()
    COALESCED = auto()


@dataclass(frozen=True)
class ComputeResponse:
    ok: bool
    text: str = ""
    reason: str = ""


@dataclass(frozen=True)
class CacheResult:
    request_id: str
    text: str
    source: LookupSource
    similarity: float


class Embedder(Protocol):
    @property
    def dim(self) -> int: ...

    def embed(self, text: str) -> tuple[float, ...]: ...


LLMComputeFn = Callable[[str, str], ComputeResponse]  # (request_id, prompt) -> ComputeResponse
MetricsHook = Callable[[LookupSource], None]
MetricsErrorHook = Callable[[Exception], None]


def _normalize_prompt(prompt: str) -> str:
    return " ".join(prompt.strip().lower().split())


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _normalize_vec(vec: Sequence[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return tuple(0.0 for _ in vec)
    return tuple(v / norm for v in vec)


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# Internal Cache & Single-Flight Records
# ---------------------------------------------------------------------------


PartitionKey = tuple[str, str, str]  # (tenant_id, model_version, system_prompt_hash)


@dataclass
class _CacheEntry:
    entry_id: str
    partition: PartitionKey
    norm_prompt: str
    vector: tuple[float, ...] | None
    text: str
    expires_at: float


@dataclass
class _InFlight:
    event: threading.Event
    result: CacheResult | None = None
    error: Exception | None = None
    waiters: int = 0  # callers sharing this answer, not counting the one computing it


@dataclass
class _IdemRecord:
    fingerprint: tuple[object, ...]
    status: str  # "IN_PROGRESS" | "COMPLETED" | "UNKNOWN"
    request_id: str
    result: CacheResult | None = None


@dataclass(frozen=True)
class _UnknownComputation:
    request_id: str
    partition: PartitionKey
    norm_prompt: str
    vector: tuple[float, ...] | None
    cacheable: bool
    idempotency_key: str | None
    generation: int = 0


# ---------------------------------------------------------------------------
# Semantic Cache
# ---------------------------------------------------------------------------


class SemanticCache:
    def __init__(
        self,
        embedder: Embedder,
        similarity_threshold: float = 0.92,
        max_entries: int = 1000,
        ttl_s: float = 3600.0,
        fail_open_on_embedder_error: bool = True,
        clock: Callable[[], float] = time.monotonic,
        on_metric: MetricsHook | None = None,
        on_metric_error: MetricsErrorHook | None = None,
    ) -> None:
        if isinstance(similarity_threshold, bool) or not (0.0 < similarity_threshold <= 1.0):
            raise InvalidInputError("similarity_threshold must be in (0, 1]")
        if isinstance(max_entries, bool) or max_entries <= 0:
            raise InvalidInputError("max_entries must be > 0")
        if isinstance(ttl_s, bool) or ttl_s <= 0:
            raise InvalidInputError("ttl_s must be > 0")

        self._embedder = embedder
        self._threshold = similarity_threshold
        self._max_entries = max_entries
        self._ttl_s = ttl_s
        self._fail_open = fail_open_on_embedder_error
        self._clock = clock
        self._on_metric = on_metric
        self._on_metric_error = on_metric_error

        # Global LRU ordered map: entry_id -> _CacheEntry
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        # Exact index: (partition, norm_prompt) -> entry_id
        self._exact: dict[tuple[PartitionKey, str], str] = {}
        # Partition index: partition -> set[entry_id]
        self._by_partition: dict[PartitionKey, set[str]] = {}
        # Single-flight map: (partition, norm_prompt) -> _InFlight
        self._in_flight: dict[tuple[PartitionKey, str, int], _InFlight] = {}
        # Idempotency & unknown resolution
        self._idem: dict[str, _IdemRecord] = {}
        self._unknown: dict[str, _UnknownComputation] = {}
        self._generation: dict[PartitionKey, int] = {}  # bumped on invalidate
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def size(self) -> int:
        with self._lock:
            self._evict_expired_locked()
            return len(self._entries)

    def unknown_computations(self) -> list[str]:
        with self._lock:
            return list(self._unknown.keys())

    def invalidate_partition(self, tenant_id: str, model_version: str, system_prompt: str = "") -> int:
        part: PartitionKey = (tenant_id, model_version, _hash_text(system_prompt))
        with self._lock:
            self._generation[part] = self._generation.get(part, 0) + 1
            eids = list(self._by_partition.pop(part, set()))
            for eid in eids:
                self._remove_entry_locked(eid)
            return len(eids)

    def _emit_metric(self, source: LookupSource) -> None:
        if self._on_metric is None:
            return
        try:
            self._on_metric(source)
        except Exception as exc:
            if self._on_metric_error is not None:
                try:
                    self._on_metric_error(exc)
                except Exception:
                    pass

    def _remove_entry_locked(self, eid: str) -> None:
        entry = self._entries.pop(eid, None)
        if entry is None:
            return
        exact_k = (entry.partition, entry.norm_prompt)
        if self._exact.get(exact_k) == eid:
            del self._exact[exact_k]
        bucket = self._by_partition.get(entry.partition)
        if bucket is not None:
            bucket.discard(eid)
            if not bucket:
                del self._by_partition[entry.partition]

    def _evict_expired_locked(self) -> None:
        now = self._clock()
        expired = [eid for eid, e in self._entries.items() if now >= e.expires_at]
        for eid in expired:
            self._remove_entry_locked(eid)

    def _put_entry_locked(
        self,
        partition: PartitionKey,
        norm_prompt: str,
        vector: tuple[float, ...] | None,
        text: str,
    ) -> None:
        self._evict_expired_locked()
        exact_k = (partition, norm_prompt)
        old_eid = self._exact.get(exact_k)
        if old_eid is not None:
            self._remove_entry_locked(old_eid)
        while len(self._entries) >= self._max_entries:
            oldest_eid = next(iter(self._entries))
            self._remove_entry_locked(oldest_eid)
        eid = f"ce-{next(self._seq)}"
        entry = _CacheEntry(
            entry_id=eid,
            partition=partition,
            norm_prompt=norm_prompt,
            vector=vector,
            text=text,
            expires_at=self._clock() + self._ttl_s,
        )
        self._entries[eid] = entry
        self._exact[exact_k] = eid
        self._by_partition.setdefault(partition, set()).add(eid)

    def _try_embed(self, prompt: str) -> tuple[float, ...] | None:
        try:
            vec = self._embedder.embed(prompt)
        except Exception as exc:
            if self._fail_open:
                return None
            raise EmbeddingError(f"embedder failed: {exc}") from exc
        if len(vec) != self._embedder.dim:
            if self._fail_open:
                return None
            raise EmbeddingError(f"expected embedding dim {self._embedder.dim}, got {len(vec)}")
        return _normalize_vec(vec)

    def get_or_compute(
        self,
        tenant_id: str,
        model_version: str,
        prompt: str,
        compute_fn: LLMComputeFn,
        system_prompt: str = "",
        temperature: float = 0.0,
        wait_timeout_s: float = 5.0,
        idempotency_key: str | None = None,
    ) -> CacheResult:
        if not tenant_id or not model_version or not prompt.strip():
            raise InvalidInputError("tenant_id, model_version, and non-empty prompt are required")
        if isinstance(temperature, bool) or temperature < 0.0:
            raise InvalidInputError("temperature must be >= 0.0")
        if isinstance(wait_timeout_s, bool) or wait_timeout_s <= 0:
            raise InvalidInputError("wait_timeout_s must be > 0")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        part: PartitionKey = (tenant_id, model_version, _hash_text(system_prompt))
        norm = _normalize_prompt(prompt)
        cacheable = temperature == 0.0
        exact_k = (part, norm)
        fp: tuple[object, ...] = (part, norm, temperature)

        # Phase 1: check idempotency and O(1) exact cache under lock
        with self._lock:
            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different request"
                        )
                    if seen.status == "COMPLETED" and seen.result is not None:
                        return seen.result
                    raise ComputeOutcomeUnknownError(
                        f"request '{seen.request_id}' is {seen.status}; reconcile before retrying"
                    )

            if cacheable:
                self._evict_expired_locked()
                eid = self._exact.get(exact_k)
                if eid is not None:
                    entry = self._entries[eid]
                    self._entries.move_to_end(eid)
                    hit = CacheResult(f"hit-{next(self._seq)}", entry.text, LookupSource.EXACT_CACHE, 1.0)
                    if idempotency_key is not None:
                        self._idem[idempotency_key] = _IdemRecord(fp, "COMPLETED", hit.request_id, hit)
                    exact_hit = hit
                else:
                    exact_hit = None
            else:
                exact_hit = None

        if exact_hit is not None:
            self._emit_metric(LookupSource.EXACT_CACHE)
            return exact_hit

        # Phase 2: embed prompt outside lock (if cacheable) and search tenant's semantic partition
        q_vec: tuple[float, ...] | None = self._try_embed(prompt) if cacheable else None
        follower_wait: _InFlight | None = None
        leader_flight: _InFlight | None = None
        req_id = ""

        with self._lock:
            # Re-check idempotency after releasing lock during embed
            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different request"
                        )
                    if seen.status == "COMPLETED" and seen.result is not None:
                        return seen.result
                    raise ComputeOutcomeUnknownError(
                        f"request '{seen.request_id}' is {seen.status}; reconcile before retrying"
                    )

            if cacheable and q_vec is not None:
                self._evict_expired_locked()
                best_eid: str | None = None
                best_sim = -1.0
                for eid in self._by_partition.get(part, set()):
                    entry = self._entries[eid]
                    if entry.vector is not None:
                        sim = _cosine(q_vec, entry.vector)
                        if sim >= self._threshold and sim > best_sim:
                            best_sim = sim
                            best_eid = eid
                if best_eid is not None:
                    entry = self._entries[best_eid]
                    self._entries.move_to_end(best_eid)
                    sem_hit = CacheResult(
                        f"hit-{next(self._seq)}", entry.text, LookupSource.SEMANTIC_CACHE, best_sim
                    )
                    if idempotency_key is not None:
                        self._idem[idempotency_key] = _IdemRecord(fp, "COMPLETED", sem_hit.request_id, sem_hit)
                    sem_result: CacheResult | None = sem_hit
                else:
                    sem_result = None
            else:
                sem_result = None

            if sem_result is None:
                # Single-flight coalescing for cacheable misses
                generation = self._generation.get(part, 0)
                flight_k = (part, norm, generation)
                if cacheable and flight_k in self._in_flight:
                    follower_wait = self._in_flight[flight_k]
                    follower_wait.waiters += 1
                    if idempotency_key is not None:  # own the key while waiting, like the leader does
                        req_id = f"wait-{next(self._seq)}"
                        self._idem[idempotency_key] = _IdemRecord(fp, "IN_PROGRESS", req_id)
                else:
                    req_id = f"cmp-{next(self._seq)}"
                    if idempotency_key is not None:
                        self._idem[idempotency_key] = _IdemRecord(fp, "IN_PROGRESS", req_id)
                    if cacheable:
                        leader_flight = _InFlight(threading.Event())
                        self._in_flight[flight_k] = leader_flight

        if sem_result is not None:
            self._emit_metric(LookupSource.SEMANTIC_CACHE)
            return sem_result

        # Follower path: wait outside lock on the single-flight leader
        if follower_wait is not None:
            finished = follower_wait.event.wait(timeout=wait_timeout_s)
            if (not finished or follower_wait.error is not None) and idempotency_key is not None:
                with self._lock:  # this caller computed nothing, so its key is free again
                    self._idem.pop(idempotency_key, None)
            if not finished:
                raise CacheWaitTimeoutError(f"timed out after {wait_timeout_s}s waiting for in-flight miss")
            if follower_wait.error is not None:
                raise follower_wait.error
            assert follower_wait.result is not None
            coalesced = CacheResult(
                follower_wait.result.request_id,
                follower_wait.result.text,
                LookupSource.COALESCED,
                1.0,
            )
            if idempotency_key is not None:
                with self._lock:
                    self._idem[idempotency_key] = _IdemRecord(
                        fp, "COMPLETED", coalesced.request_id, coalesced
                    )
            self._emit_metric(LookupSource.COALESCED)
            return coalesced

        # Leader path: execute upstream compute_fn strictly outside self._lock
        try:
            resp = compute_fn(req_id, prompt)
        except Exception as exc:
            err = ComputeOutcomeUnknownError(
                f"upstream compute outcome unknown for '{req_id}'; call reconcile_computation()"
            )
            with self._lock:
                self._unknown[req_id] = _UnknownComputation(
                    req_id, part, norm, q_vec, cacheable, idempotency_key, generation
                )
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = "UNKNOWN"
                if leader_flight is not None:
                    leader_flight.error = err
                    self._in_flight.pop(flight_k, None)
                    leader_flight.event.set()
            raise err from exc

        if not resp.ok:
            declined = ComputeDeclinedError(resp.reason or "upstream LLM declined request")
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._idem:
                    if self._idem[idempotency_key].request_id == req_id:
                        del self._idem[idempotency_key]
                if leader_flight is not None:
                    leader_flight.error = declined
                    self._in_flight.pop(flight_k, None)
                    leader_flight.event.set()
            raise declined

        result = CacheResult(req_id, resp.text, LookupSource.COMPUTED, 1.0)
        with self._lock:
            if cacheable and self._generation.get(part, 0) == generation:
                self._put_entry_locked(part, norm, q_vec, resp.text)
            if idempotency_key is not None and idempotency_key in self._idem:
                self._idem[idempotency_key].status = "COMPLETED"
                self._idem[idempotency_key].result = result
            if leader_flight is not None:
                leader_flight.result = result
                self._in_flight.pop(flight_k, None)
                leader_flight.event.set()

        self._emit_metric(LookupSource.COMPUTED)
        return result

    def reconcile_computation(
        self,
        request_id: str,
        completed_response: ComputeResponse | None,
    ) -> CacheResult | None:
        """Resolve an UNKNOWN timed-out computation so idempotency and cache stay consistent."""
        with self._lock:
            pending = self._unknown.pop(request_id, None)
            if pending is None:
                raise InvalidStateError(f"request '{request_id}' is not pending reconciliation")
            if completed_response is None or not completed_response.ok:
                if pending.idempotency_key is not None:
                    rec = self._idem.get(pending.idempotency_key)
                    if rec is not None and rec.request_id == request_id:
                        del self._idem[pending.idempotency_key]
                return None

            result = CacheResult(request_id, completed_response.text, LookupSource.COMPUTED, 1.0)
            if pending.cacheable and self._generation.get(pending.partition, 0) == pending.generation:
                self._put_entry_locked(pending.partition, pending.norm_prompt, pending.vector, completed_response.text)
            if pending.idempotency_key is not None and pending.idempotency_key in self._idem:
                self._idem[pending.idempotency_key].status = "COMPLETED"
                self._idem[pending.idempotency_key].result = result
            return result


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Emb:
        dim = 2

        def embed(self, text: str) -> tuple[float, ...]:
            return (1.0, 0.0)

    cache = SemanticCache(Emb())

    def slow(request_id: str, prompt: str) -> ComputeResponse:
        cache.invalidate_partition("t", "m")  # the source data changed meanwhile
        return ComputeResponse(ok=True, text="stale")

    assert cache.get_or_compute("t", "m", "q", slow).text == "stale"
    assert cache.size() == 0

    # A caller waiting on someone else's computation must still own its idempotency key.
    shared = SemanticCache(Emb())
    started, release = threading.Event(), threading.Event()

    def gated(request_id: str, prompt: str) -> ComputeResponse:
        started.set()
        assert release.wait(timeout=5.0)
        return ComputeResponse(ok=True, text="shared answer")

    waited: list[CacheResult] = []
    leader = threading.Thread(target=lambda: shared.get_or_compute("t", "m", "q1", gated))
    leader.start()
    assert started.wait(timeout=5.0)
    try:  # an impatient waiter computed nothing, so its key must be free again
        shared.get_or_compute("t", "m", "q1", gated, wait_timeout_s=0.01, idempotency_key="impatient")
        raise AssertionError("expected CacheWaitTimeoutError")
    except CacheWaitTimeoutError:
        assert "impatient" not in shared._idem
    follower = threading.Thread(
        target=lambda: waited.append(shared.get_or_compute("t", "m", "q1", gated, idempotency_key="k"))
    )
    follower.start()
    deadline = time.monotonic() + 5.0
    while sum(f.waiters for f in list(shared._in_flight.values())) < 2 and time.monotonic() < deadline:
        time.sleep(0.001)
    conflict = False
    try:
        shared.get_or_compute(
            "t", "m", "q2", lambda _r, _p: ComputeResponse(ok=True, text="other"), idempotency_key="k"
        )
    except IdempotencyConflictError:
        conflict = True
    release.set()
    leader.join()
    follower.join()
    assert conflict, "a waiting caller's key was reused for a different prompt"
    assert shared.get_or_compute("t", "m", "q1", gated, idempotency_key="k") == waited[0]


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

    class FakeEmbedder:
        dim = 6

        def __init__(self, cache_ref: list[SemanticCache]) -> None:
            self.calls = 0
            self.should_timeout = False
            self._cache_ref = cache_ref

        def embed(self, text: str) -> tuple[float, ...]:
            if self._cache_ref:
                assert not _is_held_here(self._cache_ref[0]._lock), "embedder must run outside cache lock"
            self.calls += 1
            if self.should_timeout:
                raise TimeoutError("embedder timed out")
            low = text.lower()
            if "refund" in low or "money back" in low:
                return (1.0, 0.05, 0.0, 0.0, 0.0, 0.0)
            if "reset password" in low or "forgot password" in low:
                return (0.0, 1.0, 0.05, 0.0, 0.0, 0.0)
            digest = hashlib.sha256(low.encode("utf-8")).digest()
            return (
                0.0,
                0.0,
                (digest[0] - 128) / 128.0,
                (digest[1] - 128) / 128.0,
                (digest[2] - 128) / 128.0,
                (digest[3] - 128) / 128.0 + 0.01,
            )

    now = [0.0]
    cache_ref: list[SemanticCache] = []
    emb = FakeEmbedder(cache_ref)
    metric_errors: list[Exception] = []

    def bad_metrics(_src: LookupSource) -> None:
        assert not _is_held_here(cache._lock), "metrics hook must run outside lock"
        raise RuntimeError("statsd down")

    cache = SemanticCache(
        embedder=emb,
        similarity_threshold=0.95,
        max_entries=2,
        ttl_s=60.0,
        clock=lambda: now[0],
        on_metric=bad_metrics,
        on_metric_error=metric_errors.append,
    )
    cache_ref.append(cache)

    llm_calls: list[str] = []

    def ok_llm(req_id: str, prompt: str) -> ComputeResponse:
        assert not _is_held_here(cache._lock), "compute_fn must run outside cache lock"
        llm_calls.append(req_id)
        return ComputeResponse(ok=True, text=f"Resp:{prompt}")

    print("=== 1. Compute, exact hit (skips embedder), semantic hit, & cross-tenant isolation ===")
    r1 = cache.get_or_compute("t1", "gpt-x", "How do I get a refund?", ok_llm, idempotency_key="k1")
    assert r1.source is LookupSource.COMPUTED and len(llm_calls) == 1
    emb_after_first = emb.calls
    # Exact normalized hit skips BOTH embedder and LLM!
    r2 = cache.get_or_compute("t1", "gpt-x", "  how do i get a refund? ", ok_llm)
    assert r2.source is LookupSource.EXACT_CACHE and emb.calls == emb_after_first and len(llm_calls) == 1
    # Semantically similar paraphrase hits semantic cache without calling LLM
    r3 = cache.get_or_compute("t1", "gpt-x", "Can I get my money back?", ok_llm)
    assert r3.source is LookupSource.SEMANTIC_CACHE and r3.text == r1.text and len(llm_calls) == 1
    # Different tenant NEVER sees t1's cached answer
    r_t2 = cache.get_or_compute("t2", "gpt-x", "How do I get a refund?", ok_llm)
    assert r_t2.source is LookupSource.COMPUTED and len(llm_calls) == 2
    # temperature > 0 bypasses cache
    r_temp = cache.get_or_compute("t1", "gpt-x", "How do I get a refund?", ok_llm, temperature=0.7)
    assert r_temp.source is LookupSource.COMPUTED and len(llm_calls) == 3
    assert len(metric_errors) == 5  # broken metrics never failed cache

    print("=== 2. LRU eviction & TTL expiration ===")
    assert cache.size() == 2  # max_entries=2 holds t1 refund + t2 refund
    cache.get_or_compute("t1", "gpt-x", "I forgot password", ok_llm)
    assert cache.size() == 2  # oldest entry evicted
    now[0] += 60.0
    assert cache.size() == 0  # all entries expired cleanly

    print("=== 3. Embedder timeout fails open; LLM decline not cached; LLM timeout -> UNKNOWN -> reconcile ===")
    emb.should_timeout = True
    r_fo = cache.get_or_compute("t1", "gpt-x", "weather today", ok_llm)
    assert r_fo.source is LookupSource.COMPUTED
    emb.should_timeout = False

    rejects(
        ComputeDeclinedError,
        lambda: cache.get_or_compute(
            "t1", "gpt-x", "bad prompt", lambda _id, _p: ComputeResponse(ok=False, reason="blocked"),
            idempotency_key="k-dec",
        ),
    )
    # Declined prompt was NOT cached and key was released for clean retry
    assert cache.get_or_compute("t1", "gpt-x", "bad prompt", ok_llm, idempotency_key="k-dec").source is LookupSource.COMPUTED

    def timeout_llm(_id: str, _p: str) -> ComputeResponse:
        raise TimeoutError("LLM timed out")

    rejects(
        ComputeOutcomeUnknownError,
        lambda: cache.get_or_compute("t1", "gpt-x", "slow q", timeout_llm, idempotency_key="k-to"),
    )
    (unk_id,) = cache.unknown_computations()
    rejects(
        ComputeOutcomeUnknownError,
        lambda: cache.get_or_compute("t1", "gpt-x", "slow q", ok_llm, idempotency_key="k-to"),
    )
    resolved = cache.reconcile_computation(unk_id, ComputeResponse(ok=True, text="Settled answer"))
    assert resolved is not None and not cache.unknown_computations()
    calls_before = len(llm_calls)
    assert cache.get_or_compute("t1", "gpt-x", "slow q", ok_llm, idempotency_key="k-to") == resolved
    assert len(llm_calls) == calls_before

    print("=== 4. Single-flight coalescing (10 concurrent misses -> 1 LLM call) & follower timeout safety ===")
    gate = threading.Event()
    sf_calls = [0]
    sf_lock = threading.Lock()

    def slow_compute(_id: str, p: str) -> ComputeResponse:
        with sf_lock:
            sf_calls[0] += 1
        gate.wait(timeout=10.0)
        return ComputeResponse(ok=True, text=f"Coalesced:{p}")

    results: list[CacheResult] = []
    r_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def caller() -> None:
        barrier.wait()
        res = cache.get_or_compute("t3", "gpt-x", "hot question", slow_compute, wait_timeout_s=10.0)
        with r_lock:
            results.append(res)

    threads = [threading.Thread(target=caller) for _ in range(10)]
    for t in threads:
        t.start()
    # A caller that arrives after the answer is cached gets a normal cache hit, so wait for all 9 first.
    deadline = time.monotonic() + 5.0
    while sum(f.waiters for f in list(cache._in_flight.values())) < 9 and time.monotonic() < deadline:
        time.sleep(0.001)
    # An impatient follower timing out must NOT break the leader or the other 9 followers
    rejects(
        CacheWaitTimeoutError,
        lambda: cache.get_or_compute("t3", "gpt-x", "hot question", slow_compute, wait_timeout_s=0.02),
    )
    gate.set()
    for t in threads:
        t.join()
    assert sf_calls[0] == 1 and len(results) == 10
    assert sum(1 for r in results if r.source is LookupSource.COMPUTED) == 1
    assert sum(1 for r in results if r.source is LookupSource.COALESCED) == 9

    print("Semantic Cache verified!")
    _check_review_fixes()
