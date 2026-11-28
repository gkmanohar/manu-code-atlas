"""Exports (JSON, CSV, GraphML) and living documentation (Markdown, HTML with an inline SVG diagram)."""
from __future__ import annotations

import csv
import html
import io
import json
import math
import posixpath
from collections import Counter, defaultdict
from xml.sax.saxutils import escape as xesc

import markdown as md
from django.conf import settings
from django.utils import timezone

from engine import graph as G

from .models import Artifact, FileRecord, Scan, Symbol
from .services import relation_dicts


def _out_dir(scan: Scan):
    d = settings.DATA_DIR / "exports" / f"project{scan.project_id}" / f"scan{scan.number}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save(scan, kind, filename, data: bytes):
    path = _out_dir(scan) / filename
    path.write_bytes(data)
    Artifact.objects.filter(scan=scan, kind=kind).delete()
    return Artifact.objects.create(scan=scan, kind=kind, filename=filename, path=str(path), size=len(data))


def export_json(scan: Scan) -> bytes:
    files = list(FileRecord.objects.filter(scan=scan).values("path", "language", "size", "sha256", "loc", "sloc", "status", "reason", "metrics"))
    syms = list(Symbol.objects.filter(scan=scan).values("file__path", "kind", "name", "qualname", "line", "end_line",
                                                         "exported", "decorators", "bases", "metrics"))
    doc = {"tool": "MANU Code Atlas", "project": scan.project.name, "scan": scan.number, "analyzer_version": scan.analyzer_version,
           "generated_at": timezone.now().isoformat(), "coverage": scan.coverage, "stats": scan.stats,
           "discovery": scan.discovery, "files": files, "symbols": syms, "relations": relation_dicts(scan),
           "cycles": scan.cycles, "routes": scan.routes, "db_models": scan.db_models, "dead_code_candidates": scan.dead_code,
           "duplicates": scan.duplicates, "limitations": scan.limitations}
    return json.dumps(doc, indent=1, default=str).encode()


def export_csv(scan: Scan) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["kind", "confidence", "scope", "src_path", "line", "src_symbol", "dst_path", "dst_line", "dst_symbol",
            "target_text", "method", "reason", "evidence"]
    w.writerow(cols)
    for r in relation_dicts(scan):
        w.writerow([_csv_safe(r.get(c)) for c in cols])
    return buf.getvalue().encode()


def _csv_safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s   # spreadsheet formula injection guard


def export_graphml(scan: Scan) -> bytes:
    fm = FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values("path", "language", "loc")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '<key id="lang" for="node" attr.name="language" attr.type="string"/>',
           '<key id="loc" for="node" attr.name="loc" attr.type="int"/>',
           '<key id="kind" for="edge" attr.name="kind" attr.type="string"/>',
           '<key id="conf" for="edge" attr.name="confidence" attr.type="string"/>',
           '<graph id="files" edgedefault="directed">']
    paths = set()
    for f in fm:
        paths.add(f["path"])
        out.append(f'<node id="{xesc(f["path"], {chr(34): "&quot;"})}"><data key="lang">{f["language"]}</data><data key="loc">{f["loc"]}</data></node>')
    seen = set()
    for r in relation_dicts(scan):
        if r["dst_path"] in paths and r["src_path"] in paths and r["src_path"] != r["dst_path"]:
            k = (r["src_path"], r["dst_path"], r["kind"])
            if k in seen:
                continue
            seen.add(k)
            q = {chr(34): "&quot;"}
            out.append(f'<edge source="{xesc(r["src_path"], q)}" target="{xesc(r["dst_path"], q)}"><data key="kind">{r["kind"]}</data>'
                       f'<data key="conf">{r["confidence"]}</data></edge>')
    out.append("</graph></graphml>")
    return "\n".join(out).encode()


# --------------------------------------------------------------------------- documentation
def package_svg(scan: Scan, depth: int = 1, width: int = 900) -> str:
    """Layered SVG of package dependencies (cycles collapsed for layering). Generated from relations only."""
    rels = relation_dicts(scan, kinds=["imports", "reexports"])
    groups = Counter()
    for f in FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values_list("path", flat=True):
        groups[G.group_of(f, depth)] += 1
    edges = Counter()
    for r in rels:
        if r["dst_path"] and r["confidence"] != "unresolved":
            a, b = G.group_of(r["src_path"], depth), G.group_of(r["dst_path"], depth)
            if a != b and a in groups and b in groups:
                edges[(a, b)] += 1
    if not groups:
        return "<p>No analyzed source files.</p>"
    adj = defaultdict(set)
    for a, b in edges:
        adj[a].add(b)
    comps = G.tarjan_scc(list(groups), adj)
    comp_of = {n: n for n in groups}
    for c in comps:
        for n in c:
            comp_of[n] = c[0]
    # longest-path layering on the condensed DAG (dependencies below dependents)
    cadj = defaultdict(set)
    for a, b in edges:
        if comp_of[a] != comp_of[b]:
            cadj[comp_of[a]].add(comp_of[b])
    layer = {}

    def depth_of(n, stack=()):
        if n in layer:
            return layer[n]
        if n in stack:
            return 0
        layer[n] = 1 + max((depth_of(m, stack + (n,)) for m in cadj.get(n, ())), default=-1)
        return layer[n]
    for n in set(comp_of.values()):
        depth_of(n)
    rows = defaultdict(list)
    for g in groups:
        rows[layer[comp_of[g]]].append(g)
    maxl = max(rows) if rows else 0
    bw, bh, vgap = 150, 40, 70
    pos = {}
    height = (maxl + 1) * (bh + vgap) + 40
    for l, items in rows.items():
        items.sort()
        y = 20 + (maxl - l) * (bh + vgap)
        step = width / (len(items) + 1)
        for i, g in enumerate(items):
            pos[g] = (step * (i + 1) - bw / 2, y)
    cyc = {n for c in comps for n in c}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" role="img" '
             f'aria-label="Package dependency diagram" font-family="Inter, Arial, sans-serif">',
             '<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
             '<path d="M0,0 L10,5 L0,10 z" fill="#8b949e"/></marker></defs>']
    for (a, b), n in edges.items():
        x1, y1 = pos[a][0] + bw / 2, pos[a][1] + bh / 2
        x2, y2 = pos[b][0] + bw / 2, pos[b][1] + bh / 2
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy) or 1
        sx, sy = x1 + dx / dist * 24, y1 + dy / dist * 22
        ex, ey = x2 - dx / dist * 26, y2 - dy / dist * 22
        color = "#d29922" if comp_of[a] == comp_of[b] else "#8b949e"
        parts.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="{color}" stroke-width="{min(4, 1 + n / 4):.1f}" marker-end="url(#ar)"/>')
    for g, (x, y) in pos.items():
        stroke = "#d29922" if g in cyc else "#30363d"
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw}" height="{bh}" rx="6" fill="#161b22" stroke="{stroke}" stroke-width="1.5"/>')
        parts.append(f'<text x="{x + bw / 2:.1f}" y="{y + 18:.1f}" text-anchor="middle" font-size="12" fill="#e6edf3">{html.escape(g[:22])}</text>')
        parts.append(f'<text x="{x + bw / 2:.1f}" y="{y + 32:.1f}" text-anchor="middle" font-size="10" fill="#8b949e">{groups[g]} files</text>')
    parts.append("</svg>")
    return "".join(parts)


def build_markdown(scan: Scan) -> str:
    p = scan.project
    st, cov, disc = scan.stats, scan.coverage, scan.discovery
    L = []
    a = L.append
    a(f"# {p.name} — Architecture documentation")
    a("")
    a(f"Generated by MANU Code Atlas from scan #{scan.number} ({scan.finished_at:%Y-%m-%d %H:%M} UTC), analyzer {scan.analyzer_version}.")
    a("Every statement below is derived from static analysis of the source files. Sections note what could not be established.")
    a("")
    a("## Overview")
    a("")
    a(f"- **Project type (detected):** {st.get('project_type')}")
    a(f"- **Frameworks (from manifests and files):** {', '.join(disc.get('frameworks', [])) or 'none detected'}")
    a(f"- **Files:** {cov.get('files_discovered')} discovered, {cov.get('files_parsed')} parsed, "
      f"{cov.get('files_partially_parsed')} partially parsed, {cov.get('files_failed')} failed, "
      f"{cov.get('files_unsupported_language')} in languages without an analyzer")
    a(f"- **Symbols:** {st.get('classes')} classes, {st.get('functions')} functions, {st.get('methods')} methods, "
      f"{st.get('components')} components, {st.get('interfaces')} interfaces")
    a(f"- **Lines of code (all text files):** {st.get('total_loc')}")
    a(f"- **Dependency cycles (file level):** {st.get('cycles')}")
    a("")
    a("## Languages")
    a("")
    a("| Language | Files | Lines |")
    a("|---|---:|---:|")
    for lang, n in sorted(st.get("languages", {}).items(), key=lambda kv: -kv[1]):
        a(f"| {lang} | {n} | {st.get('loc_by_language', {}).get(lang, 0)} |")
    a("")
    a("## Entry points")
    a("")
    for e in disc.get("entry_points", []) or [{"path": "none detected", "kind": "", "detail": ""}]:
        a(f"- `{e['path']}` — {e['kind']} {e.get('detail') or ''}")
    a("")
    a("## Folder structure")
    a("")
    groups = Counter(G.group_of(f, 1) for f in FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values_list("path", flat=True))
    roles = disc.get("directory_roles", {})
    a("| Directory | Analyzed files | Role (by naming convention) |")
    a("|---|---:|---|")
    for g, n in sorted(groups.items()):
        a(f"| `{g}` | {n} | {roles.get(g, '')} |")
    a("")
    a("## Dependency architecture")
    a("")
    a("Package-level dependencies (top-level directories). Arrows point from the dependent to its dependency. "
      "Only resolved relations are included.")
    a("")
    a("<!-- diagram -->")
    a("")
    rels = relation_dicts(scan)
    pk = Counter()
    for r in rels:
        if r["kind"] in ("imports", "reexports") and r["dst_path"]:
            x, y = G.group_of(r["src_path"], 1), G.group_of(r["dst_path"], 1)
            if x != y:
                pk[(x, y)] += 1
    if pk:
        a("| From | To | Import relations |")
        a("|---|---|---:|")
        for (x, y), n in sorted(pk.items(), key=lambda kv: -kv[1]):
            a(f"| `{x}` | `{y}` | {n} |")
    else:
        a("No cross-directory import relations were resolved.")
    a("")
    if scan.cycles:
        a("### Dependency cycles")
        a("")
        for c in scan.cycles:
            a("- " + " → ".join(f"`{x}`" for x in c))
        a("")
    a("## Main modules")
    a("")
    files = FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).order_by("-metrics__fan_in")
    top = sorted(files, key=lambda f: -((f.metrics or {}).get("fan_in", 0)))[:15]
    a("Most depended-upon files (by number of files importing them):")
    a("")
    a("| File | Imported by | Classes | Functions | Max complexity |")
    a("|---|---:|---:|---:|---:|")
    for f in top:
        m = f.metrics or {}
        a(f"| `{f.path}` | {m.get('fan_in', 0)} | {m.get('classes', 0)} | {m.get('functions', 0)} | {m.get('max_complexity', 0)} |")
    a("")
    a("## Class relationships")
    a("")
    inh = [r for r in rels if r["kind"] in ("inherits", "implements")]
    if inh:
        a("| Class | Relationship | Target | Confidence |")
        a("|---|---|---|---|")
        for r in inh[:200]:
            tgt = f"`{r['dst_symbol']}` ({r['dst_path']})" if r["dst_symbol"] else f"`{r['target_text']}` ({r['scope']})"
            a(f"| `{r['src_symbol']}` ({r['src_path']}) | {r['kind']} | {tgt} | {r['confidence']} |")
    else:
        a("No inheritance relations found.")
    a("")
    a("## Function relationships")
    a("")
    calls = [r for r in rels if r["kind"] == "calls" and r["dst_symbol"] and r["src_path"] != r["dst_path"]]
    a(f"{len([r for r in rels if r['kind'] == 'calls' and r['dst_symbol']])} call relations were resolved "
      f"({len(calls)} across files). Cross-file calls (first 60):")
    a("")
    if calls:
        a("| Caller | Callee | Confidence |")
        a("|---|---|---|")
        for r in calls[:60]:
            a(f"| `{r['src_symbol'] or '<module>'}` ({r['src_path']}) | `{r['dst_symbol']}` ({r['dst_path']}) | {r['confidence']} |")
    a("")
    if scan.routes:
        a("## HTTP routes (Django)")
        a("")
        a("| Pattern | Name | View | Defined in | Confidence |")
        a("|---|---|---|---|---|")
        for r in scan.routes:
            a(f"| `{r['pattern']}` | {r.get('name') or ''} | `{r.get('view_symbol') or r.get('view')}` | {r['file']}:{r['line']} | {r['confidence']} |")
        a("")
    if scan.db_models:
        a("## Data models (from source)")
        a("")
        a("Derived from Django model classes in the source; not verified against a live database.")
        a("")
        for m in scan.db_models:
            a(f"### {m['name']} (`{m['path']}`)")
            a("")
            a(f"Table: `{m['table']}` — {m['table_source']}")
            a("")
            for f in m["fields"]:
                rel = f" → {f.get('target')} ({f['relation']})" if f.get("relation") else ""
                a(f"- `{f['name']}`: {f['type']}{rel}")
            a("")
    a("## Known limitations of this analysis")
    a("")
    a(f"- {cov.get('unresolved_relations')} relations are unresolved (listed in the application under each file).")
    a(f"- {cov.get('calls_with_unknown_receiver')} call sites target objects whose type cannot be determined statically.")
    a(f"- {cov.get('dynamic_constructs')} dynamic constructs (dynamic imports, reflection, eval, dynamic URL lists).")
    if cov.get("unsupported_languages"):
        a(f"- Files in {', '.join(cov['unsupported_languages'])} were inventoried but not analyzed.")
    a("- Static analysis does not observe runtime behaviour: dependency injection, plugin discovery, monkey-patching "
      "and framework auto-registration may create relationships that are not shown.")
    a("")
    return "\n".join(L)


DOC_CSS = """body{font:15px/1.6 Inter,Arial,sans-serif;max-width:1000px;margin:40px auto;padding:0 24px;color:#1f2328}
h1{font-size:28px}h2{margin-top:36px;border-bottom:1px solid #d0d7de;padding-bottom:6px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #d0d7de;padding:5px 8px;text-align:left}
th{background:#f6f8fa}code{font:12.5px 'JetBrains Mono',Consolas,monospace;background:#f6f8fa;padding:1px 4px;border-radius:4px}
.diagram{background:#0d1117;border-radius:8px;padding:12px;margin:12px 0}"""


def build_docs(scan: Scan):
    text = build_markdown(scan)
    md_bytes = text.replace("<!-- diagram -->", "_(diagram included in the HTML version)_").encode()
    body = md.markdown(text, extensions=["tables", "fenced_code"])
    body = body.replace("<!-- diagram -->", f'<div class="diagram">{package_svg(scan)}</div>')
    html_doc = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{html.escape(scan.project.name)} — "
                f"Architecture</title><style>{DOC_CSS}</style></head><body>{body}</body></html>")
    a1 = _save(scan, "docs-md", "ARCHITECTURE.md", md_bytes)
    a2 = _save(scan, "docs-html", "architecture.html", html_doc.encode())
    return [a1, a2]


def run_export_job(job):
    scan = Scan.objects.get(pk=job.params["scan_id"])
    what = job.params.get("what", "docs")
    if what == "docs":
        arts = build_docs(scan)
    elif what == "json":
        arts = [_save(scan, "json", f"atlas-scan{scan.number}.json", export_json(scan))]
    elif what == "csv":
        arts = [_save(scan, "csv", f"relations-scan{scan.number}.csv", export_csv(scan))]
    elif what == "graphml":
        arts = [_save(scan, "graphml", f"files-scan{scan.number}.graphml", export_graphml(scan))]
    else:
        raise ValueError("unknown export")
    return {"artifacts": [a.pk for a in arts]}
