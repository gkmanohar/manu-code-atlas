"""Read-side analysis over persisted scans: graph views, impact with risk, scan comparison, hotspots."""
from __future__ import annotations

import posixpath
from collections import Counter, defaultdict

from engine import graph as G

from .models import FileRecord, Relation, Scan, Symbol
from .services import relation_dicts

CONF_ORDER = {"verified": 0, "high": 1, "low": 2, "unresolved": 3}
LANG_COLORS = {"python": "#5B6CFF", "javascript": "#F5B231", "typescript": "#17A2B8", "other": "#9AA0B5"}
MAX_NODES = 350


def conf_ok(conf: str, min_conf: str) -> bool:
    return CONF_ORDER.get(conf, 3) <= CONF_ORDER.get(min_conf, 3)


def files_meta(scan: Scan):
    return {f["path"]: f for f in FileRecord.objects.filter(scan=scan).values("id", "path", "language", "loc", "status", "metrics")}


# --------------------------------------------------------------------------- graph
def build_graph(scan: Scan, level: str = "package", depth: int = 1, kinds=None, min_conf: str = "low",
                lang: str = "", focus: str = "", hops: int = 1, include_external: bool = False, limit: int = MAX_NODES,
                prefix: str = ""):
    """Return Cytoscape elements for package/file/symbol level graphs.

    Large graphs are never sent whole: package level aggregates, file/symbol levels are capped
    and can be focused on a node neighbourhood (`focus`, `hops`).
    """
    kinds = kinds or ["imports", "reexports", "calls", "inherits", "implements", "routes_to", "db_relation", "references"]
    rels = [r for r in relation_dicts(scan, kinds=kinds) if conf_ok(r["confidence"], min_conf)]
    fm = files_meta(scan)
    analyzed = {p for p, f in fm.items() if f["status"] in ("parsed", "partial")}
    if lang:
        analyzed = {p for p in analyzed if fm[p]["language"] == lang}
    if prefix and prefix != "(root)":
        analyzed = {p for p in analyzed if p.startswith(prefix.rstrip("/") + "/")}
    elif prefix == "(root)":
        analyzed = {p for p in analyzed if "/" not in p}
    notes = []
    nodes, edges = {}, {}

    def add_node(nid, label, ntype, **data):
        if nid not in nodes:
            nodes[nid] = {"data": {"id": nid, "label": label, "type": ntype, **data}}

    if level == "package":
        groups = defaultdict(lambda: {"files": 0, "loc": 0, "langs": Counter()})
        for p in analyzed:
            g = G.group_of(p, depth)
            groups[g]["files"] += 1
            groups[g]["loc"] += fm[p]["loc"]
            groups[g]["langs"][fm[p]["language"]] += 1
        for g, info in groups.items():
            main_lang = info["langs"].most_common(1)[0][0]
            add_node(f"pkg:{g}", g, "package", files=info["files"], loc=info["loc"], lang=main_lang,
                     color=LANG_COLORS.get(main_lang, "#9AA0B5"), size=min(90, 26 + info["files"] * 4))
        agg = defaultdict(lambda: {"count": 0, "kinds": Counter(), "conf": Counter(), "ids": []})
        for r in rels:
            if not r["dst_path"] or r["src_path"] not in analyzed or r["dst_path"] not in analyzed:
                continue
            a, b = G.group_of(r["src_path"], depth), G.group_of(r["dst_path"], depth)
            if a == b:
                continue
            e = agg[(a, b)]
            e["count"] += 1; e["kinds"][r["kind"]] += 1; e["conf"][r["confidence"]] += 1
            if len(e["ids"]) < 50:
                e["ids"].append(r["id"])
        for (a, b), e in agg.items():
            best = min(e["conf"], key=lambda c: CONF_ORDER[c])
            edges[f"{a}->{b}"] = {"data": {"id": f"e:{a}->{b}", "source": f"pkg:{a}", "target": f"pkg:{b}",
                                           "label": str(e["count"]), "count": e["count"], "kinds": dict(e["kinds"]),
                                           "confidence": best, "confidences": dict(e["conf"]), "relation_ids": e["ids"],
                                           "aggregate": True}}
        cyc_nodes = set()
        pg_edges = defaultdict(set)
        for (a, b) in agg:
            pg_edges[a].add(b)
        for comp in G.tarjan_scc(list(groups), pg_edges):
            cyc_nodes.update(comp)
        for g in cyc_nodes:
            nodes[f"pkg:{g}"]["data"]["in_cycle"] = True
        return {"elements": list(nodes.values()) + list(edges.values()), "notes": notes, "level": level,
                "total_nodes": len(nodes)}

    if level == "file":
        cyc = {p for c in scan.cycles for p in c}
        adj = defaultdict(set)
        for r in rels:
            if r["dst_path"] and r["src_path"] != r["dst_path"]:
                adj[r["src_path"]].add(r["dst_path"]); adj[r["dst_path"]].add(r["src_path"])
        selected = _neighbourhood(focus, adj, hops) if focus else set(analyzed)
        selected &= set(fm)
        if prefix and not focus:
            notes.append(f"Files under '{prefix}' only. Edges to other folders are hidden.")
        if not focus and len(selected) > limit:
            deg = Counter()
            for r in rels:
                if r["dst_path"]:
                    deg[r["src_path"]] += 1; deg[r["dst_path"]] += 1
            selected = {p for p, _ in deg.most_common(limit)}
            notes.append(f"Showing the {limit} most connected files of {len(analyzed)}. Search or focus a file to explore the rest.")
        for p in selected:
            f = fm[p]
            m = f.get("metrics") or {}
            add_node(f"file:{p}", posixpath.basename(p), "file", path=p, file_id=f["id"], lang=f["language"],
                     color=LANG_COLORS.get(f["language"], "#9AA0B5"), loc=f["loc"], group=G.group_of(p, 2),
                     in_cycle=p in cyc, complexity=m.get("max_complexity", 0), size=min(70, 22 + (f["loc"] or 0) ** 0.5 * 2),
                     focus=(p == focus))
        agg = defaultdict(lambda: {"count": 0, "kinds": Counter(), "conf": Counter(), "ids": []})
        for r in rels:
            if r["dst_path"] in selected and r["src_path"] in selected and r["src_path"] != r["dst_path"]:
                e = agg[(r["src_path"], r["dst_path"])]
                e["count"] += 1; e["kinds"][r["kind"]] += 1; e["conf"][r["confidence"]] += 1
                if len(e["ids"]) < 50:
                    e["ids"].append(r["id"])
        for (a, b), e in agg.items():
            best = min(e["conf"], key=lambda c: CONF_ORDER[c])
            edges[(a, b)] = {"data": {"id": f"e:{a}->{b}", "source": f"file:{a}", "target": f"file:{b}",
                                      "label": "", "count": e["count"], "kinds": dict(e["kinds"]), "confidence": best,
                                      "kind": e["kinds"].most_common(1)[0][0], "relation_ids": e["ids"], "aggregate": True}}
        if include_external:
            ext = Counter()
            for r in rels:
                if r["src_path"] in selected and not r["dst_path"] and r["kind"] in ("imports", "reexports") and r["scope"] == "external":
                    ext[(r["src_path"], r["target_text"].split("/")[0].split(".")[0])] += 1
            for (src, pkgname), n in ext.items():
                add_node(f"ext:{pkgname}", pkgname, "external", color="#9AA0B5", size=20)
                edges[(src, "ext:" + pkgname)] = {"data": {"id": f"e:{src}->ext:{pkgname}", "source": f"file:{src}",
                                                           "target": f"ext:{pkgname}", "count": n, "confidence": "verified",
                                                           "kind": "imports", "external": True}}
        return {"elements": list(nodes.values()) + list(edges.values()), "notes": notes, "level": level,
                "total_nodes": len(nodes)}

    # symbol level
    syms = {(s["file__path"], s["qualname"]): s for s in Symbol.objects.filter(
        scan=scan, kind__in=["class", "function", "method", "component", "interface"]).values(
        "id", "file__path", "qualname", "name", "kind", "line", "metrics", "file__language")}
    if lang:
        syms = {k: v for k, v in syms.items() if v["file__language"] == lang}
    srels = [r for r in rels if r["dst_symbol"] and r["kind"] in ("calls", "inherits", "implements", "routes_to", "db_relation")]
    adj = defaultdict(set)
    for r in srels:
        a = f"{r['src_path']}::{r['src_symbol'] or '<module>'}"
        b = f"{r['dst_path']}::{r['dst_symbol']}"
        adj[a].add(b); adj[b].add(a)
    if focus:
        selected = _neighbourhood(focus, adj, hops)
    else:
        deg = Counter()
        for k, v in adj.items():
            deg[k] = len(v)
        selected = {k for k, _ in deg.most_common(limit)}
        if len(adj) > limit:
            notes.append(f"Showing the {limit} most connected symbols of {len(adj)}. Focus a symbol to explore its neighbourhood.")
    for key in selected:
        path, qual = key.split("::", 1)
        s = syms.get((path, qual))
        if s is None and qual != "<module>":
            continue
        if qual == "<module>":
            add_node(f"sym:{key}", f"{posixpath.basename(path)} (module)", "module", path=path, line=1, color="#9AA0B5", size=22)
        else:
            add_node(f"sym:{key}", qual, s["kind"], path=path, line=s["line"], symbol_id=s["id"],
                     color={"class": "#8E6CF5", "function": "#2EB88A", "method": "#4F9BFF", "component": "#F07A9B",
                            "interface": "#E8A23A"}.get(s["kind"], "#9AA0B5"),
                     complexity=(s["metrics"] or {}).get("complexity", 0), size=26 + min(30, (s["metrics"] or {}).get("complexity", 1) * 2),
                     focus=(key == focus))
    for r in srels:
        a = f"sym:{r['src_path']}::{r['src_symbol'] or '<module>'}"
        b = f"sym:{r['dst_path']}::{r['dst_symbol']}"
        if a in nodes and b in nodes and a != b:
            eid = f"e:{r['id']}"
            edges[eid] = {"data": {"id": eid, "source": a, "target": b, "kind": r["kind"], "confidence": r["confidence"],
                                   "relation_ids": [r["id"]], "label": ""}}
    return {"elements": list(nodes.values()) + list(edges.values()), "notes": notes, "level": "symbol",
            "total_nodes": len(nodes)}


def _neighbourhood(start, adj, hops):
    seen = {start}
    frontier = {start}
    for _ in range(max(0, hops)):
        nxt = set()
        for n in frontier:
            nxt |= adj.get(n, set())
        nxt -= seen
        seen |= nxt
        frontier = nxt
    return seen


# --------------------------------------------------------------------------- impact
def impact(scan: Scan, target_path: str, target_symbol: str | None, max_depth: int = 6):
    rels = relation_dicts(scan)
    tf = {target_path} if not target_symbol else set()
    ts = {(target_path, target_symbol)} if target_symbol else set()
    res = G.impact(tf, ts, rels, max_depth=max_depth)
    fm = files_meta(scan)
    affected_files = set()
    rows = []
    for a in res["affected"]:
        kind, path, qual = a["node"]
        affected_files.add(path)
        rel = a["relation"]
        rows.append({"path": path, "symbol": qual, "depth": a["depth"],
                     "via": [(n[1], n[2]) for n in a["path"]],
                     "relation": {"id": rel["id"], "kind": rel["kind"], "confidence": rel["confidence"], "line": rel["line"],
                                  "evidence": rel["evidence"], "reason": rel["reason"], "src_path": rel["src_path"]} if rel else None})
    affected_files.discard(target_path)
    total_files = sum(1 for f in fm.values() if f["status"] in ("parsed", "partial"))
    direct = sorted({r["path"] for r in rows if r["depth"] == 1 and r["path"] != target_path})
    indirect = sorted(affected_files - set(direct))
    confs = Counter(r["relation"]["confidence"] for r in rows if r["relation"])
    # unknowns: unresolved relations whose text mentions the target name, and dynamic constructs in the project
    name = (target_symbol or posixpath.splitext(posixpath.basename(target_path))[0]).split(".")[-1]
    unknown = [r for r in rels if r["confidence"] == "unresolved" and name and name in (r["target_text"] or "")]
    dynamic = [l for l in scan.limitations if l.get("code") in ("dynamic-import", "reflection", "eval", "dynamic-urls")]
    cyc_files = {p for c in scan.cycles for p in c}
    entry_paths = {e["path"] for e in scan.discovery.get("entry_points", [])}
    affected_syms = {(r["path"], r["symbol"]) for r in rows if r["symbol"]}
    route_hits = []
    for rt in scan.routes:
        vp, vs = rt.get("view_path"), rt.get("view_symbol") or ""
        if not vp:
            continue
        hit_target = vp == target_path and (not target_symbol or vs == target_symbol or vs.startswith(target_symbol + ".")
                                            or target_symbol.startswith(vs + "."))
        if hit_target or (vp, vs) in affected_syms:
            route_hits.append(rt)
    reasons = []
    share = len(affected_files) / total_files if total_files else 0
    level = "low"
    reasons.append(f"{len(direct)} file(s) depend on it directly and {len(indirect)} more indirectly (up to {max_depth} hops).")
    if len(affected_files) >= 3:
        level = "moderate"
    if route_hits:
        level = max(level, "moderate", key=_lvl)
        reasons.append(f"{len(route_hits)} HTTP route(s) reach affected code.")
    if len(affected_files) > 10 or (affected_files & entry_paths):
        level = max(level, "high", key=_lvl)
        if affected_files & entry_paths:
            reasons.append("an entry point is among the affected files.")
    if target_path in cyc_files:
        level = max(level, "high", key=_lvl)
        reasons.append("the target is part of a dependency cycle, so changes can propagate back to it.")
    if share > 0.25 and len(affected_files) > 10:
        level = "critical"
        reasons.append(f"{share:.0%} of analyzed files are affected.")
    if confs.get("high") or confs.get("low"):
        reasons.append(f"{confs.get('high', 0) + confs.get('low', 0)} supporting relation(s) are inferred (high/low confidence), not verified.")
    if unknown:
        reasons.append(f"{len(unknown)} unresolved reference(s) mention '{name}' and might also depend on it.")
    if dynamic:
        reasons.append(f"the project has {len(dynamic)} dynamic construct(s) (dynamic imports, reflection, eval) that static analysis cannot follow.")
    return {"rows": rows, "direct": direct, "indirect": indirect, "level": level, "reasons": reasons,
            "unknown": unknown[:50], "dynamic": dynamic[:50], "routes": route_hits, "confidences": dict(confs),
            "total_files": total_files, "affected_count": len(affected_files)}


def _lvl(x):
    return ["low", "moderate", "high", "critical"].index(x)


# --------------------------------------------------------------------------- compare
def compare(a: Scan, b: Scan):
    """Compare scan a (older) to scan b (newer) using content hashes and symbol structural hashes."""
    fa = {f["path"]: f for f in FileRecord.objects.filter(scan=a).values("path", "sha256", "language", "loc")}
    fb = {f["path"]: f for f in FileRecord.objects.filter(scan=b).values("path", "sha256", "language", "loc")}
    added = sorted(set(fb) - set(fa))
    removed = sorted(set(fa) - set(fb))
    changed = sorted(p for p in set(fa) & set(fb) if fa[p]["sha256"] != fb[p]["sha256"])
    sa = {(s["file__path"], s["qualname"]): s for s in Symbol.objects.filter(scan=a).exclude(kind="variable").values(
        "file__path", "qualname", "kind", "body_hash", "line")}
    sb = {(s["file__path"], s["qualname"]): s for s in Symbol.objects.filter(scan=b).exclude(kind="variable").values(
        "file__path", "qualname", "kind", "body_hash", "line")}
    sym_added = sorted(k for k in set(sb) - set(sa))
    sym_removed = sorted(k for k in set(sa) - set(sb))
    sym_modified = sorted(k for k in set(sa) & set(sb) if sa[k]["body_hash"] and sa[k]["body_hash"] != sb[k]["body_hash"])

    def rel_keys(scan):
        out = set()
        for r in relation_dicts(scan):
            if r["dst_path"] and r["confidence"] != "unresolved":
                out.add((r["kind"], r["src_path"], r["src_symbol"] or "", r["dst_path"], r["dst_symbol"] or ""))
        return out
    ra, rb = rel_keys(a), rel_keys(b)
    cyc_a = {tuple(sorted(set(c))) for c in a.cycles}
    cyc_b = {tuple(sorted(set(c))) for c in b.cycles}

    def pkg_edges(keys):
        return {(G.group_of(k[1], 1), G.group_of(k[3], 1)) for k in keys if k[0] in ("imports", "reexports")
                and G.group_of(k[1], 1) != G.group_of(k[3], 1)}
    return {
        "files": {"added": added, "removed": removed, "changed": changed},
        "symbols": {"added": [{"path": p, "qualname": q, "kind": sb[(p, q)]["kind"]} for p, q in sym_added],
                    "removed": [{"path": p, "qualname": q, "kind": sa[(p, q)]["kind"]} for p, q in sym_removed],
                    "modified": [{"path": p, "qualname": q, "kind": sb[(p, q)]["kind"]} for p, q in sym_modified]},
        "relations": {"added": sorted(rb - ra), "removed": sorted(ra - rb)},
        "cycles": {"new": sorted(cyc_b - cyc_a), "resolved": sorted(cyc_a - cyc_b)},
        "package_edges": {"added": sorted(pkg_edges(rb) - pkg_edges(ra)), "removed": sorted(pkg_edges(ra) - pkg_edges(rb))},
        "method": "files: SHA-256 content hash; symbols: structural hash (Python AST without positions, JS/TS whitespace-normalised source); "
                  "relations: (kind, source, target) identity. A modified symbol means its body changed, not that its behaviour changed.",
    }


# --------------------------------------------------------------------------- hotspots
def hotspots(scan: Scan):
    hist = (scan.git or {}).get("history") or {}
    if not hist.get("available"):
        return {"available": False, "reason": hist.get("reason") or (scan.git or {}).get("status", {}).get("reason", "no Git data")}
    fm = files_meta(scan)
    rows = []
    for f in hist["files"]:
        meta = fm.get(f["path"])
        if not meta:
            continue
        m = meta.get("metrics") or {}
        rows.append({**f, "language": meta["language"], "loc": meta["loc"], "max_complexity": m.get("max_complexity", 0),
                     "fan_in": m.get("fan_in", 0), "score": f["commits"] * max(1, m.get("max_complexity", 0))})
    rows.sort(key=lambda r: -r["score"])
    co = [c for c in hist.get("co_changes", []) if c["a"] in fm and c["b"] in fm]
    return {"available": True, "rows": rows[:200], "co_changes": co[:100], "commits": hist["commits_analyzed"],
            "max_commits": hist["max_commits"], "first_ts": hist.get("first_ts"), "last_ts": hist.get("last_ts")}
