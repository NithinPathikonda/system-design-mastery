"""
Liskov Substitution Principle (LSP) - SDE-III Refactored

Subtypes must honor the behavioral contract (preconditions, postconditions,
invariants, and exception guarantees) of their base type.

Demonstrates:
1. Capability segregation (ReadableStore vs WritableStore) instead of raising
   NotImplementedError in a ReadOnlyStore subclass.
2. Shared behavioral contract verification across multiple WritableStore subtypes.
3. Immutable shapes (Rectangle, Square) avoiding mutable Rectangle/Square breakage.
4. Covariant Sequence[T] parameters (unlike invariant list[T]) for safe substitution.
"""

from __future__ import annotations
from dataclasses import dataclass
import threading
from typing import Dict, Optional, Protocol, Sequence


class StoreError(Exception):
    """Base domain error for key-value stores."""


class InvalidKeyError(StoreError):
    """Raised when a key is blank."""


# --- 1. Segregated Storage Contracts (No NotImplementedError surprises) -------

class ReadableStore(Protocol):
    def get(self, key: str) -> Optional[bytes]: ...


class WritableStore(ReadableStore, Protocol):
    def put(self, key: str, value: bytes) -> None: ...
    def delete(self, key: str) -> bool: ...


class ReadOnlySnapshotStore:
    """Implements ONLY ReadableStore — never pretends to support put/delete."""

    def __init__(self, initial: Dict[str, bytes]) -> None:
        self._data: Dict[str, bytes] = {k: bytes(v) for k, v in initial.items()}

    def get(self, key: str) -> Optional[bytes]:
        if not key.strip():
            raise InvalidKeyError("key must be non-empty")
        return self._data.get(key)


class InMemoryStore:
    """Thread-safe WritableStore honoring all behavioral postconditions."""

    def __init__(self) -> None:
        self._data: Dict[str, bytes] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[bytes]:
        if not key.strip():
            raise InvalidKeyError("key must be non-empty")
        with self._lock:
            return self._data.get(key)

    def put(self, key: str, value: bytes) -> None:
        if not key.strip():
            raise InvalidKeyError("key must be non-empty")
        with self._lock:
            self._data[key] = bytes(value)

    def delete(self, key: str) -> bool:
        if not key.strip():
            raise InvalidKeyError("key must be non-empty")
        with self._lock:
            return self._data.pop(key, None) is not None


class AuditedStore:
    """Second WritableStore subtype that logs writes while preserving exact store semantics."""

    def __init__(self, backing: WritableStore) -> None:
        self._backing = backing
        self.write_count = 0
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[bytes]:
        return self._backing.get(key)

    def put(self, key: str, value: bytes) -> None:
        self._backing.put(key, value)
        with self._lock:
            self.write_count += 1

    def delete(self, key: str) -> bool:
        return self._backing.delete(key)


def verify_writable_store_contract(store: WritableStore) -> None:
    """
    Behavioral contract test: ANY subtype of WritableStore must pass identically.
    Checks preconditions (blank key), postconditions (put -> get, delete -> None),
    and isolation (distinct keys never collide).
    """
    assert store.get("missing") is None
    store.put("k1", b"alpha")
    store.put("k2", b"beta")
    assert store.get("k1") == b"alpha"
    assert store.get("k2") == b"beta"

    # Overwriting updates k1 without touching k2
    store.put("k1", b"gamma")
    assert store.get("k1") == b"gamma" and store.get("k2") == b"beta"

    assert store.delete("k1") is True
    assert store.delete("k1") is False
    assert store.get("k1") is None

    for bad_op in (
        lambda: store.get("   "),
        lambda: store.put("", b"x"),
        lambda: store.delete(""),
    ):
        try:
            bad_op()
            raise AssertionError("blank key must raise InvalidKeyError")
        except InvalidKeyError:
            pass


# --- 2. Immutable Shapes (Avoiding Mutable Square/Rectangle LSP Breakage) -----

class Shape(Protocol):
    def area(self) -> int: ...


@dataclass(frozen=True)
class Rectangle:
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("width and height must be positive")

    def area(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class Square:
    side: int

    def __post_init__(self) -> None:
        if self.side <= 0:
            raise ValueError("side must be positive")

    def area(self) -> int:
        return self.side * self.side


def total_area(shapes: Sequence[Shape]) -> int:
    """Accepts Sequence[Shape] (covariant), so list[Square] is safely substitutable."""
    return sum(s.area() for s in shapes)


if __name__ == "__main__":
    # 1. Every WritableStore implementation passes the exact same behavioral contract
    raw_store = InMemoryStore()
    audited_store = AuditedStore(InMemoryStore())
    verify_writable_store_contract(raw_store)
    verify_writable_store_contract(audited_store)
    assert audited_store.write_count == 3

    # 2. ReadOnlySnapshotStore satisfies ReadableStore without faking WritableStore
    ro = ReadOnlySnapshotStore({"config": b"v1"})
    assert ro.get("config") == b"v1"
    assert ro.get("unknown") is None
    assert not hasattr(ro, "put")

    # 3. Immutable Rectangle and Square are cleanly substitutable behind Shape
    squares: list[Square] = [Square(3), Square(4)]
    rects: list[Rectangle] = [Rectangle(2, 5)]
    assert total_area(squares) == 25
    assert total_area(rects) == 10
    assert total_area([Square(3), Rectangle(2, 5)]) == 19

    # 4. Edge case: a broken subtype violating postcondition (returning stale/empty value) fails contract
    class BrokenNoOpStore:
        def get(self, key: str) -> Optional[bytes]:
            if not key.strip():
                raise InvalidKeyError("blank")
            return None

        def put(self, key: str, value: bytes) -> None:
            pass  # silently drops writes!

        def delete(self, key: str) -> bool:
            return False

    try:
        verify_writable_store_contract(BrokenNoOpStore())
        raise AssertionError("BrokenNoOpStore must fail behavioral contract")
    except AssertionError as err:
        assert "must fail" not in str(err)

    print("Liskov Substitution Principle verified!")
