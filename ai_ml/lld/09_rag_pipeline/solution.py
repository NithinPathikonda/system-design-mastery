"""
RAG Pipeline (Chunking, Hybrid BM25 + Vector RRF Search, Live ACL, Citations)
SDE-III AI/ML Machine Coding Solution

Highlights:
- Overlapping word-based Chunker with deterministic chunk IDs (doc_id#chunk_idx).
- Hybrid retrieval combining BM25 lexical search + cosine vector search via RRF (k=60),
  strictly tenant-scoped and followed by fail-closed live ACL verification.
- Zero locks held during external calls (Embedder, ACLAuthorizer, LLMGenerator, listeners).
- Every external call tested for timeout, decline, retry, and concurrent requests;
  ambiguous LLM timeouts move to UNKNOWN and are resolvable via reconcile_generation().
- Citation verifier rejects any citation not present in the authorized retrieved context.
"""

from __future__ import annotations

import itertools
import math
import re
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class RAGError(Exception):
    """Base error for RAG pipeline."""


class InvalidInputError(RAGError):
    """Raised on empty text, bad chunk params, or invalid IDs."""


class EmbeddingError(RAGError):
    """Raised when the external embedder declines, times out, or returns bad dimensions."""


class ACLVerificationError(RAGError):
    """Raised when live ACL verification fails or times out (fail-closed)."""


class GenerationDeclinedError(RAGError):
    """Raised when the LLM definitively declines generation (e.g., safety refusal)."""


class GenerationOutcomeUnknownError(RAGError):
    """Raised when an LLM call timed out ambiguously; resolve via reconcile_generation()."""


class RequestInProgressError(RAGError):
    """Raised when a duplicate idempotency_key is already in flight."""


class IdempotencyConflictError(RAGError):
    """Raised when an idempotency_key is reused with different tenant/user/query."""


class InvalidCitationError(RAGError):
    """Raised when the model cites a chunk not present in the authorized retrieved context."""


class InvalidStateError(RAGError):
    """Raised when reconciling a request not in UNKNOWN state."""


# ---------------------------------------------------------------------------
# Data Models & External Protocols
# ---------------------------------------------------------------------------


class GenStatus(Enum):
    IN_PROGRESS = auto()
    COMPLETED = auto()
    UNKNOWN = auto()


@dataclass(frozen=True)
class Document:
    doc_id: str
    tenant_id: str
    title: str
    text: str

    def __post_init__(self) -> None:
        if not self.doc_id or not self.tenant_id or not self.text.strip():
            raise InvalidInputError("doc_id, tenant_id, and non-empty text are required")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str       # f"{doc_id}#{index}"
    doc_id: str
    tenant_id: str
    index: int
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: Chunk
    rrf_score: float
    bm25_rank: int | None
    vector_rank: int | None


@dataclass(frozen=True)
class GenerationResponse:
    ok: bool
    answer: str = ""
    cited_chunk_ids: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class RAGAnswer:
    request_id: str
    answer: str
    citations: tuple[str, ...]
    retrieved: tuple[RetrievedChunk, ...]


class Chunker(Protocol):
    def chunk(self, doc: Document) -> list[Chunk]: ...


class Embedder(Protocol):
    @property
    def dim(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...


class ACLAuthorizer(Protocol):
    def allowed_docs(self, tenant_id: str, user_id: str, doc_ids: Sequence[str]) -> frozenset[str]: ...


class LLMGenerator(Protocol):
    def generate(
        self,
        request_id: str,
        query: str,
        context: Sequence[RetrievedChunk],
    ) -> GenerationResponse: ...


QueryListener = Callable[[RAGAnswer], None]
ListenerErrorHook = Callable[[QueryListener, Exception], None]


# ---------------------------------------------------------------------------
# Built-in Chunker & Lexical Helpers
# ---------------------------------------------------------------------------


_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _normalize(vec: Sequence[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return tuple(0.0 for _ in vec)
    return tuple(v / norm for v in vec)


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


class OverlappingWordChunker:
    def __init__(self, chunk_words: int = 80, overlap_words: int = 20) -> None:
        if (
            isinstance(chunk_words, bool)
            or isinstance(overlap_words, bool)
            or chunk_words <= 0
            or not (0 <= overlap_words < chunk_words)
        ):
            raise InvalidInputError("require chunk_words > 0 and 0 <= overlap_words < chunk_words")
        self._chunk_words = chunk_words
        self._overlap_words = overlap_words

    def chunk(self, doc: Document) -> list[Chunk]:
        words = doc.text.split()
        if not words:
            return []
        step = self._chunk_words - self._overlap_words
        out: list[Chunk] = []
        idx = 0
        pos = 0
        while pos < len(words):
            piece = " ".join(words[pos : pos + self._chunk_words])
            out.append(Chunk(f"{doc.doc_id}#{idx}", doc.doc_id, doc.tenant_id, idx, piece))
            if pos + self._chunk_words >= len(words):
                break
            pos += step
            idx += 1
        return out


# ---------------------------------------------------------------------------
# Internal Index & Idempotency Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _IndexedChunk:
    chunk: Chunk
    vector: tuple[float, ...]   # unit-normalized
    term_freqs: Counter[str]
    length: int


@dataclass
class _IdemRecord:
    fingerprint: tuple[object, ...]
    status: GenStatus
    request_id: str
    answer: RAGAnswer | None = None


@dataclass(frozen=True)
class _UnknownGeneration:
    request_id: str
    idempotency_key: str | None
    retrieved: tuple[RetrievedChunk, ...]


# ---------------------------------------------------------------------------
# RAG Pipeline
# ---------------------------------------------------------------------------


class RAGPipeline:
    def __init__(
        self,
        embedder: Embedder,
        generator: LLMGenerator,
        acl: ACLAuthorizer | None = None,
        chunker: Chunker | None = None,
        rrf_k: int = 60,
        bm25_k1: float = 1.5,
        bm25_b: float = 0.75,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(rrf_k, bool) or rrf_k <= 0:
            raise InvalidInputError("rrf_k must be > 0")
        self._embedder = embedder
        self._generator = generator
        self._acl = acl
        self._chunker: Chunker = chunker or OverlappingWordChunker()
        self._rrf_k = rrf_k
        self._bm25_k1 = bm25_k1
        self._bm25_b = bm25_b
        self._on_listener_error = on_listener_error

        self._chunks: dict[tuple[str, str], _IndexedChunk] = {}  # (tenant_id, chunk_id) -> indexed chunk
        self._doc_chunks: dict[tuple[str, str], list[str]] = {}  # (tenant_id, doc_id) -> chunk_ids
        self._doc_freq: dict[str, Counter[str]] = {}      # tenant_id -> term -> chunk df
        self._idem: dict[str, _IdemRecord] = {}
        self._unknown: dict[str, _UnknownGeneration] = {}
        self._listeners: list[QueryListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_listener(self, listener: QueryListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def unknown_generations(self) -> list[str]:
        with self._lock:
            return list(self._unknown.keys())

    def _embed_checked(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        """Call external embedder strictly outside lock and validate output count & dimension."""
        try:
            raw = self._embedder.embed(texts)
        except Exception as exc:
            raise EmbeddingError(f"embedder failed: {exc}") from exc
        if len(raw) != len(texts):
            raise EmbeddingError(f"embedder returned {len(raw)} vectors for {len(texts)} texts")
        dim = self._embedder.dim
        normed: list[tuple[float, ...]] = []
        for vec in raw:
            if len(vec) != dim:
                raise EmbeddingError(f"expected embedding dim {dim}, got {len(vec)}")
            normed.append(_normalize(vec))
        return normed

    def ingest_document(self, doc: Document) -> list[str]:
        """Chunk and embed outside lock, then swap document chunks atomically under lock."""
        chunks = self._chunker.chunk(doc)
        if not chunks:
            raise InvalidInputError("document produced zero chunks")
        vectors = self._embed_checked([c.text for c in chunks])
        indexed = [
            _IndexedChunk(c, vec, Counter(_tokenize(c.text)), len(_tokenize(c.text)))
            for c, vec in zip(chunks, vectors)
        ]

        with self._lock:
            self._delete_doc_locked(doc.tenant_id, doc.doc_id)
            df = self._doc_freq.setdefault(doc.tenant_id, Counter())
            cids: list[str] = []
            for ic in indexed:
                self._chunks[(doc.tenant_id, ic.chunk.chunk_id)] = ic
                cids.append(ic.chunk.chunk_id)
                for term in ic.term_freqs:
                    df[term] += 1
            self._doc_chunks[(doc.tenant_id, doc.doc_id)] = cids
            return cids

    def delete_document(self, tenant_id: str, doc_id: str) -> bool:
        with self._lock:
            return self._delete_doc_locked(tenant_id, doc_id)

    def _delete_doc_locked(self, tenant_id: str, doc_id: str) -> bool:
        old_cids = self._doc_chunks.pop((tenant_id, doc_id), None)
        if not old_cids:
            return False
        df = self._doc_freq.get(tenant_id)
        for cid in old_cids:
            ic = self._chunks.pop((tenant_id, cid), None)
            if ic is not None and df is not None:
                for term in ic.term_freqs:
                    df[term] -= 1
                    if df[term] <= 0:
                        del df[term]
        return True

    def retrieve(
        self,
        tenant_id: str,
        user_id: str,
        query: str,
        top_k: int = 5,
    ) -> list[RetrievedChunk]:
        if not tenant_id or not user_id or not query.strip():
            raise InvalidInputError("tenant_id, user_id, and non-empty query are required")
        if isinstance(top_k, bool) or top_k <= 0:
            raise InvalidInputError("top_k must be > 0")

        # 1. Embed query strictly outside lock
        q_vec = self._embed_checked([query])[0]
        q_terms = _tokenize(query)

        # 2. Snapshot tenant's indexed chunks under lock, then score lock-free
        with self._lock:
            tenant_chunks = [ic for ic in self._chunks.values() if ic.chunk.tenant_id == tenant_id]
            df_snapshot = dict(self._doc_freq.get(tenant_id, {}))

        if not tenant_chunks:
            return []

        n_docs = len(tenant_chunks)
        avg_len = sum(ic.length for ic in tenant_chunks) / max(1, n_docs)

        bm25_scores: list[tuple[float, str]] = []
        vec_scores: list[tuple[float, str]] = []
        by_id = {ic.chunk.chunk_id: ic for ic in tenant_chunks}

        for ic in tenant_chunks:
            # BM25 lexical score
            score = 0.0
            for term in q_terms:
                tf = ic.term_freqs.get(term, 0)
                if tf == 0:
                    continue
                df = df_snapshot.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = tf + self._bm25_k1 * (1.0 - self._bm25_b + self._bm25_b * (ic.length / max(1.0, avg_len)))
                score += idf * (tf * (self._bm25_k1 + 1.0)) / denom
            if score > 0.0:
                bm25_scores.append((score, ic.chunk.chunk_id))
            vec_scores.append((_dot(q_vec, ic.vector), ic.chunk.chunk_id))

        bm25_scores.sort(key=lambda x: (-x[0], x[1]))
        vec_scores.sort(key=lambda x: (-x[0], x[1]))

        bm25_rank = {cid: rank for rank, (_, cid) in enumerate(bm25_scores, start=1)}
        vec_rank = {cid: rank for rank, (_, cid) in enumerate(vec_scores, start=1)}

        fused: list[RetrievedChunk] = []
        for cid in by_id:
            r_b = bm25_rank.get(cid)
            r_v = vec_rank.get(cid)
            rrf = (0.0 if r_b is None else 1.0 / (self._rrf_k + r_b)) + (
                0.0 if r_v is None else 1.0 / (self._rrf_k + r_v)
            )
            fused.append(RetrievedChunk(by_id[cid].chunk, rrf, r_b, r_v))
        fused.sort(key=lambda r: (-r.rrf_score, r.chunk.chunk_id))

        # Take an expanded candidate pool before live ACL verification so filtered docs don't starve top_k
        if self._acl is None:
            return fused[:top_k]
        # Walk the ranking in batches until top_k permitted chunks are found, so
        # documents the user cannot see never crowd out ones they can.
        permitted: list[RetrievedChunk] = []
        batch = max(top_k * 3, 20)
        for start in range(0, len(fused), batch):
            candidates = fused[start : start + batch]
            allowed = self._allowed_docs(tenant_id, user_id, candidates)
            permitted.extend(r for r in candidates if r.chunk.doc_id in allowed)
            if len(permitted) >= top_k:
                break
        return permitted[:top_k]

    def _allowed_docs(
        self, tenant_id: str, user_id: str, chunks: Sequence[RetrievedChunk]
    ) -> frozenset[str]:
        assert self._acl is not None
        doc_ids = list(dict.fromkeys(r.chunk.doc_id for r in chunks))
        try:
            return self._acl.allowed_docs(tenant_id, user_id, doc_ids)
        except Exception as exc:
            raise ACLVerificationError(f"live ACL verification failed (fail-closed): {exc}") from exc

    def _require_access(self, tenant_id: str, user_id: str, answer: RAGAnswer) -> None:
        """A stored answer quotes documents; access may have been revoked since."""
        if self._acl is None:
            return
        allowed = self._allowed_docs(tenant_id, user_id, answer.retrieved)
        if any(r.chunk.doc_id not in allowed for r in answer.retrieved):
            raise ACLVerificationError("access to a source of this answer was revoked")

    @staticmethod
    def _validate_citations(
        cited: Sequence[str],
        retrieved: Sequence[RetrievedChunk],
    ) -> tuple[str, ...]:
        allowed_ids = {r.chunk.chunk_id for r in retrieved}
        deduped = tuple(dict.fromkeys(cited))
        bad = [cid for cid in deduped if cid not in allowed_ids]
        if bad:
            raise InvalidCitationError(f"model cited unauthorized or nonexistent chunks: {bad}")
        return deduped

    def _notify(self, answer: RAGAnswer, listeners: list[QueryListener]) -> None:
        for listener in listeners:
            try:
                listener(answer)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass

    def query(
        self,
        tenant_id: str,
        user_id: str,
        query: str,
        top_k: int = 5,
        idempotency_key: str | None = None,
    ) -> RAGAnswer:
        if idempotency_key is not None and not idempotency_key:
            raise InvalidInputError("idempotency_key must be non-empty when provided")

        fp: tuple[object, ...] = (tenant_id, user_id, query, top_k)

        replay: RAGAnswer | None = None
        # Phase 1: atomic idempotency reservation
        with self._lock:
            if idempotency_key is not None:
                seen = self._idem.get(idempotency_key)
                if seen is not None:
                    if seen.fingerprint != fp:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different query/user"
                        )
                    if seen.status is GenStatus.COMPLETED and seen.answer is not None:
                        replay = seen.answer  # checked below, outside the lock
                    elif seen.status is GenStatus.UNKNOWN:
                        raise GenerationOutcomeUnknownError(
                            f"request '{seen.request_id}' is UNKNOWN; reconcile before retrying"
                        )
                    else:
                        raise RequestInProgressError(f"request '{seen.request_id}' is already in progress")
            if replay is None:
                req_id = f"rag-{next(self._seq)}"
                if idempotency_key is not None:
                    self._idem[idempotency_key] = _IdemRecord(fp, GenStatus.IN_PROGRESS, req_id)

        if replay is not None:
            self._require_access(tenant_id, user_id, replay)
            return replay

        # Phase 2: retrieval + live ACL outside lock
        try:
            retrieved = tuple(self.retrieve(tenant_id, user_id, query, top_k=top_k))
        except Exception:
            with self._lock:
                if idempotency_key is not None and self._idem.get(idempotency_key, None) is not None:
                    if self._idem[idempotency_key].request_id == req_id:
                        del self._idem[idempotency_key]
            raise

        # Phase 3: LLM generation strictly outside lock
        try:
            gen_res = self._generator.generate(req_id, query, retrieved)
        except Exception as exc:
            with self._lock:
                self._unknown[req_id] = _UnknownGeneration(req_id, idempotency_key, retrieved)
                if idempotency_key is not None and idempotency_key in self._idem:
                    self._idem[idempotency_key].status = GenStatus.UNKNOWN
            raise GenerationOutcomeUnknownError(
                f"LLM generation outcome unknown for '{req_id}'; call reconcile_generation()"
            ) from exc

        if not gen_res.ok:
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._idem:
                    if self._idem[idempotency_key].request_id == req_id:
                        del self._idem[idempotency_key]
            raise GenerationDeclinedError(gen_res.reason or "LLM declined generation")

        try:
            verified_citations = self._validate_citations(gen_res.cited_chunk_ids, retrieved)
        except Exception:
            with self._lock:
                if idempotency_key is not None and idempotency_key in self._idem:
                    if self._idem[idempotency_key].request_id == req_id:
                        del self._idem[idempotency_key]
            raise

        answer = RAGAnswer(req_id, gen_res.answer, verified_citations, retrieved)
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._idem:
                self._idem[idempotency_key].status = GenStatus.COMPLETED
                self._idem[idempotency_key].answer = answer
            listeners = list(self._listeners)

        self._notify(answer, listeners)
        return answer

    def reconcile_generation(
        self,
        request_id: str,
        completed_response: GenerationResponse | None,
    ) -> RAGAnswer | None:
        """
        Resolve an UNKNOWN generation after checking the LLM provider.
        - Pass GenerationResponse(ok=True, ...) if the provider actually completed it (marks COMPLETED).
        - Pass None if the provider did not complete it (clears idempotency so caller can safely retry).
        """
        with self._lock:
            pending = self._unknown.pop(request_id, None)
        if pending is None:
            raise InvalidStateError(f"request '{request_id}' is not pending reconciliation")

        if completed_response is None or not completed_response.ok:
            with self._lock:
                if pending.idempotency_key is not None:
                    rec = self._idem.get(pending.idempotency_key)
                    if rec is not None and rec.request_id == request_id:
                        del self._idem[pending.idempotency_key]
            return None

        try:
            verified_citations = self._validate_citations(completed_response.cited_chunk_ids, pending.retrieved)
        except Exception:
            with self._lock:
                self._unknown[request_id] = pending
            raise
        answer = RAGAnswer(request_id, completed_response.answer, verified_citations, pending.retrieved)
        with self._lock:
            if pending.idempotency_key is not None and pending.idempotency_key in self._idem:
                self._idem[pending.idempotency_key].status = GenStatus.COMPLETED
                self._idem[pending.idempotency_key].answer = answer
            listeners = list(self._listeners)
        self._notify(answer, listeners)
        return answer


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    class Emb:
        dim = 2

        def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
            return [(1.0, 0.0)] * len(texts)

    class Gen:
        def generate(
            self, request_id: str, query: str, context: Sequence[RetrievedChunk]
        ) -> GenerationResponse:
            return GenerationResponse(ok=True, answer="from documents")

    class Acl:
        denied: set[str] = set()

        def allowed_docs(
            self, tenant_id: str, user_id: str, doc_ids: Sequence[str]
        ) -> frozenset[str]:
            return frozenset(doc_ids) - self.denied

    acl = Acl()
    rag = RAGPipeline(Emb(), Gen(), acl)
    for i in range(30):
        rag.ingest_document(Document(f"d{i:02}", "t", "x", f"salary note {i}"))
    acl.denied = {f"d{i:02}" for i in range(29)}
    assert [r.chunk.doc_id for r in rag.retrieve("t", "u", "salary", top_k=1)] == ["d29"]
    rag.query("t", "u", "salary", top_k=1, idempotency_key="k")
    acl.denied = {f"d{i:02}" for i in range(30)}
    try:
        rag.query("t", "u", "salary", top_k=1, idempotency_key="k")
        raise AssertionError("replay must not leak a revoked document")
    except ACLVerificationError:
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

    # Deterministic 4-dim topic embedder (runs outside pipeline lock)
    class FakeEmbedder:
        dim = 4

        def __init__(self, pipe_ref: list[RAGPipeline]) -> None:
            self.fail_mode: str | None = None
            self._pipe_ref = pipe_ref

        def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
            if self._pipe_ref:
                assert not _is_held_here(self._pipe_ref[0]._lock), "embedder must run outside lock"
            if self.fail_mode == "timeout":
                raise TimeoutError("embedding endpoint timed out")
            if self.fail_mode == "bad_dim":
                return [(1.0, 2.0) for _ in texts]
            out: list[tuple[float, ...]] = []
            for t in texts:
                low = t.lower()
                out.append((
                    1.0 if any(w in low for w in ("refund", "billing", "money", "charge")) else 0.05,
                    1.0 if any(w in low for w in ("auth", "token", "login", "password")) else 0.05,
                    1.0 if any(w in low for w in ("deploy", "kubernetes", "rollout")) else 0.05,
                    0.1,
                ))
            return out

    class FakeACL:
        def __init__(self, pipe_ref: list[RAGPipeline]) -> None:
            self.revoked: set[tuple[str, str]] = set()  # (user_id, doc_id)
            self.should_timeout = False
            self._pipe_ref = pipe_ref

        def allowed_docs(self, tenant_id: str, user_id: str, doc_ids: Sequence[str]) -> frozenset[str]:
            del tenant_id
            if self._pipe_ref:
                assert not _is_held_here(self._pipe_ref[0]._lock), "ACL check must run outside lock"
            if self.should_timeout:
                raise TimeoutError("ACL service unavailable")
            return frozenset(d for d in doc_ids if (user_id, d) not in self.revoked)

    class FakeGenerator:
        def __init__(self, pipe_ref: list[RAGPipeline]) -> None:
            self.mode = "ok"  # "ok" | "timeout" | "decline" | "hallucinate" | "slow"
            self.calls: list[str] = []
            self.gate = threading.Event()
            self._pipe_ref = pipe_ref

        def generate(
            self,
            request_id: str,
            query: str,
            context: Sequence[RetrievedChunk],
        ) -> GenerationResponse:
            if self._pipe_ref:
                assert not _is_held_here(self._pipe_ref[0]._lock), "LLM generator must run outside lock"
            self.calls.append(request_id)
            if self.mode == "slow":
                self.gate.wait(timeout=2.0)
            if self.mode == "timeout":
                raise TimeoutError("LLM gateway timed out")
            if self.mode == "decline":
                return GenerationResponse(ok=False, reason="safety policy refusal")
            if self.mode == "hallucinate":
                return GenerationResponse(ok=True, answer="fake", cited_chunk_ids=("secret-doc#0",))
            cids = tuple(r.chunk.chunk_id for r in context[:1])
            return GenerationResponse(ok=True, answer=f"Answer for: {query}", cited_chunk_ids=cids)

    pipe_ref: list[RAGPipeline] = []
    emb = FakeEmbedder(pipe_ref)
    acl = FakeACL(pipe_ref)
    gen = FakeGenerator(pipe_ref)
    listener_errors: list[Exception] = []
    answers: list[RAGAnswer] = []

    pipe = RAGPipeline(
        embedder=emb,
        generator=gen,
        acl=acl,
        chunker=OverlappingWordChunker(chunk_words=10, overlap_words=3),
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    pipe_ref.append(pipe)

    def bad_listener(_a: RAGAnswer) -> None:
        assert not _is_held_here(pipe._lock), "listener must run outside lock"
        raise RuntimeError("audit logger down")

    pipe.add_listener(bad_listener)
    pipe.add_listener(answers.append)

    print("=== 1. Overlapping chunking, hybrid BM25+vector retrieval, and tenant isolation ===")
    cids = pipe.ingest_document(Document("policy-refund", "t1", "Refunds", "Error code ERR_4201 triggers automatic billing refund within five business days for annual subscriptions."))
    assert len(cids) == 2  # 14 words with chunk=10, overlap=3 -> 2 chunks
    pipe.ingest_document(Document("policy-auth", "t1", "Auth", "OAuth token rotation requires login refresh every fifteen minutes."))
    pipe.ingest_document(Document("secret-t2", "t2", "Secret", "Error code ERR_4201 tenant two private billing refund policy."))

    # Tenant t1 NEVER sees tenant t2's doc, and exact error code ERR_4201 boosts policy-refund to #1
    ans = pipe.query("t1", "alice", "how does ERR_4201 money return work", top_k=2, idempotency_key="q-1")
    assert ans.citations == ("policy-refund#0",)
    assert all(r.chunk.tenant_id == "t1" for r in ans.retrieved)
    assert len(listener_errors) == 1 and len(answers) == 1

    print("=== 2. Live ACL revocation & fail-closed on ACL timeout ===")
    acl.revoked.add(("alice", "policy-refund"))
    res_revoked = pipe.retrieve("t1", "alice", "ERR_4201 billing refund", top_k=2)
    assert all(r.chunk.doc_id != "policy-refund" for r in res_revoked)
    acl.should_timeout = True
    rejects(ACLVerificationError, lambda: pipe.retrieve("t1", "alice", "ERR_4201", top_k=2))
    acl.should_timeout = False
    acl.revoked.clear()

    print("=== 3. Hallucinated citation rejection & embedder failure checks ===")
    gen.mode = "hallucinate"
    rejects(InvalidCitationError, lambda: pipe.query("t1", "alice", "billing refund"))
    gen.mode = "ok"
    emb.fail_mode = "timeout"
    rejects(EmbeddingError, lambda: pipe.query("t1", "alice", "billing refund"))
    emb.fail_mode = "bad_dim"
    rejects(EmbeddingError, lambda: pipe.ingest_document(Document("d", "t1", "T", "hello world")))
    emb.fail_mode = None

    print("=== 4. External LLM call checks: retry, decline, timeout -> UNKNOWN -> reconcile, & 2 at once ===")
    # Retry with same idempotency_key returns cached answer without calling LLM again
    before_calls = len(gen.calls)
    assert pipe.query("t1", "alice", "how does ERR_4201 money return work", top_k=2, idempotency_key="q-1") == ans
    assert len(gen.calls) == before_calls
    rejects(IdempotencyConflictError, lambda: pipe.query("t1", "alice", "different query", top_k=2, idempotency_key="q-1"))

    # LLM decline clears idempotency so caller can retry cleanly
    gen.mode = "decline"
    rejects(GenerationDeclinedError, lambda: pipe.query("t1", "alice", "refund", idempotency_key="q-dec"))
    gen.mode = "ok"
    assert pipe.query("t1", "alice", "refund", idempotency_key="q-dec").citations == ("policy-refund#0",)

    # LLM timeout -> UNKNOWN -> blocks blind retry -> reconcile_generation resolves it cleanly!
    gen.mode = "timeout"
    rejects(GenerationOutcomeUnknownError, lambda: pipe.query("t1", "alice", "refund", idempotency_key="q-to"))
    (unk_id,) = pipe.unknown_generations()
    rejects(GenerationOutcomeUnknownError, lambda: pipe.query("t1", "alice", "refund", idempotency_key="q-to"))
    # Reconcile as completed by provider -> retry now returns the reconciled answer without calling LLM
    reconciled = pipe.reconcile_generation(
        unk_id, GenerationResponse(ok=True, answer="Resolved answer", cited_chunk_ids=("policy-refund#0",))
    )
    assert reconciled is not None and not pipe.unknown_generations()
    calls_before = len(gen.calls)
    assert pipe.query("t1", "alice", "refund", idempotency_key="q-to") == reconciled
    assert len(gen.calls) == calls_before

    # Two concurrent requests with the same idempotency_key at once: only 1 calls LLM, 2nd rejected IN_PROGRESS
    gen.mode = "slow"
    gen.gate.clear()
    out_t1: list[RAGAnswer] = []
    err_t2: list[Exception] = []

    t1 = threading.Thread(target=lambda: out_t1.append(pipe.query("t1", "alice", "refund", idempotency_key="q-race")))
    t1.start()
    while len(gen.calls) == calls_before:
        threading.Event().wait(0.002)
    try:
        pipe.query("t1", "alice", "refund", idempotency_key="q-race")
        raise AssertionError("concurrent duplicate must raise RequestInProgressError")
    except RequestInProgressError as exc:
        err_t2.append(exc)
    gen.gate.set()
    t1.join()
    assert len(out_t1) == 1 and len(err_t2) == 1
    assert pipe.query("t1", "alice", "refund", idempotency_key="q-race") == out_t1[0]

    # Document deletion removes chunks cleanly
    assert pipe.delete_document("t1", "policy-refund") is True
    assert all(r.chunk.doc_id != "policy-refund" for r in pipe.retrieve("t1", "alice", "ERR_4201"))

    # Two tenants ingesting the same doc_id must not overwrite or delete each other's chunks
    pipe.ingest_document(Document("shared-doc", "t1", "Policy", "alpha refund policy"))
    pipe.ingest_document(Document("shared-doc", "t2", "Policy", "beta invoice policy"))
    assert len(pipe.retrieve("t1", "alice", "alpha refund")) >= 1
    assert pipe.delete_document("t1", "shared-doc") is True
    t2_hits = pipe.retrieve("t2", "bob", "beta invoice")
    assert len(t2_hits) >= 1 and t2_hits[0].chunk.tenant_id == "t2"

    print("RAG Pipeline verified!")
    _check_review_fixes()
