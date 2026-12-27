# Machine Coding: Text Editor with Undo / Redo
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: supporting fast edits, unlimited-style undo/redo, grouped `replace_all()`, and immutable snapshots without copying the whole document string on every keystroke.
- **Picture it**: two stacks of index cards on a desk ("done" and "undone") pointing into one sealed original page plus a fresh notepad of typed additions. Undo flips the top card across and reverses it; any new edit clears the undone stack.
- **Key idea**: store text in a *Piece Table* (immutable original + append-only add buffer + piece list), wrap edits in *Command* objects with keystroke coalescing and `CompositeCommand` groups, and notify listeners only after releasing the outermost `RLock`.
- **Why the simple way fails**: slicing a plain 10 MB string on every keystroke copies 10,000,000 bytes per character, and storing 50 full-text snapshots for undo burns 500 MB of memory.
- **Remember**: "Use a Piece Table plus Command undo/redo stacks with coalescing, apply `replace_all()` right-to-left inside one group, and notify outside `RLock`."

---

## 1. Functional Requirements (FR)
- Store and edit document text using a `PieceTable` (immutable `original` buffer + append-only `add` buffer + `Piece` descriptors) supporting insert, backspace (`delete_left`), forward delete (`delete_right`), cursor movement, and `substring()`.
- Support multi-step `undo()` and `redo()` that restore both document content and cursor position, clearing the redo stack on any new edit.
- Coalesce consecutive single-character typing within a configurable `coalesce_window_s` into one undoable word step (breaking on whitespace or time gaps).
- Group multiple edits atomically via `with editor.group():` and `replace_all()`, rolling back partial edits automatically if an exception occurs inside a group.
- Enforce a bounded `max_history` undo stack and expose immutable `EditorSnapshot` views plus fault-isolated change listeners.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **No full-document copy on edit**: `PieceTable` appends inserted text to an add buffer and splices lightweight `Piece` descriptors instead of reallocating the entire string. `EditorSnapshot` keeps only the piece list and builds the full text when `text` is read.
- **Atomic grouped rollback**: an exception raised halfway through `with editor.group():` reverts every already-applied sub-command in reverse order and restores `cursor_before`, leaving undo/redo stacks untouched.
- **Lock discipline**: `TextEditor` uses `threading.RLock` for re-entrant grouped edits and notifies `ChangeListener`s strictly outside the lock with full error isolation.
- **Strict validation**: rejects out-of-bounds cursor moves, `bool` integers, negative counts, and `NaN` coalescing windows.

---

## 3. Recommended Design Patterns
- **Piece Table**: splits storage into an immutable original buffer and append-only add buffer indexed by `Piece(source, start, length)`.
- **Command Pattern**: `EditCommand` (`InsertCommand`, `DeleteCommand`, `CompositeCommand`) encapsulates `apply()` and exact `revert()` plus `cursor_before`/`cursor_after`.
- **Composite**: `CompositeCommand` treats a multi-edit transaction (`replace_all`, macros) identically to a single edit on the undo/redo stacks.
- **Observer**: fault-isolated `ChangeListener`s notified outside locks after every committed change.

---

## 4. Edge Cases to Cover
1. Mid-piece inserts split one `Piece` into three (`left`, `new`, `right`); deletes spanning multiple pieces trim boundaries cleanly.
2. Any new edit after `undo()` clears the redo stack so branching futures cannot corrupt offsets.
3. Typing `"cat"` within `coalesce_window_s` undoes as one command; a pause longer than `coalesce_window_s` or whitespace starts a new command. A paste never merges with typing.
4. Raising an exception (even Ctrl+C) inside `with editor.group():` reverts every sub-edit already made inside that group and restores the prior cursor.
5. Exceeding `max_history` drops the oldest undo command via `deque(maxlen=max_history)`.
6. Calling `undo()` or `redo()` inside an open group raises `GroupStateError`; calling them on empty history raises `HistoryEmptyError`.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Piece`, `BufferKind`, `PieceTable` (`insert`, `delete`, `substring`, `text`) | Ask: how large can documents get, and should adjacent keystrokes coalesce into one undo? |
| 10–25 | `InsertCommand`, `DeleteCommand`, `CompositeCommand`, bounded `_undo_stack` + `_redo_stack` | Any new edit clears `_redo_stack`; undo/redo restore cursor too |
| 25–40 | `TextEditor` with `RLock`, `EditorSnapshot` (lazy `.text`), and keystroke coalescing | Snapshots copy `tuple(pieces)` instead of the full text string |
| 40–50 | `group()` context manager (revert on exception) and right-to-left `replace_all()` | Notify listeners only after the outermost `RLock` releases |
| 50–60 | Fault-isolated listeners, concurrency tests, and rollback tests | Verify failed groups revert every sub-edit and restore cursor position |

| Operation | Cost | Why |
|---|---|---|
| `move_cursor()` | O(1) | Bounds check and cursor update under `RLock` |
| `snapshot()` | O(P) | Copies `P` piece descriptors into a tuple without materializing text (`snap.text` is `O(P log A_chunks + A_spanned + N)`) |
| `insert_text()` | O(P + len(word) + listeners) | `PieceTable.insert()` is `O(1)` at end or `O(P)` mid-doc; snapshot copies `P` pieces, coalescing concatenates the active word, then notifies listeners |
| `delete_left()`, `delete_right()`, `undo()`, `redo()` | O(P + K_pieces log A_chunks + k + listeners) | Reads `k` deleted characters across `K_pieces` chunks via `bisect_right`, rebuilds the `P`-piece list; `CompositeCommand` scales with its `G` sub-commands |
| `replace_all()` | O(P log A_chunks + N + G × (P + G + len(old) + len(new)) + listeners) | Materializes `N` chars to locate `G` matches, then runs `G` right-to-left delete+insert pairs inside one group |
| Memory | O(N_0 + A_chars + A_chunks + P + H_chars) | Undo/redo stacks cap at `max_history` commands; append-only `_add_parts` grows with edits so old snapshots stay valid |

---

## 6. Follow-Up Interview Questions
1. **Why use a Piece Table instead of a plain string or a Gap Buffer?**
   A plain string copies O(N) bytes on every edit. A Gap Buffer gives O(1) edits near one cursor but degrades to O(N) when jumping across a large file or supporting multiple cursors. A Piece Table never mutates the original file buffer (great for loading huge files read-only via `mmap`), keeps undo metadata tiny (pointing into the append-only add buffer), and extends naturally to balanced-tree piece tables (like VS Code's Red-Black Piece Tree) for O(log P) indexing across millions of lines.
2. **Why does `replace_all()` apply matches from right to left inside a `group()`?**
   Deleting and inserting at higher character offsets first leaves every lower match offset completely unchanged, avoiding manual offset-shift arithmetic while recording clean `DeleteCommand` + `InsertCommand` entries that `CompositeCommand.revert()` plays back in reverse order.
3. **How do you make undo/redo work in a multi-user collaborative editor (Google Docs)?**
   A single shared undo stack breaks because User A hitting Ctrl+Z would undo User B's typing. Collaborative editors keep a **per-user local undo stack** and transform each popped inverse operation through all concurrent remote operations (via OT or CRDT tombstones/unique character IDs) so User A undoes only their own change at its shifted position.
4. **Why does `TextEditor` use `RLock` instead of a plain `Lock`?**
   `replace_all()` acquires `self._lock`, opens a group, and calls `move_cursor()`, `delete_right()`, and `insert_text()`, which all acquire `self._lock` as well. `RLock` allows the same thread to compose atomic higher-level operations safely while blocking other threads until the entire group finishes. **One trap**: leaving an inner `with self._lock:` does not free an `RLock` that an outer call still holds. So `replace_all()` collects the event and notifies listeners only after its own lock block ends.

---

## 7. Practise, Then Compare
Try implementing the editor yourself first, then compare with [solution.py](./solution.py).

```bash
python3 lld/04_machine_coding/30_text_editor_undo/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class TextEditor {
        +move_cursor(pos) int
        +insert_text(text) EditorSnapshot
        +delete_left(count) EditorSnapshot
        +delete_right(count) EditorSnapshot
        +group() Iterator
        +replace_all(target, replacement) int
        +undo() EditorSnapshot
        +redo() EditorSnapshot
        +snapshot() EditorSnapshot
    }
    class PieceTable {
        +length() int
        +text() str
        +substring(start, end) str
        +insert(pos, text)
        +delete(pos, count) str
        +pieces() tuple
        +text_of(pieces) str
    }
    class Piece {
        +BufferKind source
        +int start
        +int length
    }
    class EditCommand {
        <<interface>>
        +int cursor_before
        +int cursor_after
        +apply(doc)
        +revert(doc)
    }
    class InsertCommand {
        +int pos
        +str text
        +apply(doc)
        +revert(doc)
    }
    class DeleteCommand {
        +int pos
        +str deleted_text
        +apply(doc)
        +revert(doc)
    }
    class CompositeCommand {
        +tuple commands
        +apply(doc)
        +revert(doc)
    }
    class EditorSnapshot {
        +tuple pieces
        +str text
        +int cursor
        +int version
        +bool can_undo
        +bool can_redo
    }
    TextEditor *-- PieceTable
    PieceTable "1" *-- "many" Piece
    TextEditor "1" o-- "many" EditCommand : undo and redo stacks
    EditCommand <|.. InsertCommand
    EditCommand <|.. DeleteCommand
    EditCommand <|.. CompositeCommand
    CompositeCommand o-- EditCommand
    TextEditor ..> EditorSnapshot : returns
```

### Grouped edit and rollback flow
```mermaid
flowchart TD
    A["with editor.group(): acquire RLock, push group frame"] --> B["Run insert_text() / delete_left() / delete_right()"]
    B --> C{"Exception raised inside group?"}
    C -->|yes| D["Pop frame, revert() sub-commands in reverse order, restore cursor_before, re-raise"]
    C -->|no| E["Wrap sub-commands in CompositeCommand"]
    E --> F["Push onto undo stack, clear redo stack, bump version"]
    F --> G["Release RLock, notify listeners outside lock"]
```

**Say while drawing:** `PieceTable` avoids copying the full document on every edit, while `CompositeCommand` lets `group()` and `replace_all()` execute and revert multiple edits as one atomic step on the bounded undo/redo stacks.
