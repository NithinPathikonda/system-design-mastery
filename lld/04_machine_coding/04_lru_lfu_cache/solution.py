"""
In-Memory Thread-Safe LRU & LFU Cache - SDE-III Machine Coding Solution
Algorithms:
1. LRU Cache: Doubly Linked List + Hash Map (Strict O(1) Get and Put).
2. LFU Cache: Hash Map + Frequency Doubly Linked Lists + min_frequency pointer (Strict O(1) Get and Put).
3. Thread-Safe Wrapper using threading.RLock.
"""

from __future__ import annotations
import threading
from typing import Dict, Generic, Optional, TypeVar

K = TypeVar("K")
V = TypeVar("V")


def _checked_capacity(capacity: int) -> int:
    # NaN would pass a plain `capacity <= 0` check, and the cache would then grow for ever
    if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
        raise ValueError("Capacity must be a positive whole number.")
    return capacity


# ==============================================================================
# 1. DOUBLY LINKED LIST PRIMITIVES FOR O(1) EVICTION
# ==============================================================================

class Node(Generic[K, V]):
    def __init__(self, key: K, value: V, freq: int = 1) -> None:
        self.key: K = key
        self.value: V = value
        self.freq: int = freq
        self.prev: Optional[Node[K, V]] = None
        self.next: Optional[Node[K, V]] = None


class DoublyLinkedList(Generic[K, V]):
    def __init__(self) -> None:
        self.head: Node[K, V] = Node(None, None)  # Dummy head
        self.tail: Node[K, V] = Node(None, None)  # Dummy tail
        self.head.next = self.tail
        self.tail.prev = self.head
        self.size = 0

    def add_to_head(self, node: Node[K, V]) -> None:
        node.next = self.head.next
        node.prev = self.head
        if self.head.next:
            self.head.next.prev = node
        self.head.next = node
        self.size += 1

    def remove_node(self, node: Node[K, V]) -> None:
        if node.prev:
            node.prev.next = node.next
        if node.next:
            node.next.prev = node.prev
        node.prev = None
        node.next = None
        self.size -= 1

    def remove_tail(self) -> Optional[Node[K, V]]:
        if self.size == 0 or not self.tail.prev or self.tail.prev is self.head:
            return None
        lru_node = self.tail.prev
        self.remove_node(lru_node)
        return lru_node


# ==============================================================================
# 2. LRU CACHE (STRICT O(1))
# ==============================================================================

class LRUCache(Generic[K, V]):
    def __init__(self, capacity: int) -> None:
        self.capacity = _checked_capacity(capacity)
        self._cache: Dict[K, Node[K, V]] = {}
        self._list: DoublyLinkedList[K, V] = DoublyLinkedList()
        self._lock = threading.RLock()

    def get(self, key: K) -> Optional[V]:
        with self._lock:
            node = self._cache.get(key)
            if node is None:
                return None
            # Move accessed node to head (most recently used)
            self._list.remove_node(node)
            self._list.add_to_head(node)
            return node.value

    def put(self, key: K, value: V) -> None:
        with self._lock:
            if key in self._cache:
                node = self._cache[key]
                node.value = value
                self._list.remove_node(node)
                self._list.add_to_head(node)
                return

            if len(self._cache) >= self.capacity:
                evicted = self._list.remove_tail()
                if evicted is not None:  # the key itself may be None
                    del self._cache[evicted.key]

            new_node = Node(key, value)
            self._cache[key] = new_node
            self._list.add_to_head(new_node)


# ==============================================================================
# 3. LFU CACHE (STRICT O(1))
# ==============================================================================

class LFUCache(Generic[K, V]):
    def __init__(self, capacity: int) -> None:
        self.capacity = _checked_capacity(capacity)
        self._key_map: Dict[K, Node[K, V]] = {}
        self._freq_map: Dict[int, DoublyLinkedList[K, V]] = {}
        self._min_freq = 0
        self._lock = threading.RLock()

    def _update_freq(self, node: Node[K, V]) -> None:
        old_freq = node.freq
        freq_list = self._freq_map[old_freq]
        freq_list.remove_node(node)

        if freq_list.size == 0:
            del self._freq_map[old_freq]
            if self._min_freq == old_freq:
                self._min_freq += 1

        node.freq += 1
        new_list = self._freq_map.setdefault(node.freq, DoublyLinkedList())
        new_list.add_to_head(node)

    def get(self, key: K) -> Optional[V]:
        with self._lock:
            node = self._key_map.get(key)
            if node is None:
                return None
            self._update_freq(node)
            return node.value

    def put(self, key: K, value: V) -> None:
        with self._lock:
            if key in self._key_map:
                node = self._key_map[key]
                node.value = value
                self._update_freq(node)
                return

            if len(self._key_map) >= self.capacity:
                min_list = self._freq_map[self._min_freq]
                evicted = min_list.remove_tail()
                if evicted is not None:  # the key itself may be None
                    del self._key_map[evicted.key]
                if min_list.size == 0:
                    del self._freq_map[self._min_freq]

            new_node = Node(key, value, freq=1)
            self._key_map[key] = new_node
            self._min_freq = 1
            self._freq_map.setdefault(1, DoublyLinkedList()).add_to_head(new_node)


# ==============================================================================
# VERIFICATION RUNNER
# ==============================================================================

class SlowModel:
    """The rules written in the simplest way: scan everything. Used to check the fast versions."""

    def __init__(self, capacity: int, by_frequency: bool) -> None:
        self._capacity = capacity
        self._by_frequency = by_frequency
        self._items: Dict[int, int] = {}
        self._uses: Dict[int, int] = {}
        self._last: Dict[int, int] = {}
        self._now = 0

    def _touch(self, key: int) -> None:
        self._now += 1
        self._last[key] = self._now
        self._uses[key] = self._uses.get(key, 0) + 1

    def get(self, key: int) -> Optional[int]:
        if key not in self._items:
            return None
        self._touch(key)
        return self._items[key]

    def put(self, key: int, value: int) -> None:
        if key not in self._items and len(self._items) >= self._capacity:
            victim = min(self._items, key=lambda k: (self._uses[k] if self._by_frequency else 0, self._last[k]))
            for table in (self._items, self._uses, self._last):
                del table[victim]
        self._items[key] = value
        self._touch(key)


if __name__ == "__main__":
    import random

    lru = LRUCache[str, int](capacity=2)
    lru.put("A", 1)
    lru.put("B", 2)
    assert lru.get("A") == 1  # A is now the most recent
    lru.put("C", 3)           # evicts B
    assert lru.get("B") is None and lru.get("C") == 3

    lfu = LFUCache[str, int](capacity=2)
    lfu.put("A", 10)
    lfu.put("B", 20)
    assert lfu.get("A") == 10  # A was used twice, B once
    lfu.put("C", 30)           # evicts B
    assert lfu.get("B") is None and lfu.get("A") == 10 and lfu.get("C") == 30

    # Thousands of random calls must match the slow and simple version
    rng = random.Random(7)
    for capacity in (1, 2, 3, 5):
        for fast, by_frequency in ((LRUCache[int, int](capacity), False), (LFUCache[int, int](capacity), True)):
            slow = SlowModel(capacity, by_frequency)
            for step in range(4_000):
                key = rng.randrange(8)
                if rng.random() < 0.5:
                    assert fast.get(key) == slow.get(key), (capacity, by_frequency, step)
                else:
                    fast.put(key, step)
                    slow.put(key, step)

    # A capacity that is not a whole number, and None as a key
    for cache_type in (LRUCache, LFUCache):
        for bad in (0, -1, 1.5, True, float("nan")):
            try:
                cache_type(bad)  # type: ignore[arg-type]
            except ValueError:
                continue
            raise AssertionError(f"expected ValueError for {bad}")
        one = cache_type(1)
        one.put(None, 1)
        one.put("a", 2)
        assert one.get(None) is None and one.get("a") == 2, "None must be evicted like any other key"

    # Many threads: never above capacity, and the list and the map still agree
    shared = LRUCache[int, int](capacity=10)
    wrong: list[int] = []

    def hammer(seed: int) -> None:
        local = random.Random(seed)
        for _ in range(2_000):
            key = local.randrange(30)
            shared.put(key, key)
            if shared.get(key) not in (key, None):
                wrong.append(key)  # an assert here would only stop this thread, unseen

    threads = [threading.Thread(target=hammer, args=(seed,)) for seed in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wrong == [] and len(shared._cache) == shared._list.size == 10

    print("LRU and LFU caches passed!")
