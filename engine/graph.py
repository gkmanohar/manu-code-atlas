"""Graph algorithms over extracted relations: cycles (Tarjan SCC), aggregation, impact traversal."""
from __future__ import annotations

import posixpath
from collections import defaultdict, deque

DEPENDENCY_KINDS = {"imports", "reexports", "calls", "inherits", "implements", "references", "routes_to", "db_relation", "renders"}


def tarjan_scc(nodes, edges: dict[str, set[str]]) -> list[list[str]]:
    """Iterative Tarjan. Returns SCCs with >1 node, plus single nodes with a self-loop."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]
    for start in nodes:
        if start in index:
            continue
        work = [(start, iter(sorted(edges.get(start, ()))))]
        index[start] = low[start] = counter[0]; counter[0] += 1
        stack.append(start); on.add(start)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter[0]; counter[0] += 1
                    stack.append(nxt); on.add(nxt)
                    work.append((nxt, iter(sorted(edges.get(nxt, ())))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop(); on.discard(w); comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1 or v in edges.get(v, ()):
                        out.append(sorted(comp))
    return sorted(out, key=lambda c: (-len(c), c))


def cycle_path(comp: list[str], edges: dict[str, set[str]]) -> list[str]:
    """A concrete cycle through the component (for display): BFS back to the start node."""
    start = comp[0]
    members = set(comp)
    prev = {start: None}
    q = deque([start])
    while q:
        v = q.popleft()
        for w in sorted(edges.get(v, ())):
            if w == start:
                path = [v]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                return list(reversed(path)) + [start]
            if w in members and w not in prev:
                prev[w] = v
                q.append(w)
    return comp + [start]


def file_edges(relations, kinds=("imports", "reexports")) -> dict[str, set[str]]:
    e = defaultdict(set)
    for r in relations:
        if r["kind"] in kinds and r.get("dst_path") and r["dst_path"] != r["src_path"]:
            e[r["src_path"]].add(r["dst_path"])
    return e


def group_of(path: str, depth: int) -> str:
    d = posixpath.dirname(path)
    if not d:
        return "(root)"
    return "/".join(d.split("/")[:depth])


def impact(target_files: set[str], target_symbols: set[tuple[str, str]], relations: list[dict],
           max_depth: int = 6) -> dict:
    """Reverse traversal: who depends (transitively) on the targets?

    Nodes are files and symbols. A relation src→dst means src depends on dst, so we walk dst→src.
    Returns affected nodes with depth, the path from the target, and the supporting relation ids.
    """
    rev = defaultdict(list)   # node -> [(dependent_node, relation)]
    for r in relations:
        if r["kind"] not in DEPENDENCY_KINDS or not r.get("dst_path") or r["confidence"] == "unresolved":
            continue
        dst = ("S", r["dst_path"], r["dst_symbol"]) if r.get("dst_symbol") else ("F", r["dst_path"], None)
        src = ("S", r["src_path"], r["src_symbol"]) if r.get("src_symbol") else ("F", r["src_path"], None)
        if src == dst:
            continue
        rev[dst].append((src, r))
        if dst[0] == "S":   # depending on a symbol implies depending on its file
            rev[("F", dst[1], None)].append((src, r))
    starts = [("F", f, None) for f in target_files] + [("S", p, q) for p, q in target_symbols]
    # a symbol target also covers its nested members (methods of a class)
    member_starts = []
    for (kind, p, q) in list(rev.keys()):
        if kind == "S" and any(p == sp and q and q.startswith(sq + ".") for sp, sq in target_symbols):
            member_starts.append((kind, p, q))
    seen = {s: (0, [s], None) for s in starts + member_starts}
    q = deque(starts + member_starts)
    while q:
        node = q.popleft()
        depth, path, _ = seen[node]
        if depth >= max_depth:
            continue
        for dep, rel in rev.get(node, []):
            if dep not in seen:
                seen[dep] = (depth + 1, path + [dep], rel)
                q.append(dep)
    affected = []
    for node, (depth, path, rel) in seen.items():
        if depth == 0:
            continue
        affected.append({"node": node, "depth": depth, "path": path, "relation": rel})
    affected.sort(key=lambda a: (a["depth"], a["node"][1], a["node"][2] or ""))
    return {"affected": affected, "max_depth": max_depth}
