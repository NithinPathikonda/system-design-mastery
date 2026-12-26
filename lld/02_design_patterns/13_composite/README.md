# Composite Pattern (Structural)

## 1. In one minute
The Composite pattern organizes objects into a **tree structure** so callers can treat a single **leaf** (`FileNode`) and a whole **branch/subtree** (`DirectoryNode`) through the exact same interface (`FileSystemNode`). Calling `node.size_bytes()` or `node.find(predicate)` works identically whether `node` is one file, an empty directory, or a deeply nested folder tree—eliminating `if isinstance(node, Directory): ...` branching in client code.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Composite has three roles:
- **Component interface** (`FileSystemNode` `Protocol`): declares operations shared by leaves and composites (`name`, `size_bytes()`, `find(predicate)`).
- **Leaf** (`FileNode`, frozen dataclass): stores a file's byte size and has no children.
- **Composite** (`DirectoryNode`): holds child `FileSystemNode`s, validates names, rejects duplicate sibling names (`DuplicateEntryError`), rejects self- and ancestor-cycles (`CycleDetectedError`), and implements `size_bytes()` and `find()` iteratively so deep trees (>1,000 levels) never hit Python's default recursion limit.

```mermaid
classDiagram
    class FileSystemNode {
        <<Protocol>>
        +name: str
        +size_bytes() int
        +find(predicate) Tuple~FileSystemNode~
    }
    class FileNode {
        -_name: str
        -_size: int
        +size_bytes() int
        +find(predicate)
    }
    class DirectoryNode {
        -_children: Dict~str, FileSystemNode~
        +add(node)
        +remove(name)
        +size_bytes() int
        +find(predicate)
    }
    FileSystemNode <|.. FileNode
    FileSystemNode <|.. DirectoryNode
    DirectoryNode o-- FileSystemNode : contains 0..*
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/13_composite/pattern.py
```

---

## 3. Use cases
1. **File systems and UI component trees**: Folders containing files and subfolders (`du`, `find`), or DOM/widget trees (`Panel` containing `Button`, `Text`, and nested `Panel`s) rendering and computing layout uniformly.
2. **Composable query / rule / filter expressions**: Boolean filter ASTs (`And(Equals("status", "PAID"), Or(GreaterThan("amount", 100), In("tier", ["VIP"])))`) where every node implements `evaluate(record) -> bool`.
3. **Weighted ML evaluation scorers & macro commands**: `WeightedScorer` combining leaf scorers (`ExactMatchScorer`, `LLMJudgeScorer`) behind one `Scorer` interface, or `MacroCommand` composing leaf `Command` objects behind one `execute()/undo()` interface.
4. **Organization charts & billing rollups**: Summing headcount or cloud cost across `Team` (leaf) and `Department` (composite) nodes.

---

## 4. When not to use it
- **Flat or non-hierarchical data**: If objects do not form a part-whole tree (e.g., a flat list of users or an arbitrary graph with cycles), forcing Composite adds pointless wrapper classes.
- **Leaf and Composite have almost no shared operations**: GoF distinguishes **safety** (only `DirectoryNode` has `add()`/`remove()`, as in `pattern.py`) vs. **transparency** (putting `add()`/`remove()` on the base interface, forcing `FileNode.add()` to raise `NotImplementedError`—violating LSP!). If callers constantly have to distinguish leaves from composites anyway, Composite loses its main advantage.
- **Graphs with shared nodes (DAGs / symlinks) where double-counting breaks aggregation**: In a DAG where file `X` has two parent hard-links, a naive `size_bytes()` sum counts `X` twice! You must track visited node IDs (`inode` set) rather than assuming a strict tree.

---

## 5. Trade-offs

| Dimension | Safe Composite (`add()` on `DirectoryNode` only) | Transparent Composite (`add()` on `FileSystemNode`) | Non-Composite (separate `File` & `Folder` APIs) |
| :--- | :--- | :--- | :--- |
| LSP compliance | Strict — `FileNode` has no throwing `add()` stub | Violates LSP (`FileNode.add()` must raise) | Clean, no shared tree API |
| Client code simplicity for traversal/aggregation | High — uniform `size_bytes()` / `find()` | High | Repetitive `isinstance` checks at every caller |
| Enforcing tree constraints (e.g., no cycles) | Checked in `DirectoryNode.add()` | Checked in `add()` | Checked in `Directory` |
| Deep tree stack safety | Must use iterative traversal in Python | Must use iterative traversal | Same |

---

## 6. What goes wrong
1. **Cycles in the tree (`src.add(root)`)**: Without ancestor cycle detection in `add()`, any traversal (`size_bytes()`, `find()`) loops forever or crashes with `RecursionError`.
   - *Fix*: Check `node is self` and walk `node`'s subtree iteratively before adding to guarantee `self` is not reachable from `node`.
2. **Hitting Python's recursion limit on deep trees**: CPython's default recursion limit is 1,000 frames (`sys.getrecursionlimit()`). A recursive `sum(c.size_bytes() for c in self._children)` crashes with `RecursionError` on a 1,500-level directory or AST!
   - *Fix*: Implement `size_bytes()`, `find()`, and cycle checks with an explicit `list` stack (iterative DFS).
3. **Exposing the internal mutable `_children` dict/list**: Returning `self._children` directly lets callers bypass `add()`'s cycle and duplicate-name checks (`dir.children["bad"] = dir`)!
   - *Fix*: Expose `children` as an immutable `tuple` snapshot copied under `_lock`.
4. **Silent double-counting on shared/aliased nodes (symlinks or DAGs)**: If the same `FileNode` or `DirectoryNode` is added under two parents, naive traversal counts its bytes twice.
   - *Fix*: Either enforce single-parent ownership (reject re-parenting without `remove()` first) or deduplicate by unique node/inode ID during aggregation.

---

## 7. Interview questions

1. **GoF describes two designs for Composite: "Transparency" (`add`/`remove` on the base interface) vs. "Safety" (`add`/`remove` only on `DirectoryNode`). Which should you pick?**
   - *Answer*: Prefer **Safety** (used in `pattern.py`). Putting `add()` and `remove()` on `FileSystemNode` forces `FileNode` to implement them by raising `NotImplementedError`, violating the **Liskov Substitution Principle**. Only callers building/mutating the tree need `DirectoryNode`; all read/query callers use the uniform `FileSystemNode` `Protocol`.
   - *Follow-up*: What if a caller wants to clone or serialize the tree? Use a **Visitor** or a `to_dict()` method on `FileSystemNode` so serialization remains polymorphic without needing `add()` on leaves.

2. **Why did `DirectoryNode.size_bytes()` use an explicit stack instead of recursion?**
   - *Answer*: Python has no tail-call optimization and enforces a default recursion limit of 1,000 stack frames (`sys.getrecursionlimit()`). Real ASTs, deeply nested JSON/filter trees, or adversarial user-created folders can easily exceed depth 1,000 and crash a recursive implementation with `RecursionError`. Iterative DFS with an explicit Python `list` stack handles arbitrary depth cleanly.
   - *Follow-up*: How did `find()` preserve pre-order left-to-right visitation order using a LIFO stack? By pushing `reversed(cur.children)` onto the stack so the first child is popped first.

3. **What happens if `DirectoryNode` is concurrently mutated while another thread runs `root.size_bytes()`?**
   - *Answer*: Taking a `tuple` snapshot of each directory's children under its per-directory `_lock` prevents `RuntimeError: dictionary changed size during iteration`, but does **not** give a globally atomic snapshot across the entire tree (a file moved from `dir_a` to `dir_b` mid-walk could be counted 0 or 2 times). If you need point-in-time atomic tree snapshots, either use a tree-level read-write lock or persistent/immutable tree nodes (copy-on-write on mutation).
   - *Follow-up*: How do real filesystems (like ZFS/Btrfs) or Git represent immutable trees cheaply? Structural sharing (Merkle trees): modifying one leaf only creates new parent directory nodes along the path to the root (`O(depth)`), leaving unchanged subtrees shared immutably.

4. **How would you optimize `root.size_bytes()` if reads happen 10,000 times/sec and writes happen once/sec?**
   - *Answer*: Cache `_cached_size` on each `DirectoryNode` and invalidate (or incrementally propagate `delta_bytes`) up parent pointers on `add()`/`remove()`, making `size_bytes()` O(1) instead of O(N) nodes—trading write complexity and parent-pointer synchronization for fast reads.
   - *Follow-up*: What lock ordering rule do you need if two threads mutate different subdirectories and propagate size deltas up to `root`? Always acquire locks in strict bottom-up or top-down tree order (or hold a single tree lock for metadata updates) so concurrent updates never deadlock.

5. **How does Composite differ from Decorator when both wrap objects implementing the same interface?**
   - *Answer*: **Decorator** wraps **one** child (`1-to-1` linear chain) to add extra behavior around each call (`Metrics(Cache(DB))`). **Composite** holds **0..N** children (`1-to-many` tree) to aggregate or dispatch operations across a part-whole hierarchy.
   - *Follow-up*: Can you combine them? Yes—for example, wrapping a `DirectoryNode` with a `CachingSizeDecorator` or `ProtectedFileSystemProxy` that enforces folder-level ACLs!
