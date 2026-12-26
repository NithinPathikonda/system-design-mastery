"""
Iterator Pattern (Behavioral) - SDE-III Implementation

Demonstrates Python's Iterator Protocol (`__iter__` / `__next__`) in two
real-world scenarios:
1. Lazy cursor-based `PaginatedStream`: re-iterable collection yielding
   independent lazy iterators that handle empty middle pages, guard against
   cyclic/stuck cursors (`PaginationCycleError`) and runaway page counts, and
   fetch only the pages actually consumed.
2. Fail-fast `VersionedCollection`: detects structural mutation during active
   iteration (`ConcurrentModificationError`) instead of silently skipping items.
"""

from __future__ import annotations
from dataclasses import dataclass
import itertools
import threading
from typing import Callable, Generic, Iterator, List, Optional, Set, Tuple, TypeVar

T = TypeVar("T")


class IterationError(Exception):
    """Base error for custom iterators."""


class PaginationCycleError(IterationError):
    """Raised when a paginated backend returns a cursor already visited."""


class MaxPagesExceededError(IterationError):
    """Raised when pagination exceeds the configured safety page cap."""


class ConcurrentModificationError(IterationError):
    """Raised when a fail-fast collection is mutated during active iteration."""


# ==============================================================================
# 1. LAZY CURSOR-BASED PAGINATED ITERATOR
# ==============================================================================

@dataclass(frozen=True)
class Page(Generic[T]):
    items: Tuple[T, ...]
    next_cursor: Optional[str] = None


PageFetcher = Callable[[Optional[str]], Page[T]]


class CursorIterator(Generic[T]):
    """
    Lazy single-pass Iterator over a paginated data source.

    Honors Python's Iterator Protocol:
    - __iter__() returns self.
    - Once exhausted (or aborted), subsequent __next__() calls continue raising StopIteration.
    - Skips empty middle pages while next_cursor is present.
    - Detects repeated cursors and enforces max_pages to prevent infinite loops.
    """

    def __init__(self, fetcher: PageFetcher[T], *, max_pages: int = 1000) -> None:
        if isinstance(max_pages, bool) or max_pages < 1:
            raise ValueError(f"max_pages must be >= 1, got {max_pages!r}")
        self._fetcher = fetcher
        self._max_pages = max_pages
        self._buffer: Tuple[T, ...] = ()
        self._idx = 0
        self._cursor: Optional[str] = None
        self._started = False
        self._exhausted = False
        self._pages_fetched = 0
        self._seen_cursors: Set[str] = set()

    def __iter__(self) -> Iterator[T]:
        return self

    def __next__(self) -> T:
        while True:
            if self._idx < len(self._buffer):
                item = self._buffer[self._idx]
                self._idx += 1
                return item

            if self._exhausted:
                raise StopIteration

            if self._started and self._cursor is None:
                self._exhausted = True
                raise StopIteration

            if self._pages_fetched >= self._max_pages:
                self._exhausted = True
                raise MaxPagesExceededError(f"exceeded max_pages={self._max_pages}")

            if self._started and self._cursor is not None:
                if self._cursor in self._seen_cursors:
                    self._exhausted = True
                    raise PaginationCycleError(f"repeated pagination cursor {self._cursor!r}")
                self._seen_cursors.add(self._cursor)

            self._started = True
            self._pages_fetched += 1
            page = self._fetcher(self._cursor)
            self._buffer = tuple(page.items)
            self._idx = 0
            self._cursor = page.next_cursor
            if not self._buffer and self._cursor is None:
                self._exhausted = True
                raise StopIteration


class PaginatedStream(Generic[T]):
    """
    Re-iterable Iterable: each call to `iter(stream)` returns a fresh,
    independent CursorIterator so multiple callers never share cursor state.
    """

    def __init__(self, fetcher: PageFetcher[T], *, max_pages: int = 1000) -> None:
        self._fetcher = fetcher
        self._max_pages = max_pages

    def __iter__(self) -> CursorIterator[T]:
        return CursorIterator(self._fetcher, max_pages=self._max_pages)


# ==============================================================================
# 2. FAIL-FAST VERSIONED COLLECTION ITERATOR
# ==============================================================================

class VersionedCollection(Generic[T]):
    """Collection whose iterator fails fast if the collection mutates mid-traversal."""

    def __init__(self, initial: Tuple[T, ...] = ()) -> None:
        self._items: List[T] = list(initial)
        self._version = 0
        self._lock = threading.Lock()

    def append(self, item: T) -> None:
        with self._lock:
            self._items.append(item)
            self._version += 1

    def remove(self, item: T) -> None:
        with self._lock:
            self._items.remove(item)
            self._version += 1

    def __iter__(self) -> Iterator[T]:
        with self._lock:
            expected_version = self._version
        idx = 0
        while True:
            with self._lock:
                if self._version != expected_version:
                    raise ConcurrentModificationError(
                        "collection was modified during active iteration"
                    )
                if idx >= len(self._items):
                    return
                item = self._items[idx]
                idx += 1
            yield item


if __name__ == "__main__":
    # 1. Lazy pagination, empty middle page handling, and independent re-iteration
    pages = {
        None: Page(("a", "b"), next_cursor="p2"),
        "p2": Page((), next_cursor="p3"),  # empty middle page (e.g., ACL-filtered)
        "p3": Page(("c",), next_cursor=None),
    }
    fetch_count = [0]

    def fetch(cursor: Optional[str]) -> Page[str]:
        fetch_count[0] += 1
        return pages[cursor]

    stream = PaginatedStream(fetch)

    # Lazy check: taking 2 items fetches ONLY page 1 (never touches p2 or p3)
    first_two = list(itertools.islice(stream, 2))
    assert first_two == ["a", "b"] and fetch_count[0] == 1

    # Full traversal skips empty middle page p2 and yields all 3 items
    assert list(stream) == ["a", "b", "c"]
    assert fetch_count[0] == 4  # 1 prior + 3 full-scan pages

    # Two independent iterators advance at different speeds without interfering
    it1, it2 = iter(stream), iter(stream)
    assert next(it1) == "a" and next(it1) == "b"
    assert next(it2) == "a"
    assert next(it1) == "c" and next(it2) == "b"
    # Once exhausted, repeated next() keeps raising StopIteration
    for _ in range(2):
        try:
            next(it1)
            raise AssertionError("exhausted iterator must keep raising StopIteration")
        except StopIteration:
            pass

    # 2. Edge case: cyclic/stuck backend cursor raises PaginationCycleError (no infinite loop)
    stuck_stream = PaginatedStream(lambda _c: Page(("x",), next_cursor="same_cursor"))
    try:
        list(stuck_stream)
        raise AssertionError("cyclic cursor must raise PaginationCycleError")
    except PaginationCycleError:
        pass

    # 3. Edge case: runaway pagination capped by max_pages
    endless_seq = [0]

    def endless_fetch(_c: Optional[str]) -> Page[int]:
        endless_seq[0] += 1
        return Page((endless_seq[0],), next_cursor=f"c{endless_seq[0]}")

    try:
        list(PaginatedStream(endless_fetch, max_pages=3))
        raise AssertionError("runaway pagination must hit MaxPagesExceededError")
    except MaxPagesExceededError:
        assert endless_seq[0] == 3

    # 4. Edge case: backend error propagates cleanly
    def failing_fetch(cursor: Optional[str]) -> Page[str]:
        if cursor == "p2":
            raise ConnectionError("page 2 network timeout")
        return Page(("first",), next_cursor="p2")

    err_it = iter(PaginatedStream(failing_fetch))
    assert next(err_it) == "first"
    try:
        next(err_it)
        raise AssertionError("backend error must propagate")
    except ConnectionError:
        pass

    # 5. Edge case: fail-fast VersionedCollection detects mutation during iteration
    col = VersionedCollection(("one", "two", "three"))
    it = iter(col)
    assert next(it) == "one"
    col.append("four")
    try:
        next(it)
        raise AssertionError("mutating collection mid-iteration must raise ConcurrentModificationError")
    except ConcurrentModificationError:
        pass
    # Fresh iterator sees the updated state cleanly
    assert list(col) == ["one", "two", "three", "four"]

    print("Iterator pattern verified!")
