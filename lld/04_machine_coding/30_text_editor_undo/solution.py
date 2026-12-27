"""
Text Editor with Piece Table & Undo/Redo - SDE-III Machine Coding Solution

Highlights:
- Piece Table buffer (immutable original buffer + append-only add buffer + Piece descriptors)
  so inserts and deletes never copy the entire document string.
- Command Pattern (InsertCommand, DeleteCommand, CompositeCommand) with bounded undo/redo
  history, cursor restoration, and optional consecutive-keystroke coalescing.
- Atomic grouped transactions (`with editor.group():` / `replace_all()`): all sub-edits undo
  or redo as a single step, and an exception mid-group rolls back partial edits automatically.
- Thread-safe via RLock with fault-isolated ChangeListeners invoked strictly outside the lock.
"""

from __future__ import annotations

import math
import threading
import time
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class EditorError(Exception):
    """Base error for text editor."""


class InvalidInputError(EditorError):
    """Raised on out-of-bounds positions, negative counts, booleans, or bad config."""


class HistoryEmptyError(EditorError):
    """Raised when undo() or redo() is called with no available history."""


class GroupStateError(EditorError):
    """Raised on unmatched end_group() or undo/redo inside an open edit group."""


# ---------------------------------------------------------------------------
# Piece Table Document Buffer
# ---------------------------------------------------------------------------


class BufferKind(Enum):
    ORIGINAL = auto()
    ADD = auto()


@dataclass(frozen=True)
class Piece:
    source: BufferKind
    start: int
    length: int


class PieceTable:
    """Append-only piece table supporting O(P) edits without copying the full document."""

    def __init__(self, initial_text: str = "") -> None:
        if not isinstance(initial_text, str):
            raise InvalidInputError("initial_text must be a str")
        self._original = initial_text
        self._add_parts: list[str] = []  # only ever appended to
        self._add_starts: list[int] = []  # offset where each part begins
        self._add_len = 0
        self._pieces: list[Piece] = (
            [Piece(BufferKind.ORIGINAL, 0, len(initial_text))] if initial_text else []
        )
        self._length = len(initial_text)

    def length(self) -> int:
        return self._length

    def text(self) -> str:
        return self.text_of(tuple(self._pieces))

    def pieces(self) -> tuple[Piece, ...]:
        return tuple(self._pieces)

    def text_of(self, pieces: tuple[Piece, ...]) -> str:
        """Text of an old or current piece list. Buffers never change, so old lists stay valid."""
        return "".join(self._read(p, 0, p.length) for p in pieces)

    def _read(self, piece: Piece, lo: int, hi: int) -> str:
        start, end = piece.start + lo, piece.start + hi
        if piece.source is BufferKind.ORIGINAL:
            return self._original[start:end]
        out: list[str] = []
        idx = bisect_right(self._add_starts, start) - 1
        while start < end:
            part = self._add_parts[idx][start - self._add_starts[idx] : end - self._add_starts[idx]]
            out.append(part)
            start += len(part)
            idx += 1
        return "".join(out)

    def substring(self, start: int, end: int) -> str:
        self._check_range(start, end)
        if start == end:
            return ""
        out: list[str] = []
        offset = 0
        for p in self._pieces:
            p_end = offset + p.length
            if p_end <= start:
                offset = p_end
                continue
            if offset >= end:
                break
            lo = max(start, offset) - offset
            hi = min(end, p_end) - offset
            out.append(self._read(p, lo, hi))
            offset = p_end
        return "".join(out)

    def insert(self, pos: int, text: str) -> None:
        if isinstance(pos, bool) or not isinstance(pos, int) or not (0 <= pos <= self._length):
            raise InvalidInputError(f"insert position {pos} out of range 0..{self._length}")
        if not isinstance(text, str):
            raise InvalidInputError("text must be a str")
        if not text:
            return

        add_start = self._add_len
        self._add_parts.append(text)
        self._add_starts.append(add_start)
        self._add_len += len(text)
        new_piece = Piece(BufferKind.ADD, add_start, len(text))

        if pos == self._length:
            # Coalesce adjacent append in the add buffer when possible
            if (
                self._pieces
                and self._pieces[-1].source is BufferKind.ADD
                and self._pieces[-1].start + self._pieces[-1].length == add_start
            ):
                last = self._pieces[-1]
                self._pieces[-1] = Piece(BufferKind.ADD, last.start, last.length + len(text))
            else:
                self._pieces.append(new_piece)
            self._length += len(text)
            return

        offset = 0
        for idx, p in enumerate(self._pieces):
            if pos == offset:
                self._pieces.insert(idx, new_piece)
                break
            if pos < offset + p.length:
                left_len = pos - offset
                right_len = p.length - left_len
                self._pieces[idx : idx + 1] = [
                    Piece(p.source, p.start, left_len),
                    new_piece,
                    Piece(p.source, p.start + left_len, right_len),
                ]
                break
            offset += p.length
        self._length += len(text)

    def delete(self, pos: int, count: int) -> str:
        if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
            raise InvalidInputError(f"invalid delete position {pos}")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise InvalidInputError(f"invalid delete count {count}")
        end = pos + count
        if end > self._length:
            raise InvalidInputError(f"delete range [{pos}, {end}) exceeds length {self._length}")
        if count == 0:
            return ""

        deleted = self.substring(pos, end)
        new_pieces: list[Piece] = []
        offset = 0
        for p in self._pieces:
            p_end = offset + p.length
            if p_end <= pos or offset >= end:
                new_pieces.append(p)
            else:
                if offset < pos:
                    new_pieces.append(Piece(p.source, p.start, pos - offset))
                if p_end > end:
                    cut = end - offset
                    new_pieces.append(Piece(p.source, p.start + cut, p.length - cut))
            offset = p_end
        self._pieces = new_pieces
        self._length -= count
        return deleted

    def _check_range(self, start: int, end: int) -> None:
        if (
            isinstance(start, bool)
            or isinstance(end, bool)
            or not isinstance(start, int)
            or not isinstance(end, int)
            or not (0 <= start <= end <= self._length)
        ):
            raise InvalidInputError(f"invalid range [{start}, {end}) for length {self._length}")


# ---------------------------------------------------------------------------
# Undoable Edit Commands
# ---------------------------------------------------------------------------


class EditCommand(Protocol):
    cursor_before: int
    cursor_after: int

    def apply(self, doc: PieceTable) -> None: ...
    def revert(self, doc: PieceTable) -> None: ...


@dataclass(frozen=True)
class InsertCommand:
    pos: int
    text: str
    cursor_before: int
    cursor_after: int
    timestamp: float = 0.0
    typed: bool = False  # built from single key presses, so the next key may join it

    def apply(self, doc: PieceTable) -> None:
        doc.insert(self.pos, self.text)

    def revert(self, doc: PieceTable) -> None:
        doc.delete(self.pos, len(self.text))


@dataclass(frozen=True)
class DeleteCommand:
    pos: int
    deleted_text: str
    cursor_before: int
    cursor_after: int

    def apply(self, doc: PieceTable) -> None:
        doc.delete(self.pos, len(self.deleted_text))

    def revert(self, doc: PieceTable) -> None:
        doc.insert(self.pos, self.deleted_text)


@dataclass(frozen=True)
class CompositeCommand:
    commands: tuple[EditCommand, ...]
    cursor_before: int
    cursor_after: int

    def apply(self, doc: PieceTable) -> None:
        for cmd in self.commands:
            cmd.apply(doc)

    def revert(self, doc: PieceTable) -> None:
        for cmd in reversed(self.commands):
            cmd.revert(doc)


@dataclass(frozen=True, eq=False)
class EditorSnapshot:
    """Cheap to create: it remembers the pieces and builds the full text only when asked."""

    pieces: tuple[Piece, ...]
    cursor: int
    version: int
    can_undo: bool
    can_redo: bool
    doc: PieceTable = field(repr=False)

    @property
    def text(self) -> str:
        return self.doc.text_of(self.pieces)

    def _values(self) -> tuple[object, ...]:
        return (self.text, self.cursor, self.version, self.can_undo, self.can_redo)

    def __eq__(self, other: object) -> bool:
        """Compare the text, not the pieces: equal pieces in two editors can mean different text."""
        if not isinstance(other, EditorSnapshot):
            return NotImplemented
        return self._values() == other._values()

    def __hash__(self) -> int:
        return hash(self._values())


ChangeListener = Callable[[EditorSnapshot], None]
ListenerErrorHook = Callable[[ChangeListener, Exception], None]


# ---------------------------------------------------------------------------
# Text Editor Service
# ---------------------------------------------------------------------------


class TextEditor:
    def __init__(
        self,
        initial_text: str = "",
        max_history: int = 100,
        coalesce_window_s: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(max_history, bool) or not isinstance(max_history, int) or max_history <= 0:
            raise InvalidInputError("max_history must be a positive integer")
        if isinstance(coalesce_window_s, bool) or not (
            math.isfinite(coalesce_window_s) and coalesce_window_s >= 0
        ):
            raise InvalidInputError("coalesce_window_s must be finite and >= 0")

        self._doc = PieceTable(initial_text)
        self._cursor = len(initial_text)
        self._version = 0
        self._max_history = max_history
        self._coalesce_window_s = coalesce_window_s
        self._clock = clock
        self._on_listener_error = on_listener_error

        self._undo_stack: deque[EditCommand] = deque(maxlen=max_history)
        self._redo_stack: list[EditCommand] = []
        self._group_stack: list[tuple[int, list[EditCommand]]] = []
        self._listeners: list[ChangeListener] = []
        self._lock = threading.RLock()

    def add_listener(self, listener: ChangeListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def snapshot(self) -> EditorSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def move_cursor(self, pos: int) -> int:
        with self._lock:
            if isinstance(pos, bool) or not isinstance(pos, int) or not (0 <= pos <= self._doc.length()):
                raise InvalidInputError(f"cursor {pos} out of range 0..{self._doc.length()}")
            self._cursor = pos
            return self._cursor

    def insert_text(self, text: str) -> EditorSnapshot:
        if not isinstance(text, str):
            raise InvalidInputError("text must be a str")
        if not text:
            return self.snapshot()

        with self._lock:
            before = self._cursor
            after = before + len(text)
            now = self._clock()
            typed = len(text) == 1 and not text.isspace()
            cmd = InsertCommand(before, text, before, after, now, typed)
            cmd.apply(self._doc)
            self._cursor = after
            self._record_command_locked(cmd)
            snap = self._snapshot_locked()
            listeners = list(self._listeners) if not self._group_stack else []

        self._notify(snap, listeners)
        return snap

    def delete_left(self, count: int = 1) -> EditorSnapshot:
        """Delete up to `count` characters to the left of the cursor (backspace)."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise InvalidInputError("count must be an integer >= 0")
        with self._lock:
            actual = min(count, self._cursor)
            if actual == 0:
                return self._snapshot_locked()
            pos = self._cursor - actual
            before = self._cursor
            deleted = self._doc.delete(pos, actual)
            self._cursor = pos
            cmd = DeleteCommand(pos, deleted, before, pos)
            self._record_command_locked(cmd)
            snap = self._snapshot_locked()
            listeners = list(self._listeners) if not self._group_stack else []

        self._notify(snap, listeners)
        return snap

    def delete_right(self, count: int = 1) -> EditorSnapshot:
        """Delete up to `count` characters to the right of the cursor (forward delete)."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise InvalidInputError("count must be an integer >= 0")
        with self._lock:
            actual = min(count, self._doc.length() - self._cursor)
            if actual == 0:
                return self._snapshot_locked()
            pos = self._cursor
            deleted = self._doc.delete(pos, actual)
            cmd = DeleteCommand(pos, deleted, pos, pos)
            self._record_command_locked(cmd)
            snap = self._snapshot_locked()
            listeners = list(self._listeners) if not self._group_stack else []

        self._notify(snap, listeners)
        return snap

    @contextmanager
    def group(self) -> Iterator[None]:
        """Group multiple edits into one atomic undo/redo command; rolls back on exception."""
        committed: list[tuple[EditorSnapshot, list[ChangeListener]]] = []
        with self._lock:
            with self._group_locked(committed):
                yield
        for snap, listeners in committed:
            self._notify(snap, listeners)

    @contextmanager
    def _group_locked(
        self,
        committed: list[tuple[EditorSnapshot, list[ChangeListener]]],
    ) -> Iterator[None]:
        """Caller holds the lock, and notifies about `committed` after releasing it."""
        self._group_stack.append((self._cursor, []))
        try:
            yield
        except BaseException:  # also Ctrl+C: a half-done group must never stay open
            cursor_before, sub_cmds = self._group_stack.pop()
            for cmd in reversed(sub_cmds):
                cmd.revert(self._doc)
            self._cursor = cursor_before
            raise
        else:
            cursor_before, sub_cmds = self._group_stack.pop()
            if sub_cmds:
                composite = CompositeCommand(tuple(sub_cmds), cursor_before, self._cursor)
                if self._group_stack:
                    self._group_stack[-1][1].append(composite)
                else:
                    self._undo_stack.append(composite)
                    self._redo_stack.clear()
                    self._version += 1
                    committed.append((self._snapshot_locked(), list(self._listeners)))

    def replace_all(self, target: str, replacement: str) -> int:
        """Replace every non-overlapping occurrence of `target` as one atomic undoable group."""
        if not isinstance(target, str) or not target:
            raise InvalidInputError("target must be a non-empty string")
        if not isinstance(replacement, str):
            raise InvalidInputError("replacement must be a str")

        committed: list[tuple[EditorSnapshot, list[ChangeListener]]] = []
        with self._lock:
            text = self._doc.text()
            starts: list[int] = []
            idx = 0
            while True:
                found = text.find(target, idx)
                if found == -1:
                    break
                starts.append(found)
                idx = found + len(target)
            if not starts:
                return 0
            with self._group_locked(committed):
                # Apply from right to left so earlier offsets remain valid
                for pos in reversed(starts):
                    self.move_cursor(pos)
                    self.delete_right(len(target))
                    if replacement:
                        self.insert_text(replacement)
        for snap, listeners in committed:
            self._notify(snap, listeners)
        return len(starts)

    def undo(self) -> EditorSnapshot:
        with self._lock:
            if self._group_stack:
                raise GroupStateError("cannot undo while an edit group is open")
            if not self._undo_stack:
                raise HistoryEmptyError("nothing to undo")
            cmd = self._undo_stack.pop()
            cmd.revert(self._doc)
            self._cursor = cmd.cursor_before
            self._redo_stack.append(cmd)
            self._version += 1
            snap = self._snapshot_locked()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    def redo(self) -> EditorSnapshot:
        with self._lock:
            if self._group_stack:
                raise GroupStateError("cannot redo while an edit group is open")
            if not self._redo_stack:
                raise HistoryEmptyError("nothing to redo")
            cmd = self._redo_stack.pop()
            cmd.apply(self._doc)
            self._cursor = cmd.cursor_after
            self._undo_stack.append(cmd)
            self._version += 1
            snap = self._snapshot_locked()
            listeners = list(self._listeners)
        self._notify(snap, listeners)
        return snap

    # -- Internal helpers --

    def _record_command_locked(self, cmd: EditCommand) -> None:
        if self._group_stack:
            self._group_stack[-1][1].append(cmd)
            return
        if (
            self._coalesce_window_s > 0
            and isinstance(cmd, InsertCommand)
            and cmd.typed
            and self._undo_stack
            and isinstance(self._undo_stack[-1], InsertCommand)
        ):
            prev = self._undo_stack[-1]
            if (
                prev.pos + len(prev.text) == cmd.pos
                and prev.typed
                and (cmd.timestamp - prev.timestamp) <= self._coalesce_window_s
            ):
                merged = InsertCommand(
                    pos=prev.pos,
                    text=prev.text + cmd.text,
                    cursor_before=prev.cursor_before,
                    cursor_after=cmd.cursor_after,
                    timestamp=cmd.timestamp,
                    typed=True,
                )
                self._undo_stack[-1] = merged
                self._redo_stack.clear()
                self._version += 1
                return
        self._undo_stack.append(cmd)
        self._redo_stack.clear()
        self._version += 1

    def _snapshot_locked(self) -> EditorSnapshot:
        return EditorSnapshot(
            pieces=self._doc.pieces(),
            cursor=self._cursor,
            version=self._version,
            can_undo=bool(self._undo_stack),
            can_redo=bool(self._redo_stack),
            doc=self._doc,
        )

    def _notify(self, snap: EditorSnapshot, listeners: list[ChangeListener]) -> None:
        for listener in listeners:
            try:
                listener(snap)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import random
    from concurrent.futures import ThreadPoolExecutor

    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== 1. Piece table inserts, mid-piece splits, deletes, undo/redo & cursor restore ===")
    now = [0.0]
    listener_errors: list[Exception] = []
    ed = TextEditor(
        "Hello world",
        max_history=5,
        coalesce_window_s=1.0,
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    ed.add_listener(lambda _s: (_ for _ in ()).throw(RuntimeError("ui repaint error")))

    ed.move_cursor(5)
    ed.insert_text(" big")
    assert ed.snapshot().text == "Hello big world" and ed.snapshot().cursor == 9
    assert ed.undo().text == "Hello world" and ed.snapshot().cursor == 5
    assert ed.redo().text == "Hello big world" and ed.snapshot().cursor == 9
    # New edit clears redo stack
    ed.undo()
    ed.insert_text("!")
    assert not ed.snapshot().can_redo
    rejects(HistoryEmptyError, ed.redo)
    assert listener_errors, "broken listener must be isolated"

    print("=== 2. Typing coalescing within window vs across whitespace/time boundary ===")
    ed2 = TextEditor("", coalesce_window_s=0.5, clock=lambda: now[0])
    for ch in "cat":
        now[0] += 0.1
        ed2.insert_text(ch)
    assert ed2.snapshot().text == "cat"
    # Single undo removes the entire coalesced word "cat"
    assert ed2.undo().text == ""
    assert ed2.redo().text == "cat"
    # Time gap > coalesce_window_s starts a new command
    now[0] += 2.0
    ed2.insert_text("s")
    assert ed2.undo().text == "cat"

    print("=== 3. Atomic compound groups, replace_all, and rollback on mid-group error ===")
    ed3 = TextEditor("foo bar foo baz foo")
    assert ed3.replace_all("foo", "qux") == 3
    assert ed3.snapshot().text == "qux bar qux baz qux"
    assert ed3.undo().text == "foo bar foo baz foo"
    assert ed3.redo().text == "qux bar qux baz qux"

    # Exception mid-group reverts partial edits cleanly
    try:
        with ed3.group():
            ed3.move_cursor(0)
            ed3.insert_text("PREFIX ")
            raise ValueError("aborted macro")
    except ValueError:
        pass
    assert ed3.snapshot().text == "qux bar qux baz qux"

    # Ctrl+C inside a group also rolls back, and the editor stays usable
    try:
        with ed3.group():
            ed3.insert_text("half")
            raise KeyboardInterrupt
    except KeyboardInterrupt:
        pass
    assert ed3.snapshot().text == "qux bar qux baz qux"
    assert ed3.undo().text == "foo bar foo baz foo"

    # Listeners run after the lock is released, also for replace_all: another thread can use the editor
    lock_free: list[bool] = []

    def probe(_snap: EditorSnapshot) -> None:
        reader = threading.Thread(target=ed3.snapshot, daemon=True)
        reader.start()
        reader.join(2)
        lock_free.append(not reader.is_alive())

    ed3.add_listener(probe)
    before_replace = ed3.snapshot()
    assert ed3.replace_all("foo", "x") == 3 and lock_free == [True]
    assert before_replace.text == "foo bar foo baz foo", "an old snapshot must not change"

    assert TextEditor("hello").snapshot() != TextEditor("world").snapshot()
    assert len({TextEditor("hello").snapshot(), TextEditor("hello").snapshot()}) == 1

    # A paste is its own undo step, even when typing follows at once
    ed5 = TextEditor("", coalesce_window_s=1.0, clock=lambda: 0.0)
    ed5.insert_text("pasted")
    ed5.insert_text("x")
    assert ed5.undo().text == "pasted"
    ed5.insert_text("k")
    ed5.insert_text("more")
    assert ed5.undo().text == "pastedk"

    # Random edits against a plain string, then undo everything and redo everything
    rng = random.Random(7)
    ed6, plain = TextEditor("start", max_history=1_000), "start"
    for _ in range(400):
        pos = ed6.move_cursor(rng.randint(0, len(plain)))
        if rng.random() < 0.6:
            piece = "".join(rng.choices("abc ", k=rng.randint(1, 4)))
            ed6.insert_text(piece)
            plain = plain[:pos] + piece + plain[pos:]
        else:
            count = rng.randint(1, 5)
            ed6.delete_right(count)
            plain = plain[:pos] + plain[pos + count :]
        assert ed6.snapshot().text == plain
    while ed6.snapshot().can_undo:
        ed6.undo()
    assert ed6.snapshot().text == "start"
    while ed6.snapshot().can_redo:
        ed6.redo()
    assert ed6.snapshot().text == plain

    print("=== 4. Bounded undo history and concurrent edits ===")
    ed4 = TextEditor("", max_history=3)
    for i in range(5):
        ed4.insert_text(str(i))
    assert ed4.snapshot().text == "01234"
    for _ in range(3):
        ed4.undo()
    assert ed4.snapshot().text == "01"
    rejects(HistoryEmptyError, ed4.undo)

    # Concurrent inserts across 10 threads produce deterministic final length without corruption
    conc = TextEditor("")
    barrier = threading.Barrier(10)

    def writer(i: int) -> None:
        barrier.wait(5)
        for _ in range(20):
            conc.insert_text(f"{i}")

    with ThreadPoolExecutor(10) as pool:
        list(pool.map(writer, range(10)))
    assert len(conc.snapshot().text) == 200

    rejects(InvalidInputError, lambda: TextEditor("", max_history=True))  # type: ignore[arg-type]
    rejects(InvalidInputError, lambda: TextEditor("", coalesce_window_s=float("nan")))
    print("All Text Editor & Undo tests passed!")
