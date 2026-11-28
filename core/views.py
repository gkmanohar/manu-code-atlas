"""HTTP views. Thin layer: parse input, call services/insights, render."""
from __future__ import annotations

import json
import posixpath
import shutil
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from . import worker
from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from engine import graph as G
from engine.discovery import DEFAULT_EXCLUDES
from engine.pipeline import LANGUAGE_CAPABILITIES

from . import exporters, insights, services
from .importer import ImportErrorUser, extract_zip, safe_join, validate_local_path
from .models import Artifact, Diagnostic, FileRecord, Job, Project, Relation, SavedLayout, Scan, Symbol


# --------------------------------------------------------------------------- helpers

def _int(request, key, default, lo=None, hi=None):
    """Read an integer from the query string; junk or missing values fall back to the default."""
    try:
        v = int(request.GET.get(key, default) or default)
    except (TypeError, ValueError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v

def _project(pid) -> Project:
    return get_object_or_404(Project, pk=pid)


def _scan(request, project: Project) -> Scan | None:
    n = request.GET.get("scan")
    qs = project.scans.filter(status="succeeded")
    if n and n.isdigit():
        return qs.filter(number=int(n)).first() or qs.first()
    return qs.first()


def _ctx(request, project, **kw):
    scan = kw.pop("scan", None) or _scan(request, project)
    return {"project": project, "scan": scan, "scans": project.scans.all()[:30],
            "active_job": services.active_job_for(project), **kw}


def _back(request, default, **kw):
    """Redirect to a same-site `next` path if given, else to a named URL."""
    nxt = request.POST.get("next", "")
    if nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(default, **kw)


def _need_scan(request, project, template, **kw):
    ctx = _ctx(request, project, **kw)
    if ctx["scan"] is None:
        return render(request, "core/no_scan.html", ctx), None
    return None, ctx


# --------------------------------------------------------------------------- projects
def landing(request):
    demo = Project.objects.filter(is_demo=True, scans__status="succeeded").order_by("pk").first()
    return render(request, "core/landing.html", {"demo_pid": demo.pk if demo else None,
                                                 "read_only": getattr(settings, "ATLAS_READ_ONLY", False)})


def home(request):
    if settings.ATLAS_READ_ONLY:
        return landing(request)
    projects = Project.objects.annotate(nscans=Count("scans")).order_by("workspace", "-updated_at")
    ws = defaultdict(list)
    for p in projects:
        ws[p.workspace].append(p)
    jobs = Job.objects.select_related("project")[:12]
    return render(request, "core/home.html", {"workspaces": dict(ws), "jobs": jobs, "default_excludes": DEFAULT_EXCLUDES})


@require_POST
def import_zip(request):
    f = request.FILES.get("archive")
    name = (request.POST.get("name") or "").strip()[:200]
    ws = (request.POST.get("workspace") or "Default").strip()[:120] or "Default"
    if not f:
        messages.error(request, "Choose a ZIP archive.")
        return redirect("home")
    if not f.name.lower().endswith(".zip"):
        messages.error(request, "Only .zip archives are supported.")
        return redirect("home")
    try:
        root, report = extract_zip(f, name)
    except ImportErrorUser as e:
        messages.error(request, str(e))
        return redirect("home")
    if not name:  # a ZIP that wraps one folder is named after that folder, not the archive file
        name = report.get("top_folder") or Path(f.name).stem
    p = Project.objects.create(name=name[:200], root_path=str(root), source_kind="zip", workspace=ws)
    services.start_scan(p)
    if report["skipped"]:
        messages.warning(request, f"{len(report['skipped'])} archive entries were skipped for safety (see Settings).")
    p.excludes = []
    p.save()
    request.session[f"zip_report_{p.pk}"] = report
    messages.success(request, f"Imported {report['extracted']} files. Scan queued.")
    return redirect("command_center", pid=p.pk)


@require_POST
def import_path(request):
    try:
        root = validate_local_path(request.POST.get("path", ""))
    except ImportErrorUser as e:
        messages.error(request, str(e))
        return redirect("home")
    name = (request.POST.get("name") or "").strip()[:200] or root.name
    ws = (request.POST.get("workspace") or "Default").strip()[:120] or "Default"
    p = Project.objects.create(name=name, root_path=str(root), source_kind="path", workspace=ws)
    services.start_scan(p)
    messages.success(request, f"Registered {root}. Scan queued. Files are read in place and never modified.")
    return redirect("command_center", pid=p.pk)


@require_POST
def start_scan(request, pid):
    p = _project(pid)
    if services.active_job_for(p):
        messages.info(request, "A scan is already queued or running.")
    elif not Path(p.root_path).is_dir():
        messages.error(request, "The project directory no longer exists.")
    else:
        services.start_scan(p)
        messages.success(request, "Rescan queued. Unchanged files are reused from the parse cache.")
    return _back(request, "command_center", pid=pid)


@require_POST
def cancel_job(request, jid):
    job = get_object_or_404(Job, pk=jid)
    Job.objects.filter(pk=jid, status__in=("queued", "running")).update(cancel_requested=True)
    messages.info(request, "Cancellation requested.")
    return _back(request, "home")


@require_POST
def retry_job(request, jid):
    job = get_object_or_404(Job, pk=jid, status__in=("failed", "cancelled"))
    if job.kind == "scan":
        services.start_scan(job.project)
    else:
        services.enqueue(job.kind, job.project, job.scan, **job.params)
    messages.success(request, "Job re-queued.")
    return _back(request, "home")


def project_settings(request, pid):
    p = _project(pid)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save":
            p.name = (request.POST.get("name") or p.name).strip()[:200]
            p.workspace = (request.POST.get("workspace") or "Default").strip()[:120]
            raw = request.POST.get("excludes", "")
            ex = [x.strip() for x in raw.replace(",", "\n").splitlines() if x.strip()]
            p.excludes = ex if ex != DEFAULT_EXCLUDES else []
            p.save()
            messages.success(request, "Settings saved. Rescan to apply exclusion changes.")
        elif action == "delete":
            if p.source_kind == "zip":
                root = Path(p.root_path).resolve()
                store = (settings.DATA_DIR / "projects").resolve()
                if store in root.parents:
                    shutil.rmtree(root.parent, ignore_errors=True)
            p.delete()
            messages.success(request, "Project removed from Atlas. Local directories registered by path were not touched.")
            return redirect("home")
        return redirect("project_settings", pid=pid)
    ctx = _ctx(request, p, excludes="\n".join(p.excludes or DEFAULT_EXCLUDES), zip_report=request.session.get(f"zip_report_{p.pk}"))
    return render(request, "core/settings.html", ctx)


# --------------------------------------------------------------------------- command center & universe
SHORT_KIND = {"references": "refs", "db_relation": "db", "routes_to": "routes", "reexports": "re-exp", "implements": "impl"}
LANG_NAME = {"python": "Python", "typescript": "TypeScript", "javascript": "JavaScript"}
LANG_SHORT = {"python": "Py", "typescript": "TS", "javascript": "JS"}


def command_center(request, pid):
    p = _project(pid)
    ctx = _ctx(request, p)
    scan = ctx["scan"]
    if scan:
        top_complex = Symbol.objects.filter(scan=scan, kind__in=["function", "method", "component"]).order_by("-metrics__complexity")[:8]
        hubs = sorted(FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")),
                      key=lambda f: -((f.metrics or {}).get("fan_in", 0)))[:8]
        st, cov = scan.stats or {}, scan.coverage or {}
        conf = st.get("relations_by_confidence", {}) or {}
        total_rel = sum(conf.values())
        kinds = sorted((st.get("relations_by_kind") or {}).items(), key=lambda kv: -kv[1])[:6]
        kmax = max([n for _, n in kinds] or [1])
        langs = sorted((st.get("source_languages") or {}).items(), key=lambda kv: -kv[1])
        nsrc = sum(n for _, n in langs)
        parsed, partial, failed = cov.get("files_parsed", 0), cov.get("files_partially_parsed", 0), cov.get("files_failed", 0)
        nparse = parsed + partial + failed
        problem_files = FileRecord.objects.filter(scan=scan, status__in=("partial", "failed")).order_by("status", "path")[:2]
        ctx["cc"] = {
            "total_rel": total_rel, "verified": conf.get("verified", 0), "high": conf.get("high", 0),
            "low": conf.get("low", 0), "unresolved": conf.get("unresolved", 0),
            "verified_pct": round(100 * conf.get("verified", 0) / total_rel) if total_rel else 0,
            "kinds": [{"kind": SHORT_KIND.get(k, k), "n": n, "h": max(7, round(100 * n / kmax)), "top": i == 0} for i, (k, n) in enumerate(kinds)],
            "langs": [(LANG_NAME.get(l, l.capitalize()), n) for l, n in langs[:3]], "lang_top": LANG_NAME.get(langs[0][0], langs[0][0]) if langs else "", "lang_n": langs[0][1] if langs else 0, "nsrc": nsrc,
            "lang_pct": round(100 * langs[0][1] / nsrc) if nsrc else 0,
            "parsed": parsed, "partial": partial, "failed": failed,
            "parse_pct": round(100 * parsed / nparse) if nparse else 0, "problem_files": problem_files,
            "parse_pct1": f"{100 * parsed / nparse:.1f}" if nparse else "0.0",
            "langs_full": [{"key": l, "name": LANG_NAME.get(l, l.capitalize()), "short": LANG_SHORT.get(l, l[:2].capitalize()), "n": n,
                            "pct": round(100 * n / nsrc) if nsrc else 0} for l, n in langs[:4]],
        }
        vp = ctx["cc"]["verified_pct"]
        ctx["cc"].update(dial_len=round(0.75 * vp, 2), dial_deg=round(135 + 2.7 * vp, 1),
                         ticks=[{"d": d, "on": d <= 135 + 2.7 * vp} for d in range(135, 406, 9)])
        ctx.update(top_complex=top_complex, hubs=hubs,
                   lang_json=scan.stats.get("source_languages", {}),
                   conf_json=scan.stats.get("relations_by_confidence", {}),
                   recent_scans=p.scans.all()[:6], diag_errors=Diagnostic.objects.filter(scan=scan, severity="error").count())
    return render(request, "core/command_center.html", ctx)


def universe(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/universe.html")
    if resp:
        return resp
    scan = ctx["scan"]
    depth = _int(request, "depth", 1, 1, 4)
    files = list(FileRecord.objects.filter(scan=scan).values("path", "language", "loc", "status"))
    tree = defaultdict(lambda: {"files": 0, "loc": 0, "langs": Counter(), "analyzed": 0})
    for f in files:
        g = G.group_of(f["path"], depth)
        tree[g]["files"] += 1; tree[g]["loc"] += f["loc"] or 0; tree[g]["langs"][f["language"]] += 1
        tree[g]["analyzed"] += f["status"] in ("parsed", "partial")
    groups = sorted(({"name": k, **v, "langs": v["langs"].most_common(4)} for k, v in tree.items()), key=lambda g: -g["loc"])
    ctx.update(groups=groups, depth=depth, entry_points=scan.discovery.get("entry_points", []),
               roles=scan.discovery.get("directory_roles", {}))
    return render(request, "core/universe.html", ctx)


# --------------------------------------------------------------------------- code map / architecture
def code_map(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/code_map.html")
    if resp:
        return resp
    ctx["layouts"] = p.layouts.filter(view="map")
    ctx["languages"] = sorted(ctx["scan"].stats.get("source_languages", {}).keys())
    return render(request, "core/code_map.html", ctx)


def architecture(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/architecture.html")
    if resp:
        return resp
    ctx["layouts"] = p.layouts.filter(view="architecture")
    ctx["languages"] = sorted(ctx["scan"].stats.get("source_languages", {}).keys())
    return render(request, "core/architecture.html", ctx)


@require_GET
def api_graph(request, pid):
    p = _project(pid)
    scan = _scan(request, p)
    if not scan:
        return JsonResponse({"error": "no scan"}, status=404)
    kinds = [k for k in request.GET.get("kinds", "").split(",") if k] or None
    data = insights.build_graph(scan, level=request.GET.get("level", "package"),
                                depth=_int(request, "depth", 1, 1, 4),
                                kinds=kinds, min_conf=request.GET.get("conf", "low"), lang=request.GET.get("lang", ""),
                                focus=request.GET.get("focus", ""), hops=_int(request, "hops", 1, 1, 4),
                                include_external=request.GET.get("external") == "1",
                                limit=_int(request, "limit", insights.MAX_NODES, 20, 800),
                                prefix=request.GET.get("prefix", ""))
    if _int(request, "compare", 0):
        other = p.scans.filter(status="succeeded", number=_int(request, "compare", 0)).first()
        if other:
            od = insights.build_graph(other, level=request.GET.get("level", "package"),
                                      depth=_int(request, "depth", 1, 1, 4), kinds=kinds,
                                      min_conf=request.GET.get("conf", "low"), lang=request.GET.get("lang", ""),
                                      focus=request.GET.get("focus", ""), hops=_int(request, "hops", 1, 1, 4))
            old_ids = {e["data"]["id"] for e in od["elements"]}
            new_ids = {e["data"]["id"] for e in data["elements"]}
            for e in data["elements"]:
                e["data"]["diff"] = "added" if e["data"]["id"] not in old_ids else "same"
            for e in od["elements"]:
                if e["data"]["id"] not in new_ids:
                    if "source" in e["data"] and not ({e["data"]["source"], e["data"]["target"]} <= (new_ids | old_ids)):
                        continue
                    e["data"]["diff"] = "removed"
                    data["elements"].append(e)
            data["notes"].append(f"Compared with scan #{other.number}: green = added, red dashed = removed.")
    return JsonResponse(data)


@require_GET
def api_relations(request, pid):
    p = _project(pid)
    scan = _scan(request, p)
    ids = [int(x) for x in request.GET.get("ids", "").split(",") if x.isdigit()][:200]
    rows = Relation.objects.filter(scan=scan, id__in=ids).select_related("src_file", "dst_file", "src_symbol", "dst_symbol")
    return JsonResponse({"relations": [_rel_json(r) for r in rows]})


def _rel_json(r: Relation):
    return {"id": r.id, "kind": r.kind, "confidence": r.confidence, "scope": r.scope, "method": r.method, "reason": r.reason,
            "evidence": r.evidence, "line": r.line, "src_path": r.src_file.path, "src_file_id": r.src_file_id,
            "src_symbol": r.src_symbol.qualname if r.src_symbol else None,
            "dst_path": r.dst_file.path if r.dst_file else None, "dst_file_id": r.dst_file_id,
            "dst_symbol": r.dst_symbol.qualname if r.dst_symbol else None, "dst_line": r.dst_line,
            "target_text": r.target_text}


@require_GET
def api_node(request, pid):
    """Inspector data for a file or symbol node."""
    p = _project(pid)
    scan = _scan(request, p)
    path = request.GET.get("path", "")
    qual = request.GET.get("symbol") or None
    f = FileRecord.objects.filter(scan=scan, path=path).first()
    if not f:
        raise Http404
    if qual:
        s = Symbol.objects.filter(scan=scan, file=f, qualname=qual).first()
        out_q = Relation.objects.filter(scan=scan, src_symbol=s) if s else Relation.objects.none()
        in_q = Relation.objects.filter(scan=scan, dst_symbol=s) if s else Relation.objects.none()
        info = {"type": "symbol", "path": path, "file_id": f.id, "symbol": qual, "kind": s.kind if s else "module",
                "line": s.line if s else 1, "end_line": s.end_line if s else 1, "metrics": s.metrics if s else {},
                "decorators": s.decorators if s else [], "bases": s.bases if s else []}
    else:
        out_q = Relation.objects.filter(scan=scan, src_file=f)
        in_q = Relation.objects.filter(scan=scan, dst_file=f).exclude(src_file=f)
        info = {"type": "file", "path": path, "file_id": f.id, "language": f.language, "loc": f.loc, "sloc": f.sloc,
                "status": f.status, "metrics": f.metrics,
                "symbols": list(Symbol.objects.filter(file=f).exclude(kind="variable").values("qualname", "kind", "line")[:80])}
    rel = lambda qs: [_rel_json(r) for r in qs.select_related("src_file", "dst_file", "src_symbol", "dst_symbol")[:150]]
    info["outgoing"] = rel(out_q)
    info["incoming"] = rel(in_q)
    info["counts"] = {"outgoing": out_q.count(), "incoming": in_q.count()}
    return JsonResponse(info)


@require_POST
def api_layouts(request, pid):
    p = _project(pid)
    try:
        body = json.loads(request.body.decode() or "{}")
    except ValueError:
        return HttpResponseBadRequest("invalid JSON")
    name = str(body.get("name", ""))[:120].strip() or "Untitled"
    view = body.get("view") if body.get("view") in ("map", "architecture") else "map"
    pos = {str(k)[:600]: {"x": float(v.get("x", 0)), "y": float(v.get("y", 0))} for k, v in (body.get("positions") or {}).items()
           if isinstance(v, dict)}
    labels = {str(k)[:600]: str(v)[:120] for k, v in (body.get("labels") or {}).items()}
    params = {k: str(v)[:200] for k, v in (body.get("params") or {}).items()}
    lay = SavedLayout.objects.create(project=p, name=name, view=view, params=params, positions=pos, labels=labels)
    return JsonResponse({"id": lay.id, "name": lay.name})


@require_GET
def api_layout(request, pid, lid):
    lay = get_object_or_404(SavedLayout, pk=lid, project_id=pid)
    return JsonResponse({"id": lay.id, "name": lay.name, "params": lay.params, "positions": lay.positions, "labels": lay.labels})


@require_POST
def delete_layout(request, pid, lid):
    get_object_or_404(SavedLayout, pk=lid, project_id=pid).delete()
    return _back(request, "code_map", pid=pid)


# --------------------------------------------------------------------------- explorer & symbols
def explorer(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/explorer.html")
    if resp:
        return resp
    scan = ctx["scan"]
    files = list(FileRecord.objects.filter(scan=scan).values("id", "path", "language", "status", "loc"))
    tree = _tree(files)
    path = request.GET.get("file")
    current = None
    if path:
        current = FileRecord.objects.filter(scan=scan, path=path).first()
    elif scan.discovery.get("entry_points"):
        current = FileRecord.objects.filter(scan=scan, path=scan.discovery["entry_points"][0]["path"]).first()
    ctx.update(tree=tree, current=current, line=request.GET.get("line", ""), nfiles=len(files))
    if current:
        ctx["outline"] = Symbol.objects.filter(file=current).exclude(kind="variable")
        ctx["imports"] = Relation.objects.filter(scan=scan, src_file=current, kind__in=("imports", "reexports")).select_related("dst_file")
        ctx["imported_by"] = Relation.objects.filter(scan=scan, dst_file=current, kind__in=("imports", "reexports")).exclude(src_file=current).select_related("src_file")
        ctx["diagnostics"] = Diagnostic.objects.filter(file=current)
    return render(request, "core/explorer.html", ctx)


def _tree(files):
    root = {"dirs": {}, "files": []}
    for f in files:
        parts = f["path"].split("/")
        node = root
        for d in parts[:-1]:
            node = node["dirs"].setdefault(d, {"dirs": {}, "files": []})
        node["files"].append({**f, "name": parts[-1]})

    def flatten(node, prefix="", depth=0):
        out = []
        for name in sorted(node["dirs"]):
            out.append({"type": "dir", "name": name, "path": prefix + name, "depth": depth})
            out += flatten(node["dirs"][name], prefix + name + "/", depth + 1)
        for f in sorted(node["files"], key=lambda x: x["name"]):
            out.append({"type": "file", "depth": depth, **f})
        return out
    return flatten(root)


@require_GET
def api_source(request, pid):
    p = _project(pid)
    scan = _scan(request, p)
    f = get_object_or_404(FileRecord, scan=scan, pk=_int(request, "id", 0))
    try:
        full = safe_join(p.root_path, f.path)
        data = full.read_bytes()
    except (PermissionError, OSError):
        return JsonResponse({"error": "file not readable (moved, deleted or outside the project)"}, status=404)
    if len(data) > 3 * 1024 * 1024:
        return JsonResponse({"error": "file too large to display"}, status=413)
    import hashlib
    changed = hashlib.sha256(data).hexdigest() != f.sha256
    text = data.decode("utf-8", "replace")
    rels = Relation.objects.filter(scan=scan, src_file=f).select_related("dst_file", "dst_symbol")
    marks = [{"line": r.line, "kind": r.kind, "confidence": r.confidence, "target": r.dst_symbol.qualname if r.dst_symbol else (r.dst_file.path if r.dst_file else r.target_text),
              "dst_path": r.dst_file.path if r.dst_file else None, "dst_line": r.dst_line} for r in rels]
    return JsonResponse({"path": f.path, "language": f.language, "text": text, "changed_since_scan": changed, "marks": marks})


def symbols(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/symbols.html")
    if resp:
        return resp
    scan = ctx["scan"]
    q = (request.GET.get("q") or "").strip()
    kind = request.GET.get("kind", "")
    results = []
    if q:
        results = search_symbols(scan, q, kind)
    selected = None
    if request.GET.get("id"):
        selected = Symbol.objects.filter(scan=scan, pk=request.GET["id"]).select_related("file").first()
    if selected:
        ctx["callers"] = Relation.objects.filter(scan=scan, dst_symbol=selected).select_related("src_file", "src_symbol")
        ctx["callees"] = Relation.objects.filter(scan=scan, src_symbol=selected).select_related("dst_file", "dst_symbol")
        ctx["unresolved_mentions"] = Relation.objects.filter(scan=scan, confidence="unresolved", target_text__icontains=selected.name).select_related("src_file")[:30]
        ctx["children"] = Symbol.objects.filter(scan=scan, file=selected.file, parent_qualname=selected.qualname)
    ctx.update(q=q, kind=kind, results=results, selected=selected,
               kinds=["class", "function", "method", "component", "interface", "type", "enum", "variable"])
    return render(request, "core/symbols.html", ctx)


def search_symbols(scan, q, kind="", limit=80):
    """Exact, prefix, substring and fuzzy (subsequence/ratio) matching over symbol names and paths."""
    ql = q.lower()
    base = Symbol.objects.filter(scan=scan)
    if kind:
        base = base.filter(kind=kind)
    exact = list(base.filter(name__iexact=q).select_related("file")[:limit])
    sub = list(base.filter(Q(name__icontains=q) | Q(qualname__icontains=q)).exclude(name__iexact=q).select_related("file")[:400])
    seen = {s.id for s in exact}
    scored = [(0, s) for s in exact]
    for s in sub:
        if s.id not in seen:
            seen.add(s.id)
            scored.append((1 if s.name.lower().startswith(ql) else 2, s))
    if len(scored) < 20 and len(q) >= 3:
        cands = base.exclude(id__in=seen).values_list("id", "name")[:20000]
        fuzzy = []
        for sid, name in cands:
            r = SequenceMatcher(None, ql, name.lower()).ratio()
            if r >= 0.6 or _subseq(ql, name.lower()):
                fuzzy.append((sid, r))
        fuzzy.sort(key=lambda x: -x[1])
        for s in base.filter(id__in=[x[0] for x in fuzzy[:40]]).select_related("file"):
            scored.append((3, s))
    files = [] if kind else list(FileRecord.objects.filter(scan=scan, path__icontains=q)[:20])
    out = [{"type": "symbol", "rank": r, "obj": s, "match": ["exact", "prefix", "contains", "fuzzy"][r]} for r, s in scored]
    out.sort(key=lambda x: (x["rank"], len(x["obj"].name), x["obj"].qualname))
    return [{"type": "file", "obj": f, "match": "path"} for f in files] + out[:limit]


def _subseq(q, s):
    it = iter(s)
    return all(c in it for c in q)


@require_GET
def api_search(request, pid):
    p = _project(pid)
    scan = _scan(request, p)
    q = (request.GET.get("q") or "").strip()
    if not scan or len(q) < 2:
        return JsonResponse({"results": []})
    res = []
    for r in search_symbols(scan, q, limit=25):
        o = r["obj"]
        if r["type"] == "file":
            res.append({"type": "file", "label": o.path, "path": o.path, "file_id": o.id, "match": r["match"]})
        else:
            res.append({"type": o.kind, "label": o.qualname, "path": o.file.path, "line": o.line, "symbol_id": o.id,
                        "file_id": o.file_id, "match": r["match"]})
    return JsonResponse({"results": res})


# --------------------------------------------------------------------------- dependencies & impact
def dependencies(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/dependencies.html")
    if resp:
        return resp
    scan = ctx["scan"]
    path = request.GET.get("file", "")
    files = FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values_list("path", flat=True)
    ctx.update(all_files=list(files), file=path, cycles=scan.cycles)
    if path:
        rels = services.relation_dicts(scan)
        fe = G.file_edges(rels)
        rev = defaultdict(set)
        for a, bs in fe.items():
            for b in bs:
                rev[b].add(a)

        def closure(start, adj):
            seen, frontier, depth = {}, [start], 0
            while frontier and depth < 20:
                depth += 1
                nxt = []
                for n in frontier:
                    for m in adj.get(n, ()):
                        if m not in seen and m != start:
                            seen[m] = depth; nxt.append(m)
                frontier = nxt
            return seen
        ctx["depends_on"] = sorted(closure(path, fe).items(), key=lambda kv: (kv[1], kv[0]))
        ctx["depended_by"] = sorted(closure(path, rev).items(), key=lambda kv: (kv[1], kv[0]))
        f = FileRecord.objects.filter(scan=scan, path=path).first()
        if f:
            ctx["out_rels"] = Relation.objects.filter(scan=scan, src_file=f).select_related("dst_file", "dst_symbol", "src_symbol").order_by("line")
            ctx["in_rels"] = Relation.objects.filter(scan=scan, dst_file=f).exclude(src_file=f).select_related("src_file", "src_symbol", "dst_symbol").order_by("src_file__path", "line")
            ctx["file_obj"] = f
    else:
        rows = []
        for fr in FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")):
            m = fr.metrics or {}
            rows.append({"path": fr.path, "fan_in": m.get("fan_in", 0), "fan_out": m.get("fan_out", 0), "language": fr.language})
        rows.sort(key=lambda r: -(r["fan_in"] + r["fan_out"]))
        ctx["coupling"] = rows[:60]
        ctx["external"] = Counter(r.target_text.split("/")[0].split(".")[0] for r in Relation.objects.filter(scan=scan, kind="imports", scope="external")).most_common(40)
        ctx["unresolved_imports"] = Relation.objects.filter(scan=scan, kind__in=("imports", "reexports"), confidence="unresolved").select_related("src_file")[:80]
    return render(request, "core/dependencies.html", ctx)


def impact(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/impact.html")
    if resp:
        return resp
    scan = ctx["scan"]
    path = request.GET.get("file", "")
    sym = request.GET.get("symbol", "") or None
    if request.GET.get("symbol_id"):
        s = Symbol.objects.filter(scan=scan, pk=request.GET["symbol_id"]).select_related("file").first()
        if s:
            path, sym = s.file.path, s.qualname
    ctx["all_files"] = list(FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values_list("path", flat=True))
    ctx.update(file=path, symbol=sym or "")
    if path:
        if path.endswith("/") or not FileRecord.objects.filter(scan=scan, path=path).exists():
            # module/package target: every file under the directory
            members = [x for x in ctx["all_files"] if x.startswith(path.rstrip("/") + "/")]
            if not members:
                messages.error(request, "Target not found in this scan.")
                return render(request, "core/impact.html", ctx)
            res = _impact_many(scan, members)
        else:
            res = insights.impact(scan, path, sym)
        ctx["result"] = res
        if path and not sym:
            ctx["symbols_in_file"] = Symbol.objects.filter(scan=scan, file__path=path).exclude(kind="variable")
    return render(request, "core/impact.html", ctx)


def _impact_many(scan, members):
    agg = None
    for m in members:
        r = insights.impact(scan, m, None)
        if agg is None:
            agg = r
            continue
        known = {(x["path"], x["symbol"]) for x in agg["rows"]}
        agg["rows"] += [x for x in r["rows"] if (x["path"], x["symbol"]) not in known]
    ms = set(members)
    agg["rows"] = [x for x in agg["rows"] if x["path"] not in ms]
    agg["direct"] = sorted({x["path"] for x in agg["rows"] if x["depth"] == 1})
    agg["indirect"] = sorted({x["path"] for x in agg["rows"]} - set(agg["direct"]))
    agg["affected_count"] = len({x["path"] for x in agg["rows"]})
    agg["reasons"].insert(0, f"Module target: {len(members)} files analysed together; dependencies between them are excluded.")
    return agg


# --------------------------------------------------------------------------- quality, dead code, git, api, db
def quality(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/quality.html")
    if resp:
        return resp
    scan = ctx["scan"]
    funcs = Symbol.objects.filter(scan=scan, kind__in=["function", "method", "component"]).select_related("file")
    complex_ = sorted(funcs, key=lambda s: -(s.metrics or {}).get("complexity", 0))[:60]
    long_ = sorted(funcs, key=lambda s: -(s.metrics or {}).get("length", 0))[:30]
    deep = sorted(funcs, key=lambda s: -(s.metrics or {}).get("nesting", 0))[:30]
    files = FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial"))
    large = sorted(files, key=lambda f: -f.loc)[:30]
    coupled = sorted(files, key=lambda f: -((f.metrics or {}).get("fan_in", 0) + (f.metrics or {}).get("fan_out", 0)))[:30]
    hist = Counter()
    for s in funcs:
        c = (s.metrics or {}).get("complexity", 1)
        hist["1–5" if c <= 5 else "6–10" if c <= 10 else "11–20" if c <= 20 else "21+"] += 1
    # dependency chain depth (longest import path on the condensed graph)
    rels = services.relation_dicts(scan, kinds=["imports", "reexports"])
    fe = G.file_edges(rels)
    chains = _longest_chains(fe)
    ctx.update(complex=complex_, long=long_, deep=deep, large=large, coupled=coupled,
               hist={k: hist.get(k, 0) for k in ["1–5", "6–10", "11–20", "21+"]}, chains=chains[:10],
               duplicates=scan.duplicates[:50])
    return render(request, "core/quality.html", ctx)


def _longest_chains(edges):
    comps = G.tarjan_scc(sorted(set(edges) | {b for v in edges.values() for b in v}), edges)
    in_cycle = {n for c in comps for n in c}
    memo = {}

    def longest(n, stack):
        if n in memo:
            return memo[n]
        best = [n]
        for m in edges.get(n, ()):
            if m in stack or m in in_cycle:
                continue
            path = [n] + longest(m, stack | {m})
            if len(path) > len(best):
                best = path
        memo[n] = best
        return best
    res = [longest(n, {n}) for n in edges if n not in in_cycle]
    res = sorted({tuple(r) for r in res if len(r) > 2}, key=lambda r: -len(r))
    return [list(r) for r in res]


def dead_code(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/dead_code.html")
    if resp:
        return resp
    cat = request.GET.get("category", "")
    items = [d for d in ctx["scan"].dead_code if not cat or d["category"] == cat]
    ctx.update(items=items, category=cat, counts=sorted(Counter(d["category"] for d in ctx["scan"].dead_code).items()))
    return render(request, "core/dead_code.html", ctx)


def git_view(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/git.html")
    if resp:
        return resp
    ctx["hot"] = insights.hotspots(ctx["scan"])
    ctx["git_status"] = (ctx["scan"].git or {}).get("status", {})
    return render(request, "core/git.html", ctx)


def api_routes(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/routes.html")
    if resp:
        return resp
    scan = ctx["scan"]
    ctx["route_limits"] = [l for l in scan.limitations if l.get("code") in ("dynamic-urls", "include-unresolved", "root-urlconf", "url-cycle")]
    ctx["frameworks"] = scan.discovery.get("frameworks", [])
    return render(request, "core/routes.html", ctx)


def database(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/database.html")
    if resp:
        return resp
    scan = ctx["scan"]
    ctx["db_rels"] = Relation.objects.filter(scan=scan, kind="db_relation").select_related("src_file", "dst_symbol")
    mig = FileRecord.objects.filter(scan=scan, path__contains="/migrations/").exclude(path__endswith="__init__.py")
    ctx["migrations"] = mig
    ctx["er_json"] = {"models": scan.db_models, "relations": [
        {"src": r.src_symbol.name if r.src_symbol else r.target_text, "dst": r.dst_symbol.qualname if r.dst_symbol else None,
         "label": r.target_text, "confidence": r.confidence, "id": r.id} for r in ctx["db_rels"].select_related("src_symbol")]}
    return render(request, "core/database.html", ctx)


# --------------------------------------------------------------------------- compare, docs, exports, city
def compare(request, pid):
    p = _project(pid)
    scans = list(p.scans.filter(status="succeeded").order_by("-number"))
    ctx = _ctx(request, p)
    ctx["ok_scans"] = scans
    if len(scans) < 2:
        return render(request, "core/compare.html", ctx)
    a = request.GET.get("a"); b = request.GET.get("b")
    sa = next((s for s in scans if str(s.number) == a), scans[1])
    sb = next((s for s in scans if str(s.number) == b), scans[0])
    if sa.number > sb.number:
        sa, sb = sb, sa
    ctx.update(a=sa, b=sb, diff=insights.compare(sa, sb))
    return render(request, "core/compare.html", ctx)


def docs(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/docs.html")
    if resp:
        return resp
    scan = ctx["scan"]
    if request.method == "POST":
        what = request.POST.get("what", "docs")
        if what not in ("docs", "json", "csv", "graphml"):
            return HttpResponseBadRequest("unknown export")
        services.enqueue("export", p, scan, scan_id=scan.pk, what=what)
        messages.success(request, "Generation queued. The file appears below when the job finishes.")
        return redirect(f"{request.path}?scan={scan.number}")
    ctx["artifacts"] = Artifact.objects.filter(scan=scan)
    ctx["newer_scan"] = p.scans.filter(status="succeeded", number__gt=scan.number).first()
    html_art = ctx["artifacts"].filter(kind="docs-md").first()
    if html_art and Path(html_art.path).exists():
        import markdown as md
        ctx["preview"] = md.markdown(Path(html_art.path).read_text(), extensions=["tables"])
    return render(request, "core/docs.html", ctx)


def artifact(request, pid, aid):
    a = get_object_or_404(Artifact, pk=aid, scan__project_id=pid)
    path = Path(a.path).resolve()
    store = (settings.DATA_DIR / "exports").resolve()
    if store not in path.parents or not path.exists():
        raise Http404
    inline = request.GET.get("inline") == "1" and a.kind == "docs-html"
    resp = FileResponse(open(path, "rb"), as_attachment=not inline, filename=a.filename)
    if inline:
        resp["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
    return resp


def city(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/city.html")
    if resp:
        return resp
    return render(request, "core/city.html", ctx)


@require_GET
def api_city(request, pid):
    p = _project(pid)
    scan = _scan(request, p)
    files = list(FileRecord.objects.filter(scan=scan, status__in=("parsed", "partial")).values("id", "path", "language", "loc", "metrics"))
    districts = defaultdict(list)
    for f in files:
        districts[G.group_of(f["path"], 1)].append({"id": f["id"], "path": f["path"], "lang": f["language"], "loc": f["loc"],
                                                     "complexity": (f["metrics"] or {}).get("max_complexity", 0),
                                                     "fan_in": (f["metrics"] or {}).get("fan_in", 0)})
    links = Counter()
    for r in services.relation_dicts(scan, kinds=["imports", "reexports"]):
        if r["dst_path"]:
            a, b = G.group_of(r["src_path"], 1), G.group_of(r["dst_path"], 1)
            if a != b:
                links[(a, b)] += 1
    return JsonResponse({"districts": [{"name": k, "files": v} for k, v in sorted(districts.items())],
                         "links": [{"a": a, "b": b, "count": n} for (a, b), n in links.items()]})


# --------------------------------------------------------------------------- jobs panel, capabilities
@require_GET
def api_jobs(request):
    pid = request.GET.get("project")
    qs = Job.objects.select_related("project", "scan")
    if pid and pid.isdigit():
        qs = qs.filter(project_id=int(pid))
    return JsonResponse({"jobs": [{"id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress, "message": j.message,
                                   "project": j.project.name if j.project else "", "project_id": j.project_id,
                                   "scan": j.scan.number if j.scan else None, "error": j.error.splitlines()[0] if j.error else "",
                                   "created": j.created_at.isoformat(), "finished": j.finished_at.isoformat() if j.finished_at else None}
                                  for j in qs[:15]], "worker": worker.worker_alive()})


def capabilities(request, pid):
    p = _project(pid)
    ctx = _ctx(request, p, caps=LANGUAGE_CAPABILITIES)
    return render(request, "core/capabilities.html", ctx)


def coverage(request, pid):
    p = _project(pid)
    resp, ctx = _need_scan(request, p, "core/coverage.html")
    if resp:
        return resp
    scan = ctx["scan"]
    status = request.GET.get("status", "")
    qs = FileRecord.objects.filter(scan=scan)
    if status:
        qs = qs.filter(status=status)
    ctx.update(status=status, files=qs[:500], diags=Diagnostic.objects.filter(scan=scan).exclude(severity="info").select_related("file")[:300],
               unresolved=Relation.objects.filter(scan=scan, confidence="unresolved").select_related("src_file", "src_symbol")[:300])
    return render(request, "core/coverage.html", ctx)
