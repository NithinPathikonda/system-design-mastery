"""
Proxy Pattern (Structural) - SDE-III Implementation

Demonstrates the two most tested GoF Proxy variants behind shared Protocols:
1. Protection Proxy (`ProtectedDocumentProxy`): enforces live ACL checks before
   delegating to the real store (failing closed if the policy check raises),
   so unauthorized callers never touch the backend or read another user's cache.
2. Virtual Proxy (`LazyModelProxy`): defers expensive model loading until first
   use, guarantees thread-safe single initialization under concurrent callers,
   recovers if the first load fails, and runs inference outside the init lock.
"""

from __future__ import annotations
from dataclasses import dataclass
import threading
from typing import Callable, Dict, List, Optional, Protocol, Set, Tuple


class ProxyError(Exception):
    """Base error for proxy access and loading."""


class AccessDeniedError(ProxyError):
    """Raised when a principal lacks permission for a resource."""


class DocumentNotFoundError(ProxyError):
    """Raised when a requested document does not exist."""


class SubjectLoadError(ProxyError):
    """Raised when a Virtual Proxy fails to initialize its real subject."""


# ==============================================================================
# 1. PROTECTION PROXY (ACCESS CONTROL + FAIL-CLOSED POLICY)
# ==============================================================================

@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[str]


class DocumentVault(Protocol):
    def read_document(self, principal: Principal, doc_id: str) -> str: ...


class RealDocumentVault:
    """Real subject storing sensitive documents."""

    def __init__(self, docs: Dict[str, str]) -> None:
        self._docs = dict(docs)
        self.read_calls = 0
        self._lock = threading.Lock()

    def read_document(self, principal: Principal, doc_id: str) -> str:
        with self._lock:
            self.read_calls += 1
            content = self._docs.get(doc_id)
        if content is None:
            raise DocumentNotFoundError(f"document '{doc_id}' not found")
        return content


PolicyCheck = Callable[[Principal, str], bool]


class ProtectedDocumentProxy:
    """
    Protection Proxy enforcing authorization BEFORE delegating or hitting cache.
    Fails closed if the policy callback raises an unexpected error.
    """

    def __init__(self, real_vault: DocumentVault, is_allowed: PolicyCheck) -> None:
        self._vault = real_vault
        self._is_allowed = is_allowed
        self._cache: Dict[str, str] = {}
        self._lock = threading.Lock()
        self.audit_log: List[Tuple[str, str, str]] = []

    def read_document(self, principal: Principal, doc_id: str) -> str:
        # Policy check always runs BEFORE cache lookup or backend access.
        try:
            allowed = bool(self._is_allowed(principal, doc_id))
        except Exception as exc:
            with self._lock:
                self.audit_log.append((principal.user_id, doc_id, "DENY_POLICY_ERROR"))
            raise AccessDeniedError(f"policy check failed for '{principal.user_id}': {exc}") from exc

        if not allowed:
            with self._lock:
                self.audit_log.append((principal.user_id, doc_id, "DENY"))
            raise AccessDeniedError(f"user '{principal.user_id}' cannot read '{doc_id}'")

        with self._lock:
            cached = self._cache.get(doc_id)
        if cached is not None:
            with self._lock:
                self.audit_log.append((principal.user_id, doc_id, "ALLOW_CACHE"))
            return cached

        # Backend read runs outside the proxy lock.
        content = self._vault.read_document(principal, doc_id)
        with self._lock:
            self._cache[doc_id] = content
            self.audit_log.append((principal.user_id, doc_id, "ALLOW_BACKEND"))
        return content


# ==============================================================================
# 2. VIRTUAL PROXY (THREAD-SAFE LAZY INITIALIZATION)
# ==============================================================================

class EmbeddingModel(Protocol):
    def embed(self, text: str) -> Tuple[float, ...]: ...


class HeavyEmbeddingModel:
    """Expensive real subject simulating multi-GB weight loading."""

    def __init__(self, model_name: str, scale: float = 1.0) -> None:
        self.model_name = model_name
        self._scale = scale

    def embed(self, text: str) -> Tuple[float, ...]:
        return (len(text) * self._scale, float(sum(ord(c) for c in text)) * self._scale)


class LazyModelProxy:
    """
    Virtual Proxy deferring HeavyEmbeddingModel construction until first embed().
    Thread-safe: concurrent callers share one load, failed loads are NOT cached,
    and embed() executes completely outside the initialization lock.
    """

    def __init__(self, loader: Callable[[], EmbeddingModel]) -> None:
        self._loader = loader
        self._real_model: Optional[EmbeddingModel] = None
        self._init_lock = threading.Lock()

    @property
    def is_loaded(self) -> bool:
        return self._real_model is not None

    def _ensure_loaded(self) -> EmbeddingModel:
        if self._real_model is not None:
            return self._real_model
        with self._init_lock:
            if self._real_model is None:
                try:
                    self._real_model = self._loader()
                except Exception as exc:
                    raise SubjectLoadError(f"failed to load real model: {exc}") from exc
            return self._real_model

    def embed(self, text: str) -> Tuple[float, ...]:
        model = self._ensure_loaded()
        # Inference runs completely outside _init_lock.
        return model.embed(text)


if __name__ == "__main__":
    # 1. Protection Proxy: blocks unauthorized callers before touching backend or cache
    vault = RealDocumentVault({"salary-2026": "CONFIDENTIAL: $250k"})
    allowed_users: Set[str] = {"hr-admin"}

    def live_acl(principal: Principal, doc_id: str) -> bool:
        return principal.user_id in allowed_users or "exec" in principal.roles

    proxy = ProtectedDocumentProxy(vault, is_allowed=live_acl)
    hr = Principal("hr-admin", frozenset({"hr"}))
    intern = Principal("intern-1", frozenset({"intern"}))

    # Unauthorized user denied without ever touching RealDocumentVault
    try:
        proxy.read_document(intern, "salary-2026")
        raise AssertionError("intern must be denied")
    except AccessDeniedError:
        pass
    assert vault.read_calls == 0

    # Authorized user populates proxy cache; intern is STILL denied even though doc is cached!
    assert proxy.read_document(hr, "salary-2026") == "CONFIDENTIAL: $250k"
    assert vault.read_calls == 1
    assert proxy.read_document(hr, "salary-2026") == "CONFIDENTIAL: $250k"
    assert vault.read_calls == 1  # served from cache

    try:
        proxy.read_document(intern, "salary-2026")
        raise AssertionError("cached document must NEVER bypass ACL check!")
    except AccessDeniedError:
        pass

    # 2. Edge case: revoking permission takes effect immediately even on cached doc
    allowed_users.remove("hr-admin")
    try:
        proxy.read_document(hr, "salary-2026")
        raise AssertionError("revoked user must be denied immediately")
    except AccessDeniedError:
        pass

    # 3. Edge case: failing policy service fails CLOSED (never leaks data)
    def broken_acl(_p: Principal, _d: str) -> bool:
        raise ConnectionError("ACL store unreachable")

    broken_proxy = ProtectedDocumentProxy(vault, is_allowed=broken_acl)
    try:
        broken_proxy.read_document(hr, "salary-2026")
        raise AssertionError("policy outage must fail closed with AccessDeniedError")
    except AccessDeniedError:
        pass
    assert broken_proxy.audit_log[-1][2] == "DENY_POLICY_ERROR"

    # 4. Virtual Proxy: lazy load, failure recovery, and exactly-once concurrent initialization
    load_attempts = [0]
    load_lock = threading.Lock()

    def flaky_then_ok_loader() -> EmbeddingModel:
        with load_lock:
            load_attempts[0] += 1
            attempt = load_attempts[0]
        if attempt == 1:
            raise OSError("checkpoint download interrupted")
        return HeavyEmbeddingModel("bge-small", scale=1.0)

    lazy = LazyModelProxy(flaky_then_ok_loader)
    assert not lazy.is_loaded and load_attempts[0] == 0

    # First call fails; proxy stays unloaded so retry works
    try:
        lazy.embed("hello")
        raise AssertionError("first load failure should raise SubjectLoadError")
    except SubjectLoadError:
        pass
    assert not lazy.is_loaded

    # 12 concurrent threads race on first successful load -> loader runs ONLY once more (total=2)
    barrier = threading.Barrier(12)
    vectors: List[Tuple[float, ...]] = []
    vec_lock = threading.Lock()

    def call_embed() -> None:
        barrier.wait()
        vec = lazy.embed("abc")
        with vec_lock:
            vectors.append(vec)

    threads = [threading.Thread(target=call_embed) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    assert lazy.is_loaded
    assert load_attempts[0] == 2  # 1 failed + 1 successful load shared by all 12 threads
    assert len(vectors) == 12 and all(v == (3.0, 294.0) for v in vectors)

    print("Proxy pattern verified!")
