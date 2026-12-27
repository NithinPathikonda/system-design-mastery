# Machine Coding: In-Memory LRU & LFU Cache
**Difficulty**: `Hard` | **Language**: `Python 3.15`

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

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/04_lru_lfu_cache/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Why does `get` need the lock?**
   It moves the item to the front of the list, so it writes. Two unprotected calls could break the links.
2. **How do you keep `min_freq` right in O(1)?**
   It changes in two cases only. A new key sets it to 1. When the last item leaves the lowest list because it was read, that item moves to the next frequency, so the minimum goes up by exactly 1.
3. **When is LFU worse than LRU?**
   When popularity changes. An item that was popular yesterday keeps its high count and stays, while new items are evicted. Fix it by ageing the counts. LRU has the opposite weakness: one big scan can push out useful items.
4. **How would you reduce lock contention?**
   Split keys over several smaller caches, each with its own lock. Eviction is then per shard and not exactly global LRU, which is normally acceptable.

---

## 6. Diagrams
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
