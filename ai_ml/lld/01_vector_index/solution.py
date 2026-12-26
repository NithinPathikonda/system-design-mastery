"""
In-Memory Vector Index (Exact + HNSW) - AI/ML Machine Coding Solution

1. ExactIndex: brute force O(N) scan. Slow, always right; the ground truth for recall.
2. HNSWIndex: layered proximity graph. Approximate, visits a small part of the data.
3. Metadata filtering, tombstone deletes, and a recall@k measurement.
"""

from __future__ import annotations
from dataclasses import dataclass, field
import heapq
import math
import random
import threading
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

Vector = Tuple[float, ...]
Metadata = Mapping[str, object]
MetadataFilter = Callable[[Metadata], bool]


class VectorIndexError(Exception):
    """Base error for the index."""


class DimensionMismatchError(VectorIndexError):
    pass


class DuplicateIdError(VectorIndexError):
    pass


class InvalidVectorError(VectorIndexError):
    pass


@dataclass(frozen=True)
class SearchHit:
    item_id: str
    score: float  # cosine similarity, higher is closer


class VectorIndex(Protocol):
    def add(self, item_id: str, vector: Sequence[float], metadata: Optional[Metadata] = None) -> None: ...
    def delete(self, item_id: str) -> bool: ...
    def search(self, query: Sequence[float], k: int, where: Optional[MetadataFilter] = None) -> List[SearchHit]: ...


def normalize(vector: Sequence[float], dim: int) -> Vector:
    """Unit length once at write time turns every later cosine into a plain dot product."""
    if len(vector) != dim:
        raise DimensionMismatchError(f"expected {dim} dimensions, got {len(vector)}")
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0 or not math.isfinite(norm):
        raise InvalidVectorError("vector must be finite and non-zero")
    return tuple(x / norm for x in vector)


def dot(a: Vector, b: Vector) -> float:
    return sum(x * y for x, y in zip(a, b))


class ExactIndex:
    def __init__(self, dim: int) -> None:
        self._dim = dim
        self._items: Dict[str, Tuple[Vector, Metadata]] = {}
        self._lock = threading.RLock()

    def add(self, item_id: str, vector: Sequence[float], metadata: Optional[Metadata] = None) -> None:
        unit = normalize(vector, self._dim)
        with self._lock:
            if item_id in self._items:
                raise DuplicateIdError(item_id)
            self._items[item_id] = (unit, dict(metadata or {}))

    def delete(self, item_id: str) -> bool:
        with self._lock:
            return self._items.pop(item_id, None) is not None

    def search(self, query: Sequence[float], k: int, where: Optional[MetadataFilter] = None) -> List[SearchHit]:
        q = normalize(query, self._dim)
        with self._lock:
            hits = [
                SearchHit(item_id, dot(q, vec))
                for item_id, (vec, meta) in self._items.items()
                if where is None or where(meta)
            ]
        return heapq.nlargest(k, hits, key=lambda h: h.score)


@dataclass
class _Node:
    item_id: str
    vector: Vector
    metadata: Metadata
    neighbors: List[Set[int]] = field(default_factory=list)  # one set per layer
    deleted: bool = False


class HNSWIndex:
    """
    m               : links per node. More = better recall, more memory.
    ef_construction : beam width while inserting. More = better graph, slower writes.
    ef_search       : beam width while querying. The recall/latency dial at runtime.
    """

    def __init__(self, dim: int, m: int = 12, ef_construction: int = 80, ef_search: int = 60, seed: int = 7) -> None:
        if m < 2:
            raise ValueError("m must be at least 2")
        self._dim = dim
        self._m = m
        self._ef_construction = ef_construction
        self._ef_search = ef_search
        self._level_scale = 1.0 / math.log(m)
        self._rng = random.Random(seed)
        self._nodes: List[_Node] = []
        self._live: Dict[str, int] = {}
        self._entry: Optional[int] = None
        self._lock = threading.RLock()
        self.last_visited = 0

    def add(self, item_id: str, vector: Sequence[float], metadata: Optional[Metadata] = None) -> None:
        unit = normalize(vector, self._dim)
        with self._lock:
            if item_id in self._live:
                raise DuplicateIdError(item_id)
            level = int(-math.log(1.0 - self._rng.random()) * self._level_scale)
            new = len(self._nodes)
            node = _Node(item_id, unit, dict(metadata or {}), [set() for _ in range(level + 1)])
            self._nodes.append(node)
            self._live[item_id] = new
            if self._entry is None:
                self._entry = new
                return

            top = len(self._nodes[self._entry].neighbors) - 1
            entries = [self._entry]
            # Express lanes: above the node's own level only the single best entry is needed.
            for layer in range(top, level, -1):
                entries = [self._beam(unit, entries, 1, layer)[0][1]]
            for layer in range(min(level, top), -1, -1):
                found = self._beam(unit, entries, self._ef_construction, layer)
                for other in self._select(found, self._m):
                    self._connect(new, other, layer)
                entries = [i for _, i in found]
            if level > top:
                self._entry = new

    def delete(self, item_id: str) -> bool:
        """Tombstone: the node stays navigable so the graph does not fall apart."""
        with self._lock:
            index = self._live.pop(item_id, None)
            if index is None:
                return False
            self._nodes[index].deleted = True
            return True

    def search(self, query: Sequence[float], k: int, where: Optional[MetadataFilter] = None) -> List[SearchHit]:
        q = normalize(query, self._dim)
        if k <= 0:
            return []
        with self._lock:
            self.last_visited = 0
            if self._entry is None:
                return []
            entries = [self._entry]
            for layer in range(len(self._nodes[self._entry].neighbors) - 1, 0, -1):
                entries = [self._beam(q, entries, 1, layer)[0][1]]

            def accepts(i: int) -> bool:
                node = self._nodes[i]
                return not node.deleted and (where is None or where(node.metadata))

            # Filter during traversal. Filtering after top-k can return almost nothing.
            found = self._beam(q, entries, max(self._ef_search, k), 0, accepts)
            return [SearchHit(self._nodes[i].item_id, s) for s, i in found[:k]]

    def _beam(
        self, q: Vector, entries: List[int], ef: int, layer: int, accepts: Optional[Callable[[int], bool]] = None
    ) -> List[Tuple[float, int]]:
        """Best-first search. Rejected nodes are still walked through, just not returned."""
        visited = set(entries)
        frontier: List[Tuple[float, int]] = []  # max-heap by similarity
        best: List[Tuple[float, int]] = []  # min-heap of the ef best accepted
        for i in entries:
            s = dot(q, self._nodes[i].vector)
            heapq.heappush(frontier, (-s, i))
            if accepts is None or accepts(i):
                heapq.heappush(best, (s, i))
        while len(best) > ef:
            heapq.heappop(best)
        while frontier:
            neg, current = heapq.heappop(frontier)
            if len(best) >= ef and -neg < best[0][0]:
                break  # nothing left can beat the worst result we hold
            for n in self._nodes[current].neighbors[layer]:
                if n in visited:
                    continue
                visited.add(n)
                s = dot(q, self._nodes[n].vector)
                if len(best) < ef or s > best[0][0]:
                    heapq.heappush(frontier, (-s, n))
                    if accepts is None or accepts(n):
                        heapq.heappush(best, (s, n))
                        if len(best) > ef:
                            heapq.heappop(best)
        self.last_visited += len(visited)
        return sorted(best, reverse=True)

    def _select(self, candidates: List[Tuple[float, int]], limit: int) -> List[int]:
        """
        Diversity heuristic: skip a candidate that is closer to an already chosen
        neighbour than to us. Keeps long-range links, so clusters stay connected.
        """
        chosen: List[int] = []
        skipped: List[int] = []
        for score, i in candidates:
            if len(chosen) == limit:
                break
            vec = self._nodes[i].vector
            if all(dot(vec, self._nodes[c].vector) < score for c in chosen):
                chosen.append(i)
            else:
                skipped.append(i)
        return chosen + skipped[: limit - len(chosen)]

    def _connect(self, a: int, b: int, layer: int) -> None:
        cap = self._m * 2 if layer == 0 else self._m
        for src, dst in ((a, b), (b, a)):
            links = self._nodes[src].neighbors[layer]
            links.add(dst)
            if len(links) > cap:
                origin = self._nodes[src].vector
                ranked = sorted(((dot(origin, self._nodes[i].vector), i) for i in links), reverse=True)
                self._nodes[src].neighbors[layer] = set(self._select(ranked, cap))


def recall_at_k(index: VectorIndex, truth: VectorIndex, queries: Sequence[Sequence[float]], k: int) -> float:
    found = expected = 0
    for q in queries:
        want = {h.item_id for h in truth.search(q, k)}
        found += len(want & {h.item_id for h in index.search(q, k)})
        expected += len(want)
    return found / expected if expected else 1.0


if __name__ == "__main__":
    rng = random.Random(42)
    DIM, N = 16, 2000

    def rand_vec() -> List[float]:
        return [rng.gauss(0, 1) for _ in range(DIM)]

    exact, hnsw = ExactIndex(DIM), HNSWIndex(DIM)
    for n in range(N):
        v, meta = rand_vec(), {"tenant": f"t{n % 10}"}
        exact.add(f"doc{n}", v, meta)
        hnsw.add(f"doc{n}", v, meta)
    queries = [rand_vec() for _ in range(50)]

    print("=== Recall vs exact search ===")
    recall = recall_at_k(hnsw, exact, queries, k=10)
    hnsw.search(queries[0], 10)
    print(f"recall@10={recall:.3f}, distance checks={hnsw.last_visited} of {N}")
    assert recall >= 0.95
    assert hnsw.last_visited < N / 2

    print("=== Filtered search still fills k ===")
    only_t3 = lambda m: m["tenant"] == "t3"
    for q in queries:
        got = hnsw.search(q, 10, only_t3)
        assert len(got) == 10
        assert all(int(h.item_id[3:]) % 10 == 3 for h in got)

    print("=== Deleted items disappear, id can be reused ===")
    top = hnsw.search(queries[0], 1)[0].item_id
    assert hnsw.delete(top) and not hnsw.delete(top)
    assert top not in {h.item_id for h in hnsw.search(queries[0], 50)}
    hnsw.add(top, queries[0])
    assert hnsw.search(queries[0], 1)[0].item_id == top

    print("=== Bad input is rejected ===")
    for bad, error in (([1.0], DimensionMismatchError), ([0.0] * DIM, InvalidVectorError)):
        try:
            hnsw.add("bad", bad)
            raise AssertionError("should have been rejected")
        except error:
            pass
    assert HNSWIndex(DIM).search(queries[0], 5) == []
    print("Vector index verified!")
