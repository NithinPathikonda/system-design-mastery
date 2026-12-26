# Command Pattern (Behavioral)

## 1. In one minute
The Command pattern turns an action—along with all the parameters needed to run (and optionally reverse) it—into a standalone object (`InsertTextCommand`, `DeleteTextCommand`). Once an operation is an object instead of a direct method call, you can queue it, log it for audits, batch multiple commands into an atomic `MacroCommand`, or push it onto an **undo/redo** stack.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Command separates the object that triggers work from the object that performs it:
- **Command `Protocol`**: declares `execute()`, `undo()`, and `description`.
- **Receiver** (`TextDocument`): owns the actual domain state and low-level mutations (`insert`, `delete`) with bounds checking.
- **Concrete Commands** (`InsertTextCommand`, `DeleteTextCommand`, `MacroCommand`): capture everything needed to apply *and* invert the operation (for example, `DeleteTextCommand` saves `_deleted` text during `execute()` so `undo()` can re-insert those exact characters). `MacroCommand` rolls back every completed step in reverse order if a later step fails.
- **Invoker** (`CommandInvoker`): executes commands, maintains a bounded `_undo_stack` (`deque(maxlen=max_history)`), clears `_redo_stack` only after a *successful* new command, and records an immutable audit log.

```mermaid
classDiagram
    class CommandInvoker {
        -Deque _undo_stack
        -List _redo_stack
        +execute(cmd)
        +undo()
        +redo()
    }
    class Command {
        <<Protocol>>
        +description: str
        +execute()
        +undo()
    }
    class InsertTextCommand
    class DeleteTextCommand
    class MacroCommand
    class TextDocument {
        +insert(pos, text)
        +delete(pos, length) str
    }
    CommandInvoker --> Command : invokes & stores
    Command <|.. InsertTextCommand
    Command <|.. DeleteTextCommand
    Command <|.. MacroCommand
    InsertTextCommand --> TextDocument
    DeleteTextCommand --> TextDocument
    MacroCommand o-- Command : composes
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/10_command/pattern.py
```

---

## 3. Use cases
1. **Undo / Redo in editors, spreadsheets, and design tools**: Every user edit is a `Command` object pushed to a bounded history stack; macros group multi-step operations (like "Find & Replace All") into a single undoable transaction.
2. **Async job queues, retries, and scheduled tasks**: Serializing a command payload (`SendEmailCommand(user_id, template, idempotency_key)`) into Redis/SQS/Kafka decouples submission from background execution and enables dead-letter inspection and replay.
3. **LLM agent tool calls and audit logs**: Modeling each tool call (`ToolCall`) as a command object makes it straightforward to validate arguments, request human approval before execution, attach an idempotency key, and record a step-by-step audit trace.
4. **Transactional / Saga workflows**: Each step exposes `execute()` and a compensating `undo()` action so if step 3 fails, steps 2 and 1 compensate in reverse order.

---

## 4. When not to use it
- **Simple direct function calls with no queueing, logging, or undo**: Wrapping `user.rename(new_name)` in a `RenameUserCommand` class when you never undo, queue, or serialize it adds boilerplate for zero benefit.
- **Stateless callbacks in Python**: If you only need "pass an action to run later" without `undo()` or metadata, a plain `Callable` or `functools.partial` is far simpler than a command class hierarchy.
- **Undo that needs full object snapshots instead of inverse deltas**: If an operation is hard to invert cleanly (e.g., applying a lossy image filter or complex layout re-flow), use the **Memento** pattern (storing state snapshots) instead of writing fragile `undo()` math.

---

## 5. Trade-offs

| Dimension | Command Pattern | Direct Method Calls | Memento (State Snapshots) |
| :--- | :--- | :--- | :--- |
| Undo / Redo memory | Compact — stores only the edit delta | Not supported | High — copies full state per step |
| Queuing, logging & macros | First-class — commands are inspectable objects | Requires manual wrappers | Snapshots alone don't describe *why* state changed |
| Code complexity | One class per action type | Minimal | Simple restore, harder for external side effects |
| Handling non-invertible edits | Hard — must store pre-image or compensate | N/A | Easy — restore previous snapshot |

---

## 6. What goes wrong
1. **Failing command corrupts undo/redo stacks**: Pushing `cmd` onto `_undo_stack` or clearing `_redo_stack` *before* `cmd.execute()` succeeds leaves a broken command on the undo stack and destroys the user's redo history when an edit fails validation.
   - *Fix*: Call `command.execute()` first; only mutate `_undo_stack` and clear `_redo_stack` after it succeeds. Do the same for `undo()` and `redo()` (peek before popping).
2. **Half-applied `MacroCommand` on mid-batch failure**: Executing 5 commands in a loop without rollback leaves steps 1–2 permanently applied when step 3 raises `InvalidEditError`.
   - *Fix*: Track `completed` sub-commands and run `done.undo()` in reverse order inside `except Exception:` before re-raising.
3. **Unbounded undo history causing memory leaks**: Long-lived editor sessions or server invokers that append every command to a plain `list` grow without bound.
   - *Fix*: Cap history with `collections.deque(maxlen=max_history)`.
4. **Calling `undo()` on a command that mutates external side effects (emails, bank charges)**: Deleting characters in memory is trivially reversible; sending an email or charging a credit card is not.
   - *Fix*: Distinguish reversible in-memory commands from external commands that require **compensating actions** (e.g., `refund()` rather than true undo) and idempotency keys.

---

## 7. Interview questions

1. **How is the Command pattern different from Strategy when both encapsulate behavior in an object?**
   - *Answer*: **Strategy** encapsulates *how* to perform one interchangeable algorithm (e.g., `SurgePricing` vs. `VIPPricing`) chosen for a single step. **Command** encapsulates *what* request/action to perform—binding the receiver and exact arguments into a first-class record that can be queued, logged, batched into macros, or undone later.
   - *Follow-up*: How do Command and Memento work together? A Command can capture a small Memento (like `DeleteTextCommand._deleted` or a full document snapshot) during `execute()` so `undo()` can restore prior state cleanly.

2. **Why must `CommandInvoker.execute()` clear `_redo_stack` on a new successful command—and why must it *not* clear `_redo_stack` on a failed command?**
   - *Answer*: Once a user undoes back to state B and makes a brand-new edit to state D, the old future timeline C is no longer valid relative to D (applying C's positions to D would corrupt the document), so `_redo_stack` must be cleared. If the new edit *failed* validation and never modified the document, state is still B, so the user's redo stack C is still valid and should remain intact.
   - *Follow-up*: How do tools like Emacs or Git avoid losing undone branches? By storing history as an **undo tree** rather than a linear stack.

3. **In `MacroCommand`, what happens if step 3 fails AND undoing step 1 during rollback *also* raises an exception?**
   - *Answer*: That is a double-fault / inconsistent state. You should log/collect both the original failure and the rollback failure (e.g., Python 3.11+ `ExceptionGroup` or chained error), alert/mark the document or transaction tainted, and never silently ignore the rollback failure.
   - *Follow-up*: How do databases avoid this problem for multi-statement transactions? By writing to an undo/redo Write-Ahead Log (WAL) or using copy-on-write MVCC where aborting simply discards uncommitted versions rather than running fallible inverse user logic.

4. **How would you support undo/redo in a collaborative multi-user editor (like Google Docs)?**
   - *Answer*: Simple index-based `InsertTextCommand(pos=5, text="X")` breaks when User B inserts 3 characters at `pos=0` before User A hits Undo—User A would delete the wrong characters! Collaborative editors replace simple positional commands with **Operational Transformation (OT)** or **CRDTs** (where each character has a stable unique ID, so undo targets only User A's own character IDs).
   - *Follow-up*: What does local undo mean in collaborative editing? Undoing *my* last operation without reverting other users' concurrent edits.

5. **How would you make Commands serializable so a worker process can execute them across a queue?**
   - *Answer*: Separate the **Command payload** (a pure, frozen JSON-serializable dataclass like `DeleteRange(doc_id, pos, length, idempotency_key)`) from the **Command handler** (which receives the live `TextDocument` or repository dependency from the worker process). Never serialize live DB connections or Python closures with `pickle` across queues.
   - *Follow-up*: Why is `pickle` dangerous for queued commands? Unpickling untrusted data executes arbitrary code, and `pickle` payloads break whenever class or module paths are refactored.
