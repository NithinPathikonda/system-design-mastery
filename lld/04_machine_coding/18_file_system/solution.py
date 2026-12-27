"""
In-Memory File System - SDE-III Machine Coding Solution

Highlights:
- Composite directory/file tree with POSIX-style path normalization (., .., slashes).
- Atomic check-and-update for quota enforcement, directory traversal, cycle-safe move,
  and recursive delete with exact byte accounting.
- Idempotent write_file / append via idempotency_key (retries never double-append).
- Composable Specification filters (And/Or/Not) executed strictly outside the lock on
  immutable FileStat snapshots.
- Path-prefix event watchers notified outside the lock with full error isolation.
"""

from __future__ import annotations

import fnmatch
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class FileSystemError(Exception):
    """Base error for in-memory file system."""


class InvalidPathError(FileSystemError):
    """Raised when a path is empty, relative, or contains illegal characters."""


class PathNotFoundError(FileSystemError):
    """Raised when a path or parent directory does not exist."""


class PathExistsError(FileSystemError):
    """Raised when creating a path that already exists."""


class NotADirectoryError_(FileSystemError):
    """Raised when a directory is expected (e.g. parent component is a file)."""


class IsADirectoryError_(FileSystemError):
    """Raised when a file operation targets a directory."""


class DirectoryNotEmptyError(FileSystemError):
    """Raised when deleting a non-empty directory without recursive=True."""


class QuotaExceededError(FileSystemError):
    """Raised when a write would exceed max_total_bytes."""


class InvalidOperationError(FileSystemError):
    """Raised for invalid tree operations such as moving a directory into itself."""


class IdempotencyConflictError(FileSystemError):
    """Raised when an idempotency_key is reused with different write parameters."""


# ---------------------------------------------------------------------------
# Models & Events
# ---------------------------------------------------------------------------


class EventType(Enum):
    CREATED = auto()
    MODIFIED = auto()
    DELETED = auto()
    MOVED = auto()


@dataclass(frozen=True)
class FileStat:
    path: str
    name: str
    is_dir: bool
    size: int
    created_at: float
    modified_at: float
    version: int


@dataclass(frozen=True)
class FSEvent:
    event_type: EventType
    path: str
    old_path: str | None = None
    size: int = 0


Watcher = Callable[[FSEvent], None]
WatcherErrorHook = Callable[[Watcher, Exception], None]


# ---------------------------------------------------------------------------
# Specification Pattern for Search
# ---------------------------------------------------------------------------


class SearchFilter(Protocol):
    def matches(self, stat: FileStat) -> bool: ...


@dataclass(frozen=True)
class ExtensionFilter:
    ext: str  # e.g. ".py" or "py"

    def matches(self, stat: FileStat) -> bool:
        if stat.is_dir:
            return False
        suffix = self.ext if self.ext.startswith(".") else f".{self.ext}"
        return stat.name.endswith(suffix)


@dataclass(frozen=True)
class MinSizeFilter:
    min_bytes: int

    def matches(self, stat: FileStat) -> bool:
        return not stat.is_dir and stat.size >= self.min_bytes


@dataclass(frozen=True)
class NameGlobFilter:
    pattern: str

    def matches(self, stat: FileStat) -> bool:
        return fnmatch.fnmatch(stat.name, self.pattern)


@dataclass(frozen=True)
class AndFilter:
    left: SearchFilter
    right: SearchFilter

    def matches(self, stat: FileStat) -> bool:
        return self.left.matches(stat) and self.right.matches(stat)


@dataclass(frozen=True)
class OrFilter:
    left: SearchFilter
    right: SearchFilter

    def matches(self, stat: FileStat) -> bool:
        return self.left.matches(stat) or self.right.matches(stat)


@dataclass(frozen=True)
class NotFilter:
    inner: SearchFilter

    def matches(self, stat: FileStat) -> bool:
        return not self.inner.matches(stat)


# ---------------------------------------------------------------------------
# Internal Composite Tree Nodes
# ---------------------------------------------------------------------------


@dataclass
class _FSNode:
    name: str
    created_at: float
    modified_at: float
    version: int = 1


@dataclass
class _FileNode(_FSNode):
    content: bytes = b""

    @property
    def size(self) -> int:
        return len(self.content)


@dataclass
class _DirNode(_FSNode):
    children: dict[str, _FSNode] = field(default_factory=dict)


def _normalize_path(path: str) -> tuple[str, tuple[str, ...]]:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise InvalidPathError(f"path must be absolute and contain no null bytes: {path!r}")
    parts: list[str] = []
    for seg in path.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    canonical = "/" + "/".join(parts)
    return canonical, tuple(parts)


def _subtree_bytes(node: _FSNode) -> int:
    if isinstance(node, _FileNode):
        return node.size
    assert isinstance(node, _DirNode)
    return sum(_subtree_bytes(child) for child in node.children.values())


# ---------------------------------------------------------------------------
# In-Memory File System
# ---------------------------------------------------------------------------


class InMemoryFileSystem:
    def __init__(
        self,
        max_total_bytes: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_watcher_error: WatcherErrorHook | None = None,
    ) -> None:
        if max_total_bytes is not None and (isinstance(max_total_bytes, bool) or max_total_bytes < 0):
            raise InvalidOperationError("max_total_bytes must be >= 0")
        self._max_total_bytes = max_total_bytes
        self._clock = clock
        self._on_watcher_error = on_watcher_error
        now = self._clock()
        self._root = _DirNode(name="", created_at=now, modified_at=now)
        self._used_bytes = 0
        # idempotency_key -> (fingerprint, FileStat)
        self._idempotency: dict[str, tuple[tuple[str, bytes, bool], FileStat]] = {}
        self._watchers: list[tuple[str, Watcher]] = []
        self._lock = threading.Lock()

    @property
    def used_bytes(self) -> int:
        with self._lock:
            return self._used_bytes

    def watch(self, prefix: str, watcher: Watcher) -> None:
        canonical, _ = _normalize_path(prefix)
        with self._lock:
            self._watchers.append((canonical, watcher))

    def _resolve_locked(self, parts: tuple[str, ...]) -> _FSNode:
        curr: _FSNode = self._root
        for part in parts:
            if not isinstance(curr, _DirNode):
                raise NotADirectoryError_(f"'{curr.name}' is not a directory")
            if part not in curr.children:
                raise PathNotFoundError(f"path component '{part}' not found")
            curr = curr.children[part]
        return curr

    def _resolve_parent_locked(
        self, parts: tuple[str, ...], create_parents: bool = False
    ) -> tuple[_DirNode, str]:
        if not parts:
            raise InvalidOperationError("operation cannot target root '/'")
        curr: _FSNode = self._root
        now = self._clock()
        for part in parts[:-1]:
            if not isinstance(curr, _DirNode):
                raise NotADirectoryError_(f"'{curr.name}' is not a directory")
            nxt = curr.children.get(part)
            if nxt is None:
                if not create_parents:
                    raise PathNotFoundError(f"parent directory '{part}' not found")
                nxt = _DirNode(name=part, created_at=now, modified_at=now)
                curr.children[part] = nxt
                curr.modified_at = now
                curr.version += 1
            elif not isinstance(nxt, _DirNode):
                raise NotADirectoryError_(f"'{part}' is a file, not a directory")
            curr = nxt
        assert isinstance(curr, _DirNode)
        return curr, parts[-1]

    @staticmethod
    def _make_stat(canonical: str, node: _FSNode) -> FileStat:
        is_dir = isinstance(node, _DirNode)
        size = 0 if is_dir else node.size  # type: ignore[union-attr]
        return FileStat(
            path=canonical,
            name="/" if canonical == "/" else node.name,
            is_dir=is_dir,
            size=size,
            created_at=node.created_at,
            modified_at=node.modified_at,
            version=node.version,
        )

    def _collect_watchers_locked(
        self, path: str, old_path: str | None = None, removed: str | None = None
    ) -> list[Watcher]:
        matched: list[Watcher] = []
        for prefix, watcher in self._watchers:
            if self._prefix_matches(prefix, path) or (
                old_path is not None and self._prefix_matches(prefix, old_path)
                or (removed is not None and self._prefix_matches(removed, prefix))
            ):
                matched.append(watcher)
        return matched

    @staticmethod
    def _prefix_matches(prefix: str, path: str) -> bool:
        if prefix == "/":
            return True
        return path == prefix or path.startswith(prefix + "/")

    def _dispatch(self, event: FSEvent, watchers: list[Watcher]) -> None:
        for watcher in watchers:
            try:
                watcher(event)
            except Exception as exc:
                if self._on_watcher_error is not None:
                    try:
                        self._on_watcher_error(watcher, exc)
                    except Exception:
                        pass

    def mkdir(self, path: str, parents: bool = False, exist_ok: bool = False) -> FileStat:
        canonical, parts = _normalize_path(path)
        event: FSEvent | None = None
        watchers: list[Watcher] = []

        with self._lock:
            if not parts:
                if exist_ok or parents:
                    return self._make_stat("/", self._root)
                raise PathExistsError("root '/' already exists")

            parent, leaf = self._resolve_parent_locked(parts, create_parents=parents)
            existing = parent.children.get(leaf)
            if existing is not None:
                if isinstance(existing, _DirNode) and (exist_ok or parents):
                    return self._make_stat(canonical, existing)
                raise PathExistsError(f"path already exists: {canonical}")

            now = self._clock()
            node = _DirNode(name=leaf, created_at=now, modified_at=now)
            parent.children[leaf] = node
            parent.modified_at = now
            parent.version += 1
            stat = self._make_stat(canonical, node)
            event = FSEvent(EventType.CREATED, canonical, size=0)
            watchers = self._collect_watchers_locked(canonical)

        self._dispatch(event, watchers)
        return stat

    def write_file(
        self,
        path: str,
        data: bytes | str,
        append: bool = False,
        create_parents: bool = False,
        idempotency_key: str | None = None,
    ) -> FileStat:
        canonical, parts = _normalize_path(path)
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        if not parts:
            raise IsADirectoryError_("cannot write to root '/'")
        if idempotency_key is not None and not idempotency_key:
            raise InvalidOperationError("idempotency_key must be non-empty when provided")
        fingerprint = (canonical, raw, append)
        event: FSEvent | None = None
        watchers: list[Watcher] = []

        with self._lock:
            if idempotency_key is not None:
                seen = self._idempotency.get(idempotency_key)
                if seen is not None:
                    if seen[0] != fingerprint:
                        raise IdempotencyConflictError(
                            f"idempotency_key '{idempotency_key}' reused with different write parameters"
                        )
                    return seen[1]

            # Check existing path without mutating first so quota failure leaves no stray dirs
            existing_parent: _DirNode | None = self._root
            for part in parts[:-1]:
                nxt = existing_parent.children.get(part)
                if nxt is None:
                    if not create_parents:
                        raise PathNotFoundError(f"parent directory '{part}' not found")
                    existing_parent = None
                    break
                if not isinstance(nxt, _DirNode):
                    raise NotADirectoryError_(f"'{part}' is a file, not a directory")
                existing_parent = nxt

            leaf = parts[-1]
            existing = None if existing_parent is None else existing_parent.children.get(leaf)
            if isinstance(existing, _DirNode):
                raise IsADirectoryError_(f"cannot write to directory: {canonical}")

            now = self._clock()
            if existing is None:
                new_content = raw
                delta = len(new_content)
                ev_type = EventType.CREATED
            else:
                assert isinstance(existing, _FileNode)
                new_content = existing.content + raw if append else raw
                delta = len(new_content) - existing.size
                ev_type = EventType.MODIFIED

            if self._max_total_bytes is not None and self._used_bytes + delta > self._max_total_bytes:
                raise QuotaExceededError(
                    f"write needs {self._used_bytes + delta} bytes, quota is {self._max_total_bytes}"
                )

            parent = (
                existing_parent
                if existing_parent is not None
                else self._resolve_parent_locked(parts, create_parents=True)[0]
            )

            if existing is None:
                node = _FileNode(name=leaf, created_at=now, modified_at=now, content=new_content)
                parent.children[leaf] = node
                parent.modified_at = now
                parent.version += 1
            else:
                node = existing
                node.content = new_content
                node.modified_at = now
                node.version += 1

            self._used_bytes += delta
            stat = self._make_stat(canonical, node)
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = (fingerprint, stat)
            event = FSEvent(ev_type, canonical, size=node.size)
            watchers = self._collect_watchers_locked(canonical)

        self._dispatch(event, watchers)
        return stat

    def read_file(self, path: str) -> bytes:
        canonical, parts = _normalize_path(path)
        with self._lock:
            node = self._resolve_locked(parts)
            if isinstance(node, _DirNode):
                raise IsADirectoryError_(f"cannot read directory as file: {canonical}")
            assert isinstance(node, _FileNode)
            return node.content  # bytes is immutable

    def ls(self, path: str) -> list[str]:
        _, parts = _normalize_path(path)
        with self._lock:
            node = self._resolve_locked(parts)
            if isinstance(node, _FileNode):
                return [node.name]
            assert isinstance(node, _DirNode)
            return sorted(node.children.keys())

    def stat(self, path: str) -> FileStat:
        canonical, parts = _normalize_path(path)
        with self._lock:
            node = self._resolve_locked(parts)
            return self._make_stat(canonical, node)

    def delete(self, path: str, recursive: bool = False) -> None:
        canonical, parts = _normalize_path(path)
        with self._lock:
            parent, leaf = self._resolve_parent_locked(parts)
            node = parent.children.get(leaf)
            if node is None:
                raise PathNotFoundError(f"path not found: {canonical}")
            if isinstance(node, _DirNode) and node.children and not recursive:
                raise DirectoryNotEmptyError(f"directory not empty: {canonical}")
            reclaimed = _subtree_bytes(node)
            del parent.children[leaf]
            now = self._clock()
            parent.modified_at = now
            parent.version += 1
            self._used_bytes -= reclaimed
            event = FSEvent(EventType.DELETED, canonical, size=reclaimed)
            watchers = self._collect_watchers_locked(canonical, removed=canonical)

        self._dispatch(event, watchers)

    def move(self, src: str, dst: str) -> FileStat:
        src_canon, src_parts = _normalize_path(src)
        dst_canon, dst_parts = _normalize_path(dst)
        if not src_parts or not dst_parts:
            raise InvalidOperationError("cannot move root '/'")

        with self._lock:
            if src_canon == dst_canon:
                node = self._resolve_locked(src_parts)
                return self._make_stat(src_canon, node)

            # Prevent moving a directory into itself or any descendant (cycle check)
            if dst_canon.startswith(src_canon + "/"):
                raise InvalidOperationError(
                    f"cannot move directory '{src_canon}' into its descendant '{dst_canon}'"
                )

            src_parent, src_leaf = self._resolve_parent_locked(src_parts)
            node = src_parent.children.get(src_leaf)
            if node is None:
                raise PathNotFoundError(f"source not found: {src_canon}")

            dst_parent, dst_leaf = self._resolve_parent_locked(dst_parts)
            existing_dst = dst_parent.children.get(dst_leaf)
            if existing_dst is not None:
                raise PathExistsError(f"destination already exists: {dst_canon}")

            # Atomic detach and attach
            now = self._clock()
            del src_parent.children[src_leaf]
            node.name = dst_leaf
            node.modified_at = now
            node.version += 1
            dst_parent.children[dst_leaf] = node
            src_parent.modified_at = now
            src_parent.version += 1
            if dst_parent is not src_parent:
                dst_parent.modified_at = now
                dst_parent.version += 1

            stat = self._make_stat(dst_canon, node)
            event = FSEvent(
                EventType.MOVED,
                dst_canon,
                old_path=src_canon,
                size=_subtree_bytes(node),
            )
            watchers = self._collect_watchers_locked(dst_canon, old_path=src_canon, removed=src_canon)

        self._dispatch(event, watchers)
        return stat

    def search(self, root_path: str, criteria: SearchFilter) -> list[FileStat]:
        """Snapshot immutable FileStat entries under lock, then run user predicate lock-free."""
        canonical, parts = _normalize_path(root_path)
        candidates: list[FileStat] = []

        with self._lock:
            start = self._resolve_locked(parts)
            stack: list[tuple[str, _FSNode]] = [(canonical, start)]
            while stack:
                cur_path, node = stack.pop()
                candidates.append(self._make_stat(cur_path, node))
                if isinstance(node, _DirNode):
                    for child_name in sorted(node.children.keys(), reverse=True):
                        child_path = f"/{child_name}" if cur_path == "/" else f"{cur_path}/{child_name}"
                        stack.append((child_path, node.children[child_name]))

        # Evaluate user filter strictly outside self._lock
        matched = [st for st in candidates if criteria.matches(st)]
        return sorted(matched, key=lambda s: s.path)


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _check_review_fixes() -> None:
    fs = InMemoryFileSystem()
    fs.mkdir("/a/b", parents=True)
    seen: list[FSEvent] = []
    fs.watch("/a/b", seen.append)
    fs.move("/a", "/z")
    fs.mkdir("/a/b", parents=True)
    fs.delete("/a", recursive=True)
    assert seen[0].event_type is EventType.MOVED
    assert seen[-1].event_type is EventType.DELETED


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

    watcher_errors: list[Exception] = []
    seen_events: list[FSEvent] = []
    fs = InMemoryFileSystem(
        max_total_bytes=100,
        on_watcher_error=lambda _w, e: watcher_errors.append(e),
    )

    def crashing_watcher(_ev: FSEvent) -> None:
        assert not _is_held_here(fs._lock), "watcher must never run while holding fs lock"
        raise RuntimeError("indexer crashed")

    def recording_watcher(ev: FSEvent) -> None:
        assert not _is_held_here(fs._lock), "watcher must never run while holding fs lock"
        seen_events.append(ev)

    fs.watch("/", crashing_watcher)
    fs.watch("/src", recording_watcher)

    print("=== 1. Path normalization, mkdir, write/read, and watcher isolation ===")
    fs.mkdir("/src/app/../app//core", parents=True)
    assert fs.ls("/src") == ["app"]
    assert fs.ls("/src/app") == ["core"]
    st = fs.write_file("/src/app/core/main.py", b"print('hi')\n")
    assert st.size == 12 and fs.read_file("/src/app/core/main.py") == b"print('hi')\n"
    assert fs.ls("/src/app/core/main.py") == ["main.py"]
    rejects(NotADirectoryError_, lambda: fs.mkdir("/src/app/core/main.py/sub"))
    assert len(watcher_errors) == 2 and len(seen_events) == 2

    print("=== 2. Idempotent append prevents double-append on retry ===")
    a1 = fs.write_file("/src/app/core/main.py", b"# v2\n", append=True, idempotency_key="app-1")
    a2 = fs.write_file("/src/app/core/main.py", b"# v2\n", append=True, idempotency_key="app-1")
    assert a1 == a2
    assert fs.read_file("/src/app/core/main.py") == b"print('hi')\n# v2\n"
    rejects(
        IdempotencyConflictError,
        lambda: fs.write_file("/src/app/core/main.py", b"other", append=True, idempotency_key="app-1"),
    )

    print("=== 3. Quota enforcement on write, overwrite, and recursive delete ===")
    assert fs.used_bytes == 17
    rejects(QuotaExceededError, lambda: fs.write_file("/ghost/big.bin", b"x" * 84, create_parents=True))
    rejects(PathNotFoundError, lambda: fs.stat("/ghost"))  # atomic: no stray parent dir created
    assert fs.used_bytes == 17  # rejected write did not leak quota
    fs.write_file("/big.bin", b"x" * 83)
    assert fs.used_bytes == 100
    # Overwriting with smaller content frees quota
    fs.write_file("/big.bin", b"x" * 10)
    assert fs.used_bytes == 27
    rejects(DirectoryNotEmptyError, lambda: fs.delete("/src"))
    fs.delete("/src", recursive=True)
    assert fs.used_bytes == 10

    print("=== 4. Cycle-safe move and root protection ===")
    fs.mkdir("/a/b/c", parents=True)
    fs.write_file("/a/b/c/data.txt", b"hello")
    rejects(InvalidOperationError, lambda: fs.move("/a", "/a/b/c/loop"))
    rejects(InvalidOperationError, lambda: fs.move("/", "/elsewhere"))
    rejects(InvalidOperationError, lambda: fs.delete("/", recursive=True))
    fs.move("/a/b", "/b_moved")
    assert fs.read_file("/b_moved/c/data.txt") == b"hello"
    rejects(PathNotFoundError, lambda: fs.stat("/a/b"))

    print("=== 5. Composable search runs user predicates outside lock; failing predicate is safe ===")
    fs.write_file("/b_moved/c/app.py", b"1234567890")
    fs.write_file("/b_moved/c/tiny.py", b"12")

    class ReentrantFilter:
        def matches(self, stat: FileStat) -> bool:
            assert not _is_held_here(fs._lock), "search filter must never run while holding fs lock"
            # Re-entering fs.stat() must not deadlock
            _ = fs.stat(stat.path)
            return ExtensionFilter(".py").matches(stat) and MinSizeFilter(5).matches(stat)

    hits = fs.search("/", ReentrantFilter())
    assert [h.path for h in hits] == ["/b_moved/c/app.py"]

    class FailingFilter:
        def matches(self, stat: FileStat) -> bool:
            del stat
            raise TimeoutError("search predicate timed out")

    rejects(TimeoutError, lambda: fs.search("/", FailingFilter()))
    # Filesystem remains healthy after failed search
    combined = AndFilter(NameGlobFilter("*.py"), NotFilter(MinSizeFilter(5)))
    assert [h.path for h in fs.search("/", combined)] == ["/b_moved/c/tiny.py"]

    print("=== 6. Concurrency: 30 threads race to write 10-byte files under a 100-byte quota ===")
    qfs = InMemoryFileSystem(max_total_bytes=100)
    barrier = threading.Barrier(30)
    written_count = [0]
    c_lock = threading.Lock()

    def writer(i: int) -> None:
        barrier.wait()
        try:
            qfs.write_file(f"/f_{i}.bin", b"0123456789")
            with c_lock:
                written_count[0] += 1
        except QuotaExceededError:
            pass

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert written_count[0] == 10
    assert qfs.used_bytes == 100

    print("In-Memory File System verified!")
    _check_review_fixes()
