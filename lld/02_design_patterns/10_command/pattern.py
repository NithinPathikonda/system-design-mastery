"""
Command Pattern (Behavioral) - SDE-III Implementation
Scenario: Text Editor Command Invoker with Undo/Redo, Bounded History & Atomic Macros.

Encapsulates every mutation as a Command object supporting execute() and undo().
Failed commands never pollute the undo stack or clear redo; failed MacroCommands
automatically roll back all previously applied sub-commands in reverse order.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator
from collections import deque
import threading
from typing import Deque, List, Optional, Protocol, Sequence


class CommandError(Exception):
    """Base error for command execution and history."""


class InvalidEditError(CommandError):
    """Raised when an edit position or length is out of bounds."""


class EmptyHistoryError(CommandError):
    """Raised when undo() or redo() is called on an empty stack."""


class CommandExecutionError(CommandError):
    """Raised when undo/execute is invoked out of order."""


# --- Receiver -----------------------------------------------------------------

class TextDocument:
    """Receiver holding mutable document state with strict bounds checks."""

    def __init__(self, initial: str = "") -> None:
        self._content = initial

    @property
    def content(self) -> str:
        return self._content

    def insert(self, pos: int, text: str) -> None:
        if isinstance(pos, bool) or not (0 <= pos <= len(self._content)):
            raise InvalidEditError(f"insert position {pos} out of range [0, {len(self._content)}]")
        self._content = self._content[:pos] + text + self._content[pos:]

    def delete(self, pos: int, length: int) -> str:
        if isinstance(pos, bool) or isinstance(length, bool) or length < 0:
            raise InvalidEditError(f"invalid delete args: pos={pos!r}, length={length!r}")
        if pos < 0 or pos + length > len(self._content):
            raise InvalidEditError(
                f"delete range [{pos}, {pos + length}) out of bounds for len={len(self._content)}"
            )
        removed = self._content[pos : pos + length]
        self._content = self._content[:pos] + self._content[pos + length :]
        return removed


# --- Command Protocol & Concrete Commands -------------------------------------

class Command(Protocol):
    @property
    def description(self) -> str: ...
    def execute(self) -> None: ...
    def undo(self) -> None: ...


class InsertTextCommand:
    def __init__(self, doc: TextDocument, pos: int, text: str) -> None:
        self._doc = doc
        self._pos = pos
        self._text = text
        self._applied = False

    @property
    def description(self) -> str:
        return f"insert({self._pos}, {self._text!r})"

    def execute(self) -> None:
        self._doc.insert(self._pos, self._text)
        self._applied = True

    def undo(self) -> None:
        if not self._applied:
            raise CommandExecutionError("cannot undo InsertTextCommand before execute()")
        self._doc.delete(self._pos, len(self._text))
        self._applied = False


class DeleteTextCommand:
    def __init__(self, doc: TextDocument, pos: int, length: int) -> None:
        self._doc = doc
        self._pos = pos
        self._length = length
        self._deleted: Optional[str] = None

    @property
    def description(self) -> str:
        return f"delete({self._pos}, {self._length})"

    def execute(self) -> None:
        self._deleted = self._doc.delete(self._pos, self._length)

    def undo(self) -> None:
        if self._deleted is None:
            raise CommandExecutionError("cannot undo DeleteTextCommand before execute()")
        self._doc.insert(self._pos, self._deleted)
        self._deleted = None


class MacroCommand:
    """
    Composite Command that executes a sequence of commands atomically.
    If step K raises, steps K-1..0 are undone in reverse order before re-raising.
    """

    def __init__(self, commands: Sequence[Command], name: str = "macro") -> None:
        if not commands:
            raise InvalidEditError("MacroCommand requires at least one command")
        self._commands = tuple(commands)
        self._name = name
        self._applied = False

    @property
    def description(self) -> str:
        return f"macro:{self._name}({len(self._commands)} steps)"

    def execute(self) -> None:
        completed: List[Command] = []
        try:
            for cmd in self._commands:
                cmd.execute()
                completed.append(cmd)
        except Exception:
            for done in reversed(completed):
                done.undo()
            raise
        self._applied = True

    def undo(self) -> None:
        if not self._applied:
            raise CommandExecutionError("cannot undo MacroCommand before execute()")
        for cmd in reversed(self._commands):
            cmd.undo()
        self._applied = False


# --- Invoker with Bounded Undo/Redo History -----------------------------------

class CommandInvoker:
    """Thread-safe Invoker managing execution, bounded undo/redo stacks, and audit log."""

    def __init__(self, max_history: int = 100) -> None:
        if isinstance(max_history, bool) or max_history < 1:
            raise ValueError(f"max_history must be >= 1, got {max_history!r}")
        self._undo_stack: Deque[Command] = deque(maxlen=max_history)
        self._redo_stack: List[Command] = []
        self._audit_log: List[str] = []
        self._lock = threading.Lock()
        self._owner: Optional[int] = None

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        # A command that calls back into the invoker would otherwise hang forever.
        if self._owner == threading.get_ident():
            raise CommandExecutionError("a command must not call its own invoker")
        with self._lock:
            self._owner = threading.get_ident()
            try:
                yield
            finally:
                self._owner = None

    @property
    def audit_log(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._audit_log)

    def execute(self, command: Command) -> None:
        with self._exclusive():
            # If execute() raises, neither undo_stack nor redo_stack is modified.
            command.execute()
            self._undo_stack.append(command)
            self._redo_stack.clear()
            self._audit_log.append(f"EXEC {command.description}")

    def undo(self) -> None:
        with self._exclusive():
            if not self._undo_stack:
                raise EmptyHistoryError("nothing to undo")
            cmd = self._undo_stack[-1]
            cmd.undo()  # Only pop & push to redo if undo() succeeds.
            self._undo_stack.pop()
            self._redo_stack.append(cmd)
            self._audit_log.append(f"UNDO {cmd.description}")

    def redo(self) -> None:
        with self._exclusive():
            if not self._redo_stack:
                raise EmptyHistoryError("nothing to redo")
            cmd = self._redo_stack[-1]
            cmd.execute()  # Only move back to undo_stack if redo succeeds.
            self._redo_stack.pop()
            self._undo_stack.append(cmd)
            self._audit_log.append(f"REDO {cmd.description}")


if __name__ == "__main__":
    doc = TextDocument()
    invoker = CommandInvoker(max_history=3)

    # 1. Execute, undo, and redo sequence
    invoker.execute(InsertTextCommand(doc, 0, "Hello"))
    invoker.execute(InsertTextCommand(doc, 5, " World"))
    invoker.execute(DeleteTextCommand(doc, 5, 6))
    assert doc.content == "Hello"

    invoker.undo()
    assert doc.content == "Hello World"
    invoker.redo()
    assert doc.content == "Hello"

    # 2. Edge case: executing a new command clears redo stack; failing command does NOT
    invoker.undo()
    assert doc.content == "Hello World"
    try:
        invoker.execute(DeleteTextCommand(doc, 99, 1))
        raise AssertionError("out-of-bounds delete must fail")
    except InvalidEditError:
        pass
    # Redo must STILL be intact after the failed command!
    invoker.redo()
    assert doc.content == "Hello"

    # New successful edit clears redo stack
    invoker.undo()
    invoker.execute(InsertTextCommand(doc, 11, "!"))
    assert doc.content == "Hello World!"
    try:
        invoker.redo()
        raise AssertionError("redo stack must be empty after a new successful edit")
    except EmptyHistoryError:
        pass

    # 3. Edge case: MacroCommand rolls back completely if a later sub-command fails
    doc2 = TextDocument("abc")
    inv2 = CommandInvoker()
    failing_macro = MacroCommand(
        [
            InsertTextCommand(doc2, 3, "def"),
            DeleteTextCommand(doc2, 100, 2),  # out of bounds -> fails!
        ],
        name="broken_batch",
    )
    try:
        inv2.execute(failing_macro)
        raise AssertionError("failing macro must raise InvalidEditError")
    except InvalidEditError:
        pass
    assert doc2.content == "abc"  # step 1 was rolled back cleanly!
    try:
        inv2.undo()
        raise AssertionError("failed macro must not enter undo history")
    except EmptyHistoryError:
        pass

    # Valid macro executes and undoes all steps atomically
    good_macro = MacroCommand(
        [
            InsertTextCommand(doc2, 3, "def"),
            DeleteTextCommand(doc2, 0, 2),
        ],
        name="replace_prefix",
    )
    inv2.execute(good_macro)
    assert doc2.content == "cdef"
    inv2.undo()
    assert doc2.content == "abc"

    # 4. Edge case: bounded history (max_history=3) evicts oldest command cleanly
    doc3 = TextDocument()
    inv3 = CommandInvoker(max_history=2)
    inv3.execute(InsertTextCommand(doc3, 0, "A"))
    inv3.execute(InsertTextCommand(doc3, 1, "B"))
    inv3.execute(InsertTextCommand(doc3, 2, "C"))
    assert doc3.content == "ABC"
    inv3.undo()
    inv3.undo()
    assert doc3.content == "A"
    try:
        inv3.undo()
        raise AssertionError("oldest command beyond max_history=2 must be evicted")
    except EmptyHistoryError:
        pass

    # 5. Edge case: failing undo does not corrupt undo/redo stacks
    class FailingUndoCommand:
        description = "bad_undo"

        def execute(self) -> None:
            pass

        def undo(self) -> None:
            raise RuntimeError("disk undo failed")

    inv4 = CommandInvoker()
    inv4.execute(FailingUndoCommand())
    try:
        inv4.undo()
        raise AssertionError("undo failure must propagate")
    except RuntimeError:
        pass
    # Redo must still be empty since undo did not succeed
    try:
        inv4.redo()
        raise AssertionError("failed undo must not push onto redo stack")
    except EmptyHistoryError:
        pass

    # Regression: a command that re-enters the invoker fails fast instead of hanging
    reentrant_invoker = CommandInvoker()

    class Reentrant:
        description = "reentrant"

        def execute(self) -> None:
            reentrant_invoker.execute(InsertTextCommand(TextDocument(), 0, "a"))

        def undo(self) -> None:
            pass

    try:
        reentrant_invoker.execute(Reentrant())
        raise AssertionError("re-entrant execute must be refused")
    except CommandExecutionError:
        pass

    print("Command pattern verified!")
