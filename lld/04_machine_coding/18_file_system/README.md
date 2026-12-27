# Machine Coding: In-Memory File System
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: keeping directory trees, byte quotas, and path moves consistent so a folder can never be moved inside itself or exceed the storage limit.
- **Picture it**: nested cardboard moving boxes on a scale. You cannot place a box inside one of its own inner boxes, and the scale tells you at once if adding a heavy book breaks the weight limit.
- **Key idea**: represent files and folders as a *Composite tree* normalized from `/`, check path cycles and the global byte quota under one lock, and run search filters and watchers outside the lock.
- **Why the simple way fails**: moving `/a` into `/a/b` without a prefix check cuts the folder off from `/` in a loop nobody can reach, so if it held 500 KB, that 500 KB of quota is lost forever, and checking quota after writing leaks partial directories.
- **Remember**: "Normalize paths first, check cycles and quotas atomically before mutating the tree, and run search filters and watchers outside the lock."

---

## 1. Functional Requirements (FR)
- Hierarchical tree of directories and files rooted at `/` with POSIX-style path normalization (`.`, `..`, repeated slashes, root clamping).
- Core operations: `mkdir(path, parents=False, exist_ok=False)`, `write_file(path, data, append=False, idempotency_key=None)`, `read_file(path)`, `ls(path)`, `stat(path)`, `delete(path, recursive=False)`, and `move(src, dst)`.
- Composable file search (`search(root_path, filter)`) supporting built-in and custom filters (`ExtensionFilter`, `MinSizeFilter`, `NameGlobFilter`, `AndFilter`, `OrFilter`, `NotFilter`).
- Optional global storage quota (`max_total_bytes`) enforced atomically on every write/append and reclaimed on overwrite or recursive delete.
- Path-prefix event watchers (`CREATED`, `MODIFIED`, `DELETED`, `MOVED`) for indexing, sync, or audit trails.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic path resolution and mutation**: checking parent existence, verifying quota, updating the tree, and adjusting byte counters occur inside one locked critical section (no TOCTOU races).
- **Cycle prevention on `move`**: moving a directory into itself or any of its descendants is detected and rejected atomically without mutating the tree.
- **No user code under lock**: custom `SearchFilter` predicates and event watchers run strictly outside the filesystem lock on immutable `FileStat` snapshots so slow or re-entrant callbacks cannot deadlock.
- **Idempotent appends**: retrying `write_file(..., append=True, idempotency_key=...)` does not double-append bytes.
- **Fault-isolated watchers**: an exception in a watcher never rolls back or fails a committed filesystem operation.

---

## 3. Recommended Design Patterns
- **Composite Pattern**: `Directory` and `File` share a common `FSNode` hierarchy with recursive byte accounting.
- **Specification Pattern**: composable `SearchFilter` objects (`AndFilter`, `OrFilter`, `NotFilter`) evaluated over immutable `FileStat` snapshots.
- **Observer Pattern**: path-prefix watchers notified outside the lock after state commit.

---

## 4. Edge Cases to Cover
- Moving `/a` into `/a/b/c` (cycle) or moving `/` itself raises `InvalidOperationError` and leaves the tree intact.
- `delete` on a non-empty directory without `recursive=True` fails; with `recursive=True`, reclaims exact total bytes of all nested files.
- Quota accounting on overwrite (`delta = new_size - old_size`): shrinking a file frees quota, and a rejected oversized write leaves both the old content and quota counter untouched.
- Retrying `write_file(..., append=True, idempotency_key="k1")` returns the same `FileStat` without appending twice; reusing `"k1"` with different arguments raises `IdempotencyConflictError`.
- Path traversal through a file (e.g. `/file.txt/child`) raises `NotADirectoryError`.
- Custom `SearchFilter` or watcher raising an exception (or timeout) runs outside the lock and leaves the filesystem completely healthy.
- Concurrent writers racing against a tight storage quota never exceed `max_total_bytes`.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_FileNode`, `_DirNode`, `_normalize_path()` | Ask: how should `..` at `/` and relative paths be handled? |
| 10–25 | `mkdir()`, `write_file()`, `read_file()`, `ls()`, `stat()` | Validate quota before creating missing parent directories |
| 25–40 | `delete()` (recursive byte reclaim) and cycle-safe `move()` | Reject `dst.startswith(src + "/")` so a folder cannot move inside itself |
| 40–50 | `SearchFilter` specifications and lock-free `search()` | Snapshot `FileStat` entries under lock, then run filters outside |
| 50–60 | Prefix `watch()`, idempotent `write_file()`, concurrency tests | Test concurrent quota exhaustion and crashing watchers |

| Operation | Cost | Why |
|---|---|---|
| `mkdir()` or `write_file()` | O(depth + bytes + watchers) | Walks path segments, copies content on append, checks global quota in `O(1)`, and scans `_watchers` |
| `read_file()` or `stat()` | O(depth) | Walks path segments under lock; `bytes` is immutable so `read_file()` needs no copy |
| `ls()` | O(depth + c log c) | Sorts the directory's `c` child names |
| `delete()` or `move()` | O(depth + subtree + watchers) | Both call `_subtree_bytes()` on the target subtree for byte accounting or `FSEvent.size` |
| `search()` | O(depth + subtree log subtree) | Snapshots and sorts child names per visited directory under lock, filters outside lock, then sorts matching paths |
| Memory | O(nodes + total_bytes + idempotency_keys) | Tree nodes, file contents, and stored idempotency records |

---

## 6. Follow-Up Interview Questions
1. **Why must `search()` snapshot `FileStat` entries before running user predicates?**
   A user-supplied filter can be slow, raise an exception, or call back into `read_file()` / `stat()` on the same filesystem. Running it outside the lock prevents re-entrant deadlocks and avoids blocking concurrent writers during a large scan.
2. **How do you scale concurrency beyond a single coarse filesystem lock?**
   Use hierarchical reader-writer locking (lock-coupling / hand-over-hand locking) from `/` down to the target parent directory, acquiring shared read locks on ancestors and an exclusive write lock only on the mutated directory (and both source/destination parents in canonical path order for `move()` to prevent deadlocks).
3. **Why does POSIX separate inodes from directory entries?**
   Separating metadata/data blocks (inode) from filenames (dentry) makes hard links possible, lets open file descriptors continue reading a deleted file until the last handle closes, and makes `rename()` within the same filesystem an `O(1)` directory-pointer swap.
4. **How would you support symbolic links without infinite loops during `search()` or path resolution?**
   Track symlink dereference count per resolution (Linux fails with `ELOOP` after 40) and track visited inode IDs during recursive traversal.

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/18_file_system/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class InMemoryFileSystem {
        +mkdir(path, parents, exist_ok) FileStat
        +write_file(path, data, append) FileStat
        +read_file(path) bytes
        +ls(path) list
        +move(src, dst) FileStat
        +delete(path, recursive)
        +search(root_path, criteria) list
        +watch(prefix, watcher)
    }
    class _FSNode {
        +str name
        +int version
    }
    class _FileNode {
        +bytes content
    }
    class _DirNode {
        +dict children
    }
    class SearchFilter {
        <<interface>>
        +matches(stat) bool
    }
    class ExtensionFilter {
        +matches(stat) bool
    }
    class MinSizeFilter {
        +matches(stat) bool
    }
    class NameGlobFilter {
        +matches(stat) bool
    }
    class AndFilter {
        +matches(stat) bool
    }
    class OrFilter {
        +matches(stat) bool
    }
    class NotFilter {
        +matches(stat) bool
    }
    class FSEvent {
        +EventType event_type
        +str path
    }
    InMemoryFileSystem *-- _DirNode : root
    _FSNode <|-- _FileNode
    _FSNode <|-- _DirNode
    _DirNode "1" *-- "many" _FSNode : children
    SearchFilter <|.. ExtensionFilter
    SearchFilter <|.. MinSizeFilter
    SearchFilter <|.. NameGlobFilter
    SearchFilter <|.. AndFilter
    SearchFilter <|.. OrFilter
    SearchFilter <|.. NotFilter
    AndFilter o-- SearchFilter
    OrFilter o-- SearchFilter
    NotFilter o-- SearchFilter
    InMemoryFileSystem ..> FSEvent : sends to watchers
```

### Writing a file
```mermaid
flowchart TD
    A["write_file(path, data), under the lock"] --> B{"key seen before?"}
    B -->|same write| R["return the saved result"]
    B -->|different write| X["IdempotencyConflictError"]
    B -->|no| C["walk the path without changing anything"]
    C --> D{"path valid?"}
    D -->|no| Y["error"]
    D -->|yes| E{"fits in the quota?"}
    E -->|no| Z["QuotaExceededError, no folders left behind"]
    E -->|yes| F["create missing folders if allowed, write the file"]
    F --> G["unlock, then tell the watchers"]
```

**Say while drawing:** Folders contain nodes and folders are nodes: that is Composite. The filters use the same idea.
