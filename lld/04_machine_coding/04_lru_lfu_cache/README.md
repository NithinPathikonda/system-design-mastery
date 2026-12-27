# Machine Coding: In-Memory LRU & LFU Cache
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Finding an item must be fast, and so must knowing which item to throw away.
- **Picture it**: A small desk with room for five books in one pile. Each time you use a book, you put it back on top. When a new book comes and the desk is full, the bottom one goes. A note tells you where in the pile each book is.
- **Key idea**: The note is a *hash map* and the pile is a *doubly linked list*. Together they find, move and remove an item in a constant number of steps. For LFU, keep one pile for each number of uses, and remember the lowest number.
- **Why the simple way fails**: Store the time of last use and search for the oldest when the cache is full. With *1 million* items, each removal reads a million times.
- **Remember**: "The map finds the item, the list knows the order, so `get` and `put` are both O(1)."

---

## 1. Functional Requirements (FR)
- `get(key)` returns value if present, else None.
- `put(key, value)` inserts or updates key.
- When capacity is reached, evict least recently used (LRU) or least frequently used (LFU) key.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Strict O(1) time complexity for both get and put operations.
- Thread-safe operations using `threading.RLock`.

---

## 3. Recommended Design Patterns
- Hash map plus doubly linked list: O(1) lookup, move and eviction
- LFU: one list per frequency plus a `min_freq` pointer
- One lock around each operation, because even `get` changes the order

---

## 4. Edge Cases to Cover
- Reading a key protects it: with room for two, `put A, put B, get A, put C` removes B.
- Updating a key counts as a use and never evicts anything.
- LFU with equal counts removes the one used longest ago.
- Capacity 0, 1.5 or `NaN` is refused. With `NaN`, no comparison is ever true and the cache would grow for ever.
- `None` as a key is evicted like any other key.
- A stored `None` looks the same as "not found" here. Say so, and offer a default value or an exception.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–5 | Ask about threads, expiry and the size limit | Is the limit a number of items or bytes? |
| 5–20 | Doubly linked list with two dummy ends | The dummies remove every special case for first and last |
| 20–35 | `LRUCache`: map plus list | The map finds the node, the list knows the order |
| 35–50 | `LFUCache`: one list per count, `min_freq` | A new key always sets the minimum back to 1 |
| 50–60 | Compare with a slow, simple version on random calls | This finds the pointer mistakes you cannot see |

| Operation | Cost | Why |
|---|---|---|
| `get` and `put` | O(1) | In both caches, also when something is evicted |
| Memory | O(capacity) | One node and one map entry per item |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/04_lru_lfu_cache/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Why does `get` need the lock?**
   It moves the item to the front of the list, so it writes. Two unprotected calls could break the links.
2. **How do you keep `min_freq` right in O(1)?**
   It changes in two cases only. A new key sets it to 1. When the last item leaves the lowest list because it was read, that item moves to the next frequency, so the minimum goes up by exactly 1.
3. **When is LFU worse than LRU?**
   When popularity changes. An item that was popular yesterday keeps its high count and stays, while new items are evicted. Fix it by ageing the counts. LRU has the opposite weakness: one big scan can push out useful items.
4. **How would you reduce lock contention?**
   Split keys over several smaller caches, each with its own lock. Eviction is then per shard and not exactly global LRU, which is normally acceptable.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class LRUCache {
        +get(key) V
        +put(key, value)
    }
    class LFUCache {
        -int _min_freq
        +get(key) V
        +put(key, value)
    }
    class DoublyLinkedList {
        +int size
        +add_to_head(node)
        +remove_node(node)
        +remove_tail() Node
    }
    class Node {
        +K key
        +V value
        +int freq
        +Node prev
        +Node next
    }
    LRUCache "1" *-- "1" DoublyLinkedList : newest first
    LFUCache "1" *-- "many" DoublyLinkedList : one per frequency
    DoublyLinkedList o-- Node
    LRUCache --> Node : key to node map
    LFUCache --> Node : key to node map
```

### LRU put
```mermaid
flowchart TD
    A["put(key, value), under the lock"] --> B{"key in the map?"}
    B -->|yes| C["update the value, move the node to the head"]
    B -->|no| D{"cache full?"}
    D -->|yes| E["remove the tail node and its map entry"]
    D -->|no| F["add a new node at the head and in the map"]
    E --> F
```

**Say while drawing:** The map finds the node in O(1), and the linked list moves it in O(1). Neither can do both alone.
