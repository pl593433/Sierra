"""Logical programming reasoning, DSA solver/verifier, recurrence analyzer,
dry-run tracing, and empirical algorithm benchmark comparator for Sierra.

Integrates cleanly with core.dsa_library (450-DSA-Questions) without duplicating it.
"""

from __future__ import annotations

import hashlib
import heapq
import math
import time
import tracemalloc
from collections import OrderedDict, defaultdict, deque
from typing import Any, Callable

from core import dsa_library

# ── Core Data Structures (Deterministic & Verified) ───────────────────────────

class DisjointSetUnion:
    """Disjoint Set Union with path compression and union by rank."""

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank = [0] * n
        self.components = n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1
        self.components -= 1
        return True


class FenwickTree:
    """Binary Indexed Tree supporting O(log n) point add and prefix/range sum."""

    def __init__(self, values: list[int | float]) -> None:
        self.n = len(values)
        self.tree = [0.0] * (self.n + 1)
        for i, v in enumerate(values):
            self.add(i, v)

    def add(self, idx: int, delta: int | float) -> None:
        i = idx + 1
        while i <= self.n:
            self.tree[i] += delta
            i += i & -i

    def prefix_sum(self, idx: int) -> float:
        res = 0.0
        i = min(idx + 1, self.n)
        while i > 0:
            res += self.tree[i]
            i -= i & -i
        return res

    def range_sum(self, left: int, right: int) -> float:
        if left > right:
            return 0.0
        return self.prefix_sum(right) - (self.prefix_sum(left - 1) if left > 0 else 0.0)


class SegmentTree:
    """Iterative segment tree supporting O(log n) point update and range sum/min."""

    def __init__(self, values: list[int | float], mode: str = "sum") -> None:
        self.n = len(values)
        self.mode = mode
        self.identity = 0.0 if mode == "sum" else float("inf")
        self.op = (lambda a, b: a + b) if mode == "sum" else min
        self.tree = [self.identity] * (2 * self.n)
        for i, v in enumerate(values):
            self.tree[self.n + i] = float(v)
        for i in range(self.n - 1, 0, -1):
            self.tree[i] = self.op(self.tree[2 * i], self.tree[2 * i + 1])

    def update(self, idx: int, value: int | float) -> None:
        pos = idx + self.n
        self.tree[pos] = float(value)
        while pos > 1:
            pos >>= 1
            self.tree[pos] = self.op(self.tree[2 * pos], self.tree[2 * pos + 1])

    def query(self, left: int, right_inclusive: int) -> float:
        l = left + self.n
        r = right_inclusive + 1 + self.n
        res = self.identity
        while l < r:
            if l & 1:
                res = self.op(res, self.tree[l])
                l += 1
            if r & 1:
                r -= 1
                res = self.op(res, self.tree[r])
            l >>= 1
            r >>= 1
        return res


class Trie:
    """Prefix tree supporting O(L) insert, search, and prefix queries."""

    def __init__(self) -> None:
        self.root: dict[str, Any] = {"_end": False}

    def insert(self, word: str) -> None:
        node = self.root
        for ch in word:
            node = node.setdefault(ch, {"_end": False})
        node["_end"] = True

    def search(self, word: str) -> bool:
        node = self.root
        for ch in word:
            if ch not in node:
                return False
            node = node[ch]
        return bool(node.get("_end"))

    def starts_with(self, prefix: str) -> bool:
        node = self.root
        for ch in prefix:
            if ch not in node:
                return False
            node = node[ch]
        return True


class LRUCache:
    """O(1) get/put Least Recently Used cache."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be > 0")
        self.capacity = capacity
        self._data: OrderedDict[Any, Any] = OrderedDict()

    def get(self, key: Any, default: Any = -1) -> Any:
        if key not in self._data:
            return default
        self._data.move_to_end(key)
        return self._data[key]

    def put(self, key: Any, value: Any) -> None:
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self.capacity:
            self._data.popitem(last=False)


class BloomFilter:
    """Probabilistic set membership filter (zero false negatives)."""

    def __init__(self, bit_size: int = 1024, num_hashes: int = 3) -> None:
        self.bit_size = max(16, bit_size)
        self.num_hashes = max(1, num_hashes)
        self._bits = bytearray((self.bit_size + 7) // 8)

    def _positions(self, item: str) -> list[int]:
        positions: list[int] = []
        raw = item.encode("utf-8")
        for seed in range(self.num_hashes):
            digest = hashlib.blake2b(raw + seed.to_bytes(2, "little"), digest_size=8).digest()
            positions.append(int.from_bytes(digest, "little") % self.bit_size)
        return positions

    def add(self, item: str) -> None:
        for pos in self._positions(item):
            self._bits[pos >> 3] |= 1 << (pos & 7)

    def __contains__(self, item: str) -> bool:
        return all(self._bits[pos >> 3] & (1 << (pos & 7)) for pos in self._positions(item))


# ── Deterministic Graph, String & DP Algorithms ───────────────────────────────

def dijkstra(graph: dict[Any, list[tuple[Any, float]]], start: Any) -> dict[str, Any]:
    """Shortest paths with non-negative weights via binary heap."""
    dist: dict[Any, float] = {start: 0.0}
    parent: dict[Any, Any] = {start: None}
    pq: list[tuple[float, Any]] = [(0.0, start)]
    visited: set[Any] = set()
    trace: list[str] = []

    while pq:
        d, u = heapq.heappop(pq)
        if u in visited:
            continue
        visited.add(u)
        trace.append(f"visit {u} dist={d}")
        for v, w in graph.get(u, []):
            if w < 0:
                raise ValueError(f"Dijkstra requires non-negative edge weights (got {w} on {u}->{v})")
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                parent[v] = u
                heapq.heappush(pq, (nd, v))
    return {"distances": dist, "parents": parent, "trace": trace, "complexity": "O((V + E) log V)"}


def bellman_ford(num_vertices: int, edges: list[tuple[int, int, float]], start: int) -> dict[str, Any]:
    """Shortest paths supporting negative edge weights and negative-cycle detection."""
    dist = [float("inf")] * num_vertices
    dist[start] = 0.0
    for _ in range(max(0, num_vertices - 1)):
        changed = False
        for u, v, w in edges:
            if dist[u] != float("inf") and dist[u] + w < dist[v]:
                dist[v] = dist[u] + w
                changed = True
        if not changed:
            break
    neg_cycle = any(dist[u] != float("inf") and dist[u] + w < dist[v] for u, v, w in edges)
    return {"distances": dist, "negative_cycle_detected": neg_cycle, "complexity": "O(V * E)"}


def topological_sort(num_vertices: int, edges: list[tuple[int, int]]) -> dict[str, Any]:
    """Kahn's BFS topological ordering with cycle detection."""
    adj: dict[int, list[int]] = defaultdict(list)
    indegree = [0] * num_vertices
    for u, v in edges:
        adj[u].append(v)
        indegree[v] += 1
    q = deque(i for i in range(num_vertices) if indegree[i] == 0)
    order: list[int] = []
    while q:
        u = q.popleft()
        order.append(u)
        for v in adj[u]:
            indegree[v] -= 1
            if indegree[v] == 0:
                q.append(v)
    return {"order": order, "has_cycle": len(order) != num_vertices, "complexity": "O(V + E)"}


def tarjan_scc(num_vertices: int, edges: list[tuple[int, int]]) -> dict[str, Any]:
    """Strongly connected components using Tarjan's DFS algorithm."""
    adj: dict[int, list[int]] = defaultdict(list)
    for u, v in edges:
        adj[u].append(v)
    index = 0
    indices = [-1] * num_vertices
    lowlink = [0] * num_vertices
    on_stack = [False] * num_vertices
    stack: list[int] = []
    sccs: list[list[int]] = []

    def strongconnect(v: int) -> None:
        nonlocal index
        indices[v] = lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack[v] = True
        for w in adj[v]:
            if indices[w] == -1:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif on_stack[w]:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[int] = []
            while True:
                w = stack.pop()
                on_stack[w] = False
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for v in range(num_vertices):
        if indices[v] == -1:
            strongconnect(v)
    return {"components": sccs, "count": len(sccs), "complexity": "O(V + E)"}


def kruskal_mst(num_vertices: int, edges: list[tuple[int, int, float]]) -> dict[str, Any]:
    """Minimum Spanning Tree using sorted edges and DisjointSetUnion."""
    dsu = DisjointSetUnion(num_vertices)
    chosen: list[tuple[int, int, float]] = []
    total_weight = 0.0
    for u, v, w in sorted(edges, key=lambda e: e[2]):
        if dsu.union(u, v):
            chosen.append((u, v, w))
            total_weight += w
    return {
        "edges": chosen,
        "total_weight": total_weight,
        "connected": dsu.components == 1 if num_vertices > 0 else True,
        "complexity": "O(E log E)",
    }


def kmp_search(text: str, pattern: str) -> dict[str, Any]:
    """Knuth-Morris-Pratt exact substring matching in O(N + M)."""
    if not pattern:
        return {"matches": list(range(len(text) + 1)), "lps": [], "complexity": "O(N + M)"}
    lps = [0] * len(pattern)
    j = 0
    for i in range(1, len(pattern)):
        while j > 0 and pattern[i] != pattern[j]:
            j = lps[j - 1]
        if pattern[i] == pattern[j]:
            j += 1
            lps[i] = j
    matches: list[int] = []
    j = 0
    for i, ch in enumerate(text):
        while j > 0 and ch != pattern[j]:
            j = lps[j - 1]
        if ch == pattern[j]:
            j += 1
            if j == len(pattern):
                matches.append(i - j + 1)
                j = lps[j - 1]
    return {"matches": matches, "lps": lps, "complexity": "O(N + M)"}


def z_algorithm(s: str) -> list[int]:
    """Compute Z-array where Z[i] is longest common prefix of s and s[i:]."""
    n = len(s)
    z = [0] * n
    l = r = 0
    for i in range(1, n):
        if i <= r:
            z[i] = min(r - i + 1, z[i - l])
        while i + z[i] < n and s[z[i]] == s[i + z[i]]:
            z[i] += 1
        if i + z[i] - 1 > r:
            l, r = i, i + z[i] - 1
    return z


def knapsack_01(weights: list[int], values: list[int], capacity: int) -> dict[str, Any]:
    """0/1 Knapsack DP returning optimal value, selected indices, and complexity."""
    if len(weights) != len(values) or capacity < 0:
        raise ValueError("Invalid weights/values/capacity inputs")
    n = len(weights)
    dp = [[0] * (capacity + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        wi, vi = weights[i - 1], values[i - 1]
        for w in range(capacity + 1):
            dp[i][w] = dp[i - 1][w]
            if wi <= w and dp[i - 1][w - wi] + vi > dp[i][w]:
                dp[i][w] = dp[i - 1][w - wi] + vi
    chosen: list[int] = []
    w = capacity
    for i in range(n, 0, -1):
        if dp[i][w] != dp[i - 1][w]:
            chosen.append(i - 1)
            w -= weights[i - 1]
    chosen.reverse()
    return {"max_value": dp[n][capacity], "selected_indices": chosen, "complexity": "O(n * W) time, O(n * W) space"}


# ── Master Theorem & Problem Decomposition Engine ─────────────────────────────

def analyze_recurrence(a: float, b: float, k: float, p: float = 0.0) -> dict[str, Any]:
    """Solve divide-and-conquer recurrence T(n) = a T(n/b) + Theta(n^k log^p n) via Master Theorem."""
    if a < 1 or b <= 1:
        return {"status": "error", "message": "Master theorem requires a >= 1 and b > 1."}
    crit = math.log(a, b)
    eps = 1e-9
    if k < crit - eps:
        case = "Case 1 (leaf-heavy)"
        theta = f"Theta(n^{crit:.4g})" if abs(crit - round(crit)) > 1e-6 else f"Theta(n^{int(round(crit))})"
    elif abs(k - crit) <= eps:
        case = "Case 2 (balanced work across levels)"
        base = "1" if abs(k) < 1e-9 else ("n" if abs(k - 1) < 1e-9 else f"n^{k:.4g}")
        if p > -1 + eps:
            log_pow = int(p + 1) if abs((p + 1) - round(p + 1)) < 1e-6 else round(p + 1, 3)
            log_part = "log n" if log_pow == 1 else f"log^{log_pow} n"
            theta = f"Theta({base} {log_part})" if base != "1" else f"Theta({log_part})"
        elif abs(p + 1) <= eps:
            theta = f"Theta({base} log log n)" if base != "1" else "Theta(log log n)"
        else:
            theta = f"Theta({base})"
    else:
        case = "Case 3 (root-heavy, assuming regularity a*f(n/b) <= c*f(n))"
        base = "1" if abs(k) < 1e-9 else ("n" if abs(k - 1) < 1e-9 else f"n^{k:.4g}")
        log_part = f" log^{p:.4g} n" if p > 0 else ""
        theta = f"Theta({base}{log_part})"

    return {
        "status": "ok",
        "recurrence": f"T(n) = {a} T(n/{b}) + Theta(n^{k} log^{p} n)",
        "critical_exponent_log_b_a": round(crit, 6),
        "master_theorem_case": case,
        "asymptotic_bound": theta,
    }


def decompose_problem(problem_statement: str, *, language: str = "python") -> dict[str, Any]:
    """Execute Sierra's structured algorithmic reasoning & problem decomposition workflow."""
    text = (problem_statement or "").strip()
    lower = text.lower()
    dsa_hits = []
    try:
        dsa_hits = dsa_library.search(text, limit=3)
    except Exception:
        dsa_hits = []

    patterns: list[str] = []
    if any(k in lower for k in ("shortest path", "weighted graph", "dijkstra", "negative edge")):
        patterns.append("Graph Shortest Path (Dijkstra for weights >= 0, Bellman-Ford if negative edges)")
    if any(k in lower for k in ("interval", "range query", "prefix", "segment", "fenwick")):
        patterns.append("Prefix Sums / Fenwick Tree / Segment Tree")
    if any(k in lower for k in ("subarray", "substring", "window", "contiguous")):
        patterns.append("Sliding Window / Two Pointers / Prefix HashMap")
    if any(k in lower for k in ("knapsack", "subsequence", "edit distance", "dp", "optimal substructure")):
        patterns.append("Dynamic Programming (define state, transition, base case, space optimization)")
    if any(k in lower for k in ("minimum maximum", "minimize the maximum", "capacity", "monotonic", "sorted")):
        patterns.append("Binary Search (direct index search or binary search on monotonic answer predicate)")
    if any(k in lower for k in ("connected component", "union", "mst", "spanning", "cycle")):
        patterns.append("Disjoint Set Union / Kruskal / Tarjan SCC / Topological Sort")
    if not patterns:
        patterns.append("Hash Map / Two Pointers / Sorting / Divide-and-Conquer")

    return {
        "status": "ok",
        "workflow": [
            "1. Understand inputs, outputs, domain bounds, and mutation rules",
            "2. Decompose into subproblems and state invariants",
            "3. Identify constraints (N <= 10^5 implies O(N log N) or O(N); N <= 20 allows O(2^N))",
            "4. Select data structure & algorithm pattern",
            "5. Design pseudocode & trace edge cases (empty, n=1, duplicates, overflow, cycles)",
            "6. Implement, test deterministically, benchmark, and verify complexity",
        ],
        "recommended_patterns": patterns,
        "edge_case_checklist": [
            "Empty input / n=0 / n=1",
            "Duplicates & negative numbers / zero weights",
            "Disconnected graphs / self-loops / cycles",
            "Integer overflow (in C/C++/Java 32-bit int -> use 64-bit long / int64_t)",
            "Recursion stack depth overflow (convert deep recursion to explicit stack if n > 10^4)",
        ],
        "target_language": language,
        "related_450_dsa_problems": dsa_hits,
    }


def dry_run_trace(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """Execute a pure Python function safely and capture result, runtime, and peak memory."""
    tracemalloc.start()
    t0 = time.perf_counter_ns()
    try:
        out = fn(*args, **kwargs)
        err = None
    except Exception as exc:
        out = None
        err = f"{type(exc).__name__}: {exc}"
    elapsed_ns = time.perf_counter_ns() - t0
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "status": "ok" if err is None else "error",
        "result": out,
        "error": err,
        "elapsed_ms": round(elapsed_ns / 1_000_000, 4),
        "peak_memory_bytes": peak,
        "current_memory_bytes": current,
    }


def compare_benchmarks(
    implementations: dict[str, Callable[..., Any]],
    *args: Any,
    iterations: int = 20,
    **kwargs: Any,
) -> dict[str, Any]:
    """Empirical wall-time & peak-memory comparison of alternative algorithm implementations."""
    results: dict[str, dict[str, Any]] = {}
    iters = max(1, min(iterations, 5000))
    baseline_out: Any = None
    consistent = True

    for idx, (name, fn) in enumerate(implementations.items()):
        tracemalloc.start()
        t0 = time.perf_counter_ns()
        last_out = None
        for _ in range(iters):
            last_out = fn(*args, **kwargs)
        elapsed_ns = time.perf_counter_ns() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        if idx == 0:
            baseline_out = last_out
        elif last_out != baseline_out:
            consistent = False

        results[name] = {
            "total_ms": round(elapsed_ns / 1_000_000, 4),
            "avg_us": round((elapsed_ns / iters) / 1_000, 3),
            "peak_memory_bytes": peak,
            "sample_output_type": type(last_out).__name__,
        }

    fastest = min(results.items(), key=lambda kv: kv[1]["total_ms"])[0] if results else None
    return {
        "status": "ok",
        "iterations": iters,
        "outputs_consistent": consistent,
        "fastest": fastest,
        "benchmarks": results,
    }
