# Iterator Pattern (Behavioral)

## 1. In one minute
The Iterator pattern lets callers walk through elements of a collection or data stream **one item at a time** without knowing how the underlying data is stored (in-memory tree, disk file, or paginated remote API). In Python, the pattern is built directly into the language via the **Iterator Protocol** (`__iter__` and `__next__`) and **generators** (`yield`), enabling lazy O(1)-memory streaming across arbitrarily large datasets.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994) and formalized in Python's official data model (`collections.abc.Iterable` and `collections.abc.Iterator`):
- **Iterable** (`PaginatedStream`): implements `__iter__()` and returns a **brand-new** `Iterator` every time, so two `for` loops (or two concurrent threads) over the same `PaginatedStream` keep completely independent cursor state.
- **Iterator** (`CursorIterator`): implements `__iter__()` (returning `self`) and `__next__()` (returning the next item or raising `StopIteration`—and per Python's Iterator Protocol, once it raises `StopIteration`, every subsequent `__next__()` must keep raising `StopIteration`).
- **Fail-fast collection iterator** (`VersionedCollection`): captures `_version` when iteration starts and checks it under `_lock` on each step, raising `ConcurrentModificationError` if the collection is modified mid-traversal.

```mermaid
flowchart LR
    Loop["for item in stream"] -->|"iter(stream)"| It["CursorIterator (fresh per loop)"]
    It -->|buffered items left| Next[Return next item]
    It -->|buffer empty & cursor != None| Fetch["fetcher(cursor) -> Page(items, next_cursor)"]
    Fetch -->|cursor seen before| Cyc[PaginationCycleError]
    Fetch -->|empty page + next_cursor| Fetch
    Fetch -->|no more items| Stop[StopIteration]
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/14_iterator/pattern.py
```

---

## 3. Use cases
1. **Lazy cursor pagination over remote REST/gRPC APIs and database cursors**: Streaming 10 million S3 objects, Stripe transactions, or SQL query rows page by page with `itertools.islice(stream, 50)` so callers pull only the pages they actually need and never load 10M rows into RAM.
2. **Large file, log, and ML dataset streaming**: Iterating over multi-gigabyte JSONL/CSV/Parquet shards with O(1) memory overhead via generator pipelines (`parse -> filter -> batch`).
3. **Custom tree/graph traversals**: Offering independent `PreOrderIterator`, `BreadthFirstIterator`, or `FileFilterIterator` views over a `Composite` tree without exposing the tree's internal storage arrays or dicts.

---

## 4. When not to use it
- **Random access (`items[i]`) or repeated multi-pass indexing is required**: An iterator is forward-only and single-pass; if callers need binary search, slicing from the end (`items[-1]`), or `len(items)`, return a `Sequence` (`tuple`/`list`) when data fits in memory.
- **Writing a verbose class when a Python generator function works**: If you do not need custom methods like `peek()`, `close()`, or inspectable cursor state, a 6-line generator function (`def iter_pages(...): ... yield item`) implements `__iter__`, `__next__`, and `StopIteration` automatically.

---

## 5. Trade-offs

| Dimension | Lazy Iterator / Generator | Materialized `list` / `tuple` | Snapshot Iterator (copy-on-iter) |
| :--- | :--- | :--- | :--- |
| Memory usage | O(page_size) — streams gigabytes cleanly | O(N) — loads entire dataset into RAM | O(N) per active iterator |
| Time to first element | Immediate (1 page) | Waits until all N items are fetched | Waits for copy |
| Re-iterability | Only if wrapped in an `Iterable` (`PaginatedStream`); a bare generator exhausts after 1 pass | Unlimited passes + indexing + `len()` | Independent per snapshot |
| Behavior on concurrent mutation | Must choose fail-fast (`ConcurrentModificationError`) or snapshot | Immune once copied | Immune to mutations after snapshot |

---

## 6. What goes wrong
1. **Confusing an `Iterator` with a re-iterable `Iterable`**: Making `PaginatedStream` store `self._cursor` directly on itself means a second `for x in stream:` silently yields **zero items**, and two threads iterating it corrupt each other's position!
   - *Fix*: Keep cursor state on a separate `CursorIterator` returned fresh by `PaginatedStream.__iter__()`.
2. **Stopping early on an empty middle page**: When a backend filters rows by permissions (ACL) or soft-deletes, page 2 can legitimately return `items=(), next_cursor="p3"`. Writing `if not page.items: break` silently drops page 3 and all later data!
   - *Fix*: Only stop when `not buffer and next_cursor is None`.
3. **Infinite loop on a buggy/stuck backend cursor**: If a remote API returns the same `next_cursor` forever, `list(stream)` hangs until OOM.
   - *Fix*: Track `_seen_cursors` (raising `PaginationCycleError`) and enforce a `max_pages` cap (`MaxPagesExceededError`).
4. **Mutating a collection during iteration**: Removing or inserting elements in a plain `list` while iterating skips items or loops unexpectedly; mutating a `dict` raises `RuntimeError`.
   - *Fix*: Either detect structural changes with a version counter (fail-fast `ConcurrentModificationError`) or iterate over an immutable snapshot (`tuple(items)`).

---

## 7. Interview questions

1. **In Python, what is the exact difference between an `Iterable` and an `Iterator`?**
   - *Answer*: An **Iterable** (`list`, `PaginatedStream`) implements `__iter__()` and returns a fresh `Iterator` on each call, so you can loop over it multiple times. An **Iterator** (`CursorIterator`, generator objects) implements both `__iter__()` (returning `self`) and `__next__()` (returning the next item or raising `StopIteration`), so it is stateful and single-pass—once exhausted, iterating it again yields nothing.
   - *Follow-up*: What happens if you pass a generator into a function that loops over its argument *twice* (e.g., once to compute `len`/sum and once to normalize)? The second loop silently sees zero elements! Accept `Sequence[T]` if you need multiple passes, or materialize once with `tuple(items)`.

2. **How do you implement a `PeekingIterator` (supporting `peek()` without advancing `next()`) on top of any Python `Iterator`?**
   - *Answer*: Wrap the underlying iterator with a 1-element lookahead buffer (`_has_peek: bool`, `_peek_val: T` — using a boolean flag or unique `_EMPTY = object()` sentinel, **never `None`**, because `None` can be a legitimate yielded value!). `peek()` populates the buffer via `next(inner)` if empty and returns it; `__next__()` consumes and clears the buffer if populated, else calls `next(inner)`.
   - *Follow-up*: Why is `_peek_val is None` a bug in `PeekingIterator`? If the underlying iterator yields `None`, checking `if self._peek_val is None:` fails to recognize it already cached `None` and skips or overwrites it.

3. **Compare fail-fast iterators vs. snapshot iterators under concurrent modification.**
   - *Answer*: A **fail-fast iterator** (`VersionedCollection`, Java's `ArrayList` iterator) compares a version counter on each `next()` and raises `ConcurrentModificationError` immediately—cheap O(1) memory, catches bugs loudly, but not safe if mutations are expected during traversal. A **snapshot iterator** copies the elements once under a lock (O(N) memory) and iterates lock-free over the immutable snapshot—ideal for small subscriber lists (`MatchEventPublisher`), expensive for huge collections.
   - *Follow-up*: What about database cursor pagination when rows are inserted or deleted while paging? **Offset pagination** (`OFFSET 100 LIMIT 20`) duplicates or skips rows when earlier rows are inserted/deleted; **keyset/cursor pagination** (`WHERE id > last_seen_id ORDER BY id LIMIT 20`) stays stable and O(log N) indexed.

4. **Why must `CursorIterator` handle empty middle pages *and* detect cursor cycles?**
   - *Answer*: Server-side post-filtering (such as document ACLs or DynamoDB `FilterExpression`) regularly returns an empty page along with a non-null `next_cursor`—stopping on `not page.items` silently truncates results. Conversely, looping until `next_cursor is None` without tracking `_seen_cursors` turns a buggy API returning the same cursor into an infinite loop; checking `_seen_cursors` + `max_pages` protects against both bugs.
   - *Follow-up*: How do you prevent resource leaks if a caller breaks out of a generator that holds a file handle or DB cursor (`for row in stream: break`)? Use a `try/finally` block inside the generator (or implement `close()` + context manager `with open_stream() as s:`), because `break` does not guarantee immediate `__del__` cleanup in all Python implementations and `contextlib.closing` ensures deterministic release.

5. **When should you write a custom `Iterator` class vs. a Python generator (`yield`)?**
   - *Answer*: Default to a **generator function** (or generator method inside `__iter__`, as in `VersionedCollection`) for 90% of cases—it is concise and hard to get wrong. Write an explicit `Iterator` class when you need extra public API methods (`peek()`, `current_cursor`, `pages_fetched`), inspectable state for checkpointing/resuming, or explicit lifecycle methods (`close()`).
   - *Follow-up*: Can a generator be resumed after a process crash? No—Python generator frame state cannot be serialized; to resume after a crash, persist the explicit `cursor` token externally and pass it to a new `CursorIterator`.
