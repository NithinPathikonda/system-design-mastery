"""
Composite Pattern (Structural) - SDE-III Implementation
Scenario: File System Tree (FileNode leaf + DirectoryNode composite).

Allows callers to treat individual files and nested directory subtrees
uniformly through `FileSystemNode`. Prevents directory cycles up front,
rejects invalid/duplicate child names, exposes immutable child snapshots,
and uses iterative traversal so deep trees (>1,000 levels) never overflow
Python's recursion stack.
"""

from __future__ import annotations
from dataclasses import dataclass
import threading
from typing import Callable, Dict, List, Optional, Protocol, Tuple


class FileSystemError(Exception):
    """Base error for file system composite operations."""


class InvalidNodeError(FileSystemError):
    """Raised on invalid node names or negative file sizes."""


class DuplicateEntryError(FileSystemError):
    """Raised when adding a child whose name already exists in a directory."""


class CycleDetectedError(FileSystemError):
    """Raised when adding a directory would create a cycle in the tree."""


def _validate_name(name: str) -> str:
    clean = name.strip()
    if not clean or clean in {".", ".."} or "/" in clean or "\\" in clean:
        raise InvalidNodeError(f"invalid entry name: {name!r}")
    return clean


class FileSystemNode(Protocol):
    @property
    def name(self) -> str: ...
    def size_bytes(self) -> int: ...
    def find(self, predicate: Callable[[FileSystemNode], bool]) -> Tuple[FileSystemNode, ...]: ...


@dataclass(frozen=True)
class FileNode:
    """Leaf node with fixed byte size and no children."""

    _name: str
    _size: int

    def __post_init__(self) -> None:
        clean = _validate_name(self._name)
        object.__setattr__(self, "_name", clean)
        if isinstance(self._size, bool) or self._size < 0:
            raise InvalidNodeError(f"file size must be >= 0, got {self._size!r}")

    @property
    def name(self) -> str:
        return self._name

    def size_bytes(self) -> int:
        return self._size

    def find(self, predicate: Callable[[FileSystemNode], bool]) -> Tuple[FileSystemNode, ...]:
        return (self,) if predicate(self) else ()


class DirectoryNode:
    _tree_lock = threading.Lock()  # guards changes to the tree shape

    """Composite node containing FileNodes and/or nested DirectoryNodes."""

    def __init__(self, name: str) -> None:
        self._name = _validate_name(name)
        self._children: Dict[str, FileSystemNode] = {}
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self._name

    @property
    def children(self) -> Tuple[FileSystemNode, ...]:
        with self._lock:
            return tuple(self._children.values())

    def _contains_node_iterative(self, target: FileSystemNode) -> bool:
        stack: List[FileSystemNode] = [self]
        visited: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur is target:
                return True
            obj_id = id(cur)
            if obj_id in visited:
                continue
            visited.add(obj_id)
            if isinstance(cur, DirectoryNode):
                stack.extend(cur.children)
        return False

    def add(self, node: FileSystemNode) -> None:
        if node is self:
            raise CycleDetectedError(f"cannot add directory '{self._name}' to itself")
        # Cycle check and insert must be one step, or a.add(b) and b.add(a)
        # running together both pass the check and build a cycle.
        with DirectoryNode._tree_lock:
            if isinstance(node, DirectoryNode) and node._contains_node_iterative(self):
                raise CycleDetectedError(
                    f"adding '{node.name}' into '{self._name}' would create a cycle"
                )
            with self._lock:
                if node.name in self._children:
                    raise DuplicateEntryError(
                        f"entry '{node.name}' already exists in '{self._name}'"
                    )
                self._children[node.name] = node

    def remove(self, name: str) -> Optional[FileSystemNode]:
        with self._lock:
            return self._children.pop(name, None)

    def size_bytes(self) -> int:
        """Iterative DFS sum avoids RecursionError on deeply nested trees."""
        total = 0
        stack: List[FileSystemNode] = [self]
        while stack:
            cur = stack.pop()
            if isinstance(cur, DirectoryNode):
                stack.extend(cur.children)
            else:
                total += cur.size_bytes()
        return total

    def find(self, predicate: Callable[[FileSystemNode], bool]) -> Tuple[FileSystemNode, ...]:
        """Iterative pre-order DFS returning every matching node in deterministic order."""
        matches: List[FileSystemNode] = []
        stack: List[FileSystemNode] = [self]
        while stack:
            cur = stack.pop()
            if predicate(cur):
                matches.append(cur)
            if isinstance(cur, DirectoryNode):
                # Push in reverse order so children are visited in insertion order.
                for child in reversed(cur.children):
                    stack.append(child)
        return tuple(matches)


if __name__ == "__main__":
    # 1. Uniform treatment of Leaf (FileNode) and Composite (DirectoryNode)
    root = DirectoryNode("root")
    src = DirectoryNode("src")
    docs = DirectoryNode("docs")
    empty_dir = DirectoryNode("empty")

    f_main = FileNode("main.py", 1200)
    f_util = FileNode("util.py", 800)
    f_readme = FileNode("README.md", 500)

    src.add(f_main)
    src.add(f_util)
    docs.add(f_readme)
    root.add(src)
    root.add(docs)
    root.add(empty_dir)

    # Same API works identically on a single file, an empty directory, or the entire tree
    assert f_main.size_bytes() == 1200
    assert empty_dir.size_bytes() == 0
    assert src.size_bytes() == 2000
    assert root.size_bytes() == 2500

    py_files = root.find(lambda n: isinstance(n, FileNode) and n.name.endswith(".py"))
    assert [n.name for n in py_files] == ["main.py", "util.py"]

    # 2. Edge case: direct and indirect cycles are rejected up front
    try:
        src.add(src)
        raise AssertionError("self-cycle must fail")
    except CycleDetectedError:
        pass

    try:
        src.add(root)
        raise AssertionError("ancestor cycle must fail")
    except CycleDetectedError:
        pass

    # 3. Edge case: duplicate entry names and invalid names/sizes fail fast
    try:
        src.add(FileNode("main.py", 10))
        raise AssertionError("duplicate child name must fail")
    except DuplicateEntryError:
        pass

    for bad in (
        lambda: FileNode("a/b.txt", 10),
        lambda: FileNode("..", 10),
        lambda: FileNode("x.txt", -1),
        lambda: FileNode("x.txt", True),  # type: ignore[arg-type]
        lambda: DirectoryNode("   "),
    ):
        try:
            bad()
            raise AssertionError("invalid node input must raise InvalidNodeError")
        except InvalidNodeError:
            pass

    # 4. Edge case: deeply nested tree (depth=1500 > Python's 1000 recursion limit) works without RecursionError
    deep_root = DirectoryNode("d0")
    curr = deep_root
    for i in range(1, 1500):
        nxt = DirectoryNode(f"d{i}")
        curr.add(nxt)
        curr = nxt
    curr.add(FileNode("leaf.bin", 42))
    assert deep_root.size_bytes() == 42
    found_leaf = deep_root.find(lambda n: n.name == "leaf.bin")
    assert len(found_leaf) == 1 and found_leaf[0].size_bytes() == 42

    # 5. Edge case: removing a subtree updates size cleanly & children snapshot is immutable
    assert root.remove("src") is src
    assert root.size_bytes() == 500
    assert isinstance(root.children, tuple)

    # Regression: adding two directories into each other at once must not form a cycle
    for _ in range(200):
        left, right = DirectoryNode("left"), DirectoryNode("right")
        start = threading.Barrier(2)

        def link(parent: DirectoryNode, child: DirectoryNode) -> None:
            start.wait()
            try:
                parent.add(child)
            except CycleDetectedError:
                pass

        pair = [threading.Thread(target=link, args=p) for p in ((left, right), (right, left))]
        for t in pair:
            t.start()
        for t in pair:
            t.join(timeout=2.0)
        assert not (left.children and right.children)

    print("Composite pattern verified!")
