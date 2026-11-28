"""End-to-end analysis pipeline (pure Python, no Django).

inventory → parse (cached by content hash) → resolve → framework intelligence → metrics → cycles →
dead-code candidates → duplicates → coverage. The caller persists the AnalysisResult.
"""
from __future__ import annotations

import posixpath
from collections import Counter, defaultdict
from dataclasses import asdict

from . import discovery, graph, lang_js, lang_python
from .model import (ANALYZER_VERSION, EXTERNAL, HIGH, INTERNAL, LOW, UNRESOLVED, VERIFIED, AnalysisResult,
                    FileAnalysis, Relation)
from .resolve import Resolver

ANALYZERS = {"python": lang_python.analyze, "javascript": lang_js.analyze, "typescript": lang_js.analyze}

LANGUAGE_CAPABILITIES = {
    "python": {
        "parser": "CPython ast (standard library)",
        "extracts": ["modules", "packages", "imports (absolute, relative, star)", "classes", "functions", "methods",
                     "decorators", "module variables", "calls", "__all__ exports", "Django urlpatterns", "Django model fields"],
        "resolves": ["imports to files", "from-import names to definitions", "re-exports (≤5 hops)", "base classes",
                     "calls through module-level bindings", "self/cls/super() method calls (high confidence)"],
        "unresolved": ["calls on objects of unknown type", "dynamic imports with computed names", "getattr/reflection",
                       "monkey-patching", "runtime plugin registration"],
        "metrics": ["LOC", "SLOC (tokenize)", "McCabe complexity", "nesting depth", "parameters", "length"],
        "status": "supported (tested)",
    },
    "javascript": {
        "parser": "Tree-sitter JavaScript grammar (includes JSX)",
        "extracts": ["ESM imports/exports", "re-exports", "CommonJS require (literal)", "dynamic import() (literal)",
                     "functions", "arrow functions bound to const", "classes", "methods", "React components (heuristic: capitalised + JSX)",
                     "calls", "JSX element usage"],
        "resolves": ["relative specifiers with extension/index probing", "package.json dependencies", "Node built-ins",
                     "named/default/namespace imports to exports", "re-export chains", "extends", "this/super method calls (high)"],
        "unresolved": ["module.exports assignments (CommonJS exports are not modelled)", "computed member calls",
                       "calls on objects of unknown type", "non-literal require/import()"],
        "metrics": ["LOC", "SLOC (non-comment tokens)", "McCabe-style complexity", "nesting depth", "parameters", "length"],
        "status": "supported (tested)",
    },
    "typescript": {
        "parser": "Tree-sitter TypeScript / TSX grammars",
        "extracts": ["everything listed for JavaScript", "interfaces", "type aliases", "enums", "implements clauses",
                     "type-only imports"],
        "resolves": ["everything listed for JavaScript", "tsconfig.json baseUrl and paths", ".js→.ts specifier mapping",
                     "implements / interface extends"],
        "unresolved": ["type-level references inside annotations are counted as name usage only, not as edges",
                       "declaration merging", "ambient modules (declare module)"],
        "metrics": ["as JavaScript"],
        "status": "supported (tested)",
    },
}
for _lang in ("java", "c", "cpp", "go", "php", "csharp", "rust", "ruby", "kotlin", "swift"):
    LANGUAGE_CAPABILITIES[_lang] = {"status": "inventoried only — no analyzer implemented", "parser": "none",
                                    "extracts": [], "resolves": [], "unresolved": ["all relationships"], "metrics": ["LOC (line count only)"]}


def _rel_dict(r: Relation) -> dict:
    return asdict(r)


def run(root: str, *, excludes=None, max_file_bytes=discovery.MAX_FILE_BYTES_DEFAULT, cache_get=None, cache_put=None,
        progress=None, cancel=None) -> AnalysisResult:
    def report(pct, msg):
        if progress:
            progress(pct, msg)

    report(2, "Inventorying files")
    inv = discovery.inventory(root, excludes=excludes, max_file_bytes=max_file_bytes, cancel=cancel)
    files = inv["files"]
    disc = discovery.analyze_manifests(root, files)
    report(8, f"Found {len(files)} files")

    analyses: dict[str, FileAnalysis] = {}
    reused = 0
    todo = [f for f in files if f["status"] == "pending"]
    for i, f in enumerate(todo):
        if cancel and cancel():
            raise InterruptedError("cancelled")
        cached = cache_get(f["sha256"], f["language"], ANALYZER_VERSION) if cache_get else None
        if cached is not None:
            fa = FileAnalysis.from_dict(cached)
            fa.path = f["path"]
            reused += 1
        else:
            try:
                text = discovery.read_text(root, f["path"])
                fa = ANALYZERS[f["language"]](f["path"], text)
            except Exception as e:  # analyzer bug or unreadable: record, never hide
                fa = FileAnalysis(path=f["path"], language=f["language"], parse_status="failed")
                from .model import Diagnostic
                fa.diagnostics.append(Diagnostic("error", 0, f"analyzer error: {e.__class__.__name__}: {e}", "analyzer-error"))
            if cache_put and fa.parse_status != "failed":
                cache_put(f["sha256"], f["language"], ANALYZER_VERSION, fa.to_dict())
        f["status"] = fa.parse_status
        analyses[f["path"]] = fa
        if i % 25 == 0:
            report(8 + int(60 * (i + 1) / max(1, len(todo))), f"Parsed {i + 1}/{len(todo)} files")
    # line counts for non-analyzed text files (inventory statistics only)
    for f in files:
        if f["status"] in ("unsupported", "not_source"):
            try:
                f["loc"] = discovery.read_text(root, f["path"]).count("\n") + 1
            except Exception:
                f["loc"] = 0
        elif f["path"] in analyses:
            f["loc"] = analyses[f["path"]].loc

    report(70, "Resolving symbols and relationships")
    all_paths = {f["path"] for f in files}
    res = Resolver(root, analyses, all_paths, disc)
    relations = [_rel_dict(r) for r in res.run(cancel=cancel)]

    report(80, "Framework intelligence")
    routes, route_rels, route_limits = django_routes(res, analyses, disc)
    relations += route_rels
    db_models, db_rels = django_models(res, analyses)
    relations += db_rels

    report(86, "Cycles and metrics")
    fe = graph.file_edges(relations)
    source_files = [p for p, fa in analyses.items()]
    cycles = [graph.cycle_path(c, fe) for c in graph.tarjan_scc(source_files, fe)]

    fan_in, fan_out = Counter(), Counter()
    for src, dsts in fe.items():
        fan_out[src] = len(dsts)
        for d in dsts:
            fan_in[d] += 1
    for f in files:
        if f["path"] in analyses:
            fa = analyses[f["path"]]
            funcs = [s for s in fa.symbols if s.kind in ("function", "method", "component") and "complexity" in s.metrics]
            f["metrics"] = {
                "loc": fa.loc, "sloc": fa.sloc,
                "classes": sum(s.kind == "class" for s in fa.symbols),
                "functions": len(funcs),
                "imports": len(fa.imports),
                "max_complexity": max((s.metrics["complexity"] for s in funcs), default=0),
                "avg_complexity": round(sum(s.metrics["complexity"] for s in funcs) / len(funcs), 2) if funcs else 0,
                "max_nesting": max((s.metrics.get("nesting", 0) for s in funcs), default=0),
                "fan_in": fan_in[f["path"]], "fan_out": fan_out[f["path"]],
            }

    report(90, "Dead-code candidates and duplicates")
    generated = {f["path"] for f in files if f.get("generated")}
    dead = [d for d in dead_code_candidates(analyses, relations, disc, routes) if d["path"] not in generated]
    for p in generated:
        if p in analyses:
            from .model import Diagnostic as _D
            analyses[p].diagnostics.append(_D("info", 1, "generated file (marker in header); excluded from unused-code candidates", "generated"))
    dups = duplicates(analyses)

    # coverage & stats
    st = Counter(f["status"] for f in files)
    lang_counts = Counter(f["language"] for f in files if f["language"] not in ("other",))
    conf_counts = Counter(r["confidence"] for r in relations)
    kind_counts = Counter(r["kind"] for r in relations)
    limitations = []
    for p, fa in analyses.items():
        for d in fa.diagnostics:
            if d.severity in ("limitation", "error"):
                limitations.append({"path": p, "line": d.line, "code": d.code, "message": d.message, "severity": d.severity})
    limitations += route_limits
    coverage = {
        "files_discovered": len(files),
        "files_parsed": st.get("parsed", 0),
        "files_partially_parsed": st.get("partial", 0),
        "files_failed": st.get("failed", 0),
        "files_skipped": st.get("skipped", 0),
        "files_unsupported_language": st.get("unsupported", 0),
        "files_not_source": st.get("not_source", 0),
        "files_reused_from_cache": reused,
        "excluded_directories": len(inv["excluded_dirs"]),
        "unresolved_relations": conf_counts.get(UNRESOLVED, 0),
        "calls_with_unknown_receiver": res.unresolved_counts["calls_unknown_receiver"],
        "external_library_calls": res.unresolved_counts["external_calls"],
        "builtin_calls": res.unresolved_counts["builtin_calls"],
        "dynamic_constructs": sum(1 for l in limitations if l["code"] in ("dynamic-import", "reflection", "eval", "dynamic-urls")),
        "unsupported_languages": sorted({f["language"] for f in files if f["status"] == "unsupported"}),
    }
    symbols_all = [s for fa in analyses.values() for s in fa.symbols]
    stats = {
        "project_type": discovery.project_type(disc, {k: v for k, v in lang_counts.items() if k in discovery.SOURCE_LANGUAGES}),
        "languages": dict(lang_counts.most_common()),
        "source_languages": {k: v for k, v in lang_counts.items() if k in discovery.SOURCE_LANGUAGES},
        "loc_by_language": _sum_by(files, "language", "loc"),
        "total_loc": sum(f.get("loc", 0) for f in files),
        "total_bytes": sum(f["size"] for f in files),
        "modules": len(analyses),
        "classes": sum(s.kind == "class" for s in symbols_all),
        "functions": sum(s.kind == "function" for s in symbols_all),
        "methods": sum(s.kind == "method" for s in symbols_all),
        "components": sum(s.kind == "component" for s in symbols_all),
        "interfaces": sum(s.kind == "interface" for s in symbols_all),
        "relations_by_kind": dict(kind_counts), "relations_by_confidence": dict(conf_counts),
        "internal_dependencies": sum(1 for r in relations if r["kind"] in ("imports", "reexports") and r.get("dst_path")),
        "external_dependencies": _external_packages(relations, analyses),
        "cycles": len(cycles),
        "dead_code_candidates": len(dead),
        "duplicate_groups": len(dups),
        "analyzer_version": ANALYZER_VERSION,
    }
    report(96, "Finalising")
    result = AnalysisResult(root=root, files=files, analyses=analyses, relations=relations,
                            discovery={**{k: v for k, v in disc.items() if k != "tsconfigs"},
                                       "excluded_dirs": inv["excluded_dirs"], "skipped": inv["skipped"],
                                       "tsconfig_files": sorted(disc.get("tsconfigs", {}).keys()),
                                       "language_capabilities": {k: v for k, v in LANGUAGE_CAPABILITIES.items()
                                                                 if k in lang_counts}},
                            coverage=coverage, stats=stats, cycles=cycles, routes=routes, db_models=db_models,
                            limitations=limitations)
    result.dead_code = dead          # type: ignore[attr-defined]
    result.duplicates = dups          # type: ignore[attr-defined]
    return result


def _external_packages(relations, analyses):
    out = set()
    for r in relations:
        if r["kind"] not in ("imports", "reexports") or r["scope"] != EXTERNAL:
            continue
        t = r["target_text"]
        lang = analyses[r["src_path"]].language if r["src_path"] in analyses else ""
        if lang == "python":
            out.add(t.split(".")[0])
        else:
            t = t[5:] if t.startswith("node:") else t
            out.add("/".join(t.split("/")[:2]) if t.startswith("@") else t.split("/")[0])
    return sorted(out)


def _sum_by(files, key, val):
    out = defaultdict(int)
    for f in files:
        out[f[key]] += f.get(val, 0) or 0
    return dict(out)


# --------------------------------------------------------------------------- Django
def django_routes(res: Resolver, analyses, disc):
    """Follow ROOT_URLCONF (if found) through include() chains; otherwise list each urls module alone."""
    url_files = {p: fa for p, fa in analyses.items() if fa.language == "python" and "urlpatterns" in fa.framework}
    routes, rels, limits = [], [], []
    if not url_files:
        return routes, rels, limits
    root_conf = None
    for p, fa in analyses.items():
        if fa.language == "python" and fa.framework.get("root_urlconf"):
            root_conf = (p, fa.framework["root_urlconf"])
            break
    visited = set()

    def walk(path, prefix, depth, chain):
        if path in visited and depth > 0 and path in chain:
            limits.append({"path": path, "line": 0, "code": "url-cycle", "severity": "limitation",
                           "message": "include() cycle detected; stopped"})
            return
        visited.add(path)
        for e in analyses[path].framework.get("urlpatterns", []):
            pat = e.get("pattern")
            full = prefix + (pat if isinstance(pat, str) else "<dynamic>")
            if "include" in e:
                tgt = res.py_module_file(e["include"])
                if tgt and tgt in url_files and depth < 10:
                    rels.append(asdict(Relation(kind="imports", src_path=path, line=e["line"], confidence=VERIFIED,
                                                method="django/url-include", evidence=e["text"], dst_path=tgt,
                                                target_text=e["include"], reason=f"include('{e['include']}') maps to {tgt}")))
                    walk(tgt, full, depth + 1, chain | {path})
                else:
                    limits.append({"path": path, "line": e["line"], "code": "include-unresolved", "severity": "limitation",
                                   "message": f"include target '{e.get('include') or e.get('include_expr')}' not resolved in the project"})
                continue
            view = e.get("view") or ""
            b = res.py_resolve_expr(path, view) if view else None
            entry = {"pattern": full, "name": e.get("name"), "func": e["func"], "view": view, "view_kind": e.get("view_kind"),
                     "file": path, "line": e["line"], "evidence": e["text"], "view_path": None, "view_symbol": None,
                     "confidence": UNRESOLVED, "view_line": None}
            if b is not None and b.kind == "symbol":
                s = res.sym(b.path, b.qualname)
                entry.update(view_path=b.path, view_symbol=b.qualname, confidence=b.confidence, view_line=getattr(s, "line", None))
                rels.append(asdict(Relation(kind="routes_to", src_path=path, line=e["line"], confidence=b.confidence,
                                            method="django/urlpatterns", evidence=e["text"], dst_path=b.path,
                                            dst_symbol=b.qualname, dst_line=getattr(s, "line", None), target_text=view,
                                            reason=f"URL '{full}' dispatches to {b.qualname}")))
            elif b is not None and b.kind == "external":
                entry["confidence"] = VERIFIED
                entry["view_symbol"] = b.external
            routes.append(entry)

    if root_conf:
        tgt = res.py_module_file(root_conf[1])
        if tgt in url_files:
            walk(tgt, "/", 0, set())
        else:
            limits.append({"path": root_conf[0], "line": 0, "code": "root-urlconf", "severity": "limitation",
                           "message": f"ROOT_URLCONF '{root_conf[1]}' not found; urls modules listed separately"})
    for p in sorted(url_files):
        if p not in visited:
            walk(p, "/", 0, set())
            for r in routes:
                if r["file"] == p and not r.get("note"):
                    r["note"] = "not reachable from ROOT_URLCONF (prefix unknown)" if root_conf else "ROOT_URLCONF not found; prefix unknown"
    return routes, rels, limits


def django_models(res: Resolver, analyses):
    """Classes whose (transitive) base is django.db.models.Model; fields with relations."""
    models, rels = [], []
    rel_index = {}

    def is_model(path, qual, seen=None):
        seen = seen or set()
        if (path, qual) in seen:
            return False
        seen.add((path, qual))
        s = res.sym(path, qual)
        if s is None:
            return False
        for base in s.bases:
            b = res.py_resolve_expr(path, base)
            if b is None:
                continue
            if b.kind == "external" and b.external.endswith(("models.Model", "db.models.Model", "AbstractUser", "AbstractBaseUser")):
                return True
            if b.kind == "symbol" and is_model(b.path, b.qualname, seen):
                return True
        return False

    for p, fa in analyses.items():
        if fa.language != "python":
            continue
        for s in fa.symbols:
            if s.kind == "class" and s.parent is None and is_model(p, s.qualname):
                app = p.split("/")[-2] if "/" in p else ""
                models.append({"name": s.name, "path": p, "line": s.line, "app": app,
                               "table": s.meta.get("db_table") or (f"{app}_{s.name.lower()}" if app else s.name.lower()),
                               "table_source": "Meta.db_table" if s.meta.get("db_table") else "Django default naming (app_label_modelname), not verified against a database",
                               "abstract": bool(s.meta.get("abstract")), "fields": s.meta.get("model_fields", [])})
                rel_index[s.name] = (p, s.qualname)
                rel_index[f"{app}.{s.name}"] = (p, s.qualname)
    for m in models:
        for f in m["fields"]:
            if "relation" not in f:
                continue
            tgt = f.get("target", "")
            dst = None
            conf = UNRESOLVED
            reason = ""
            if tgt == "self":
                dst, conf, reason = (m["path"], m["name"]), VERIFIED, "self-referential relation"
            elif tgt in rel_index:
                dst = rel_index[tgt]
                conf = VERIFIED if "." not in tgt else HIGH
                reason = "model name matched in project" + ("" if "." not in tgt else " via 'app_label.Model' string (app label assumed to equal the directory name)")
            else:
                b = res.py_resolve_expr(m["path"], tgt) if tgt and "." not in tgt.strip("'") else None
                if b is not None and b.kind == "symbol":
                    dst, conf, reason = (b.path, b.qualname), b.confidence, "bound by import"
                else:
                    reason = f"target '{tgt}' is outside the project or not resolvable (e.g. auth.User)"
            ev = res._evidence(m["path"], f["line"])
            rels.append(asdict(Relation(kind="db_relation", src_path=m["path"], src_symbol=m["name"], line=f["line"],
                                        confidence=conf, method="django/model-fields", evidence=ev,
                                        dst_path=dst[0] if dst else None, dst_symbol=dst[1] if dst else None,
                                        target_text=f"{f['name']}: {f['type']}({tgt})",
                                        scope=INTERNAL if dst else EXTERNAL,
                                        reason=f"{f['relation']} via {f['type']}; {reason}")))
    return models, rels


# --------------------------------------------------------------------------- dead code
FRAMEWORK_DECORATOR_HINTS = ("route", "get", "post", "put", "delete", "patch", "receiver", "register", "task",
                             "command", "fixture", "property", "setter", "cached_property", "staticmethod",
                             "classmethod", "abstractmethod", "override", "app.", "router.", "api_view", "action",
                             "admin.register", "pytest", "click", "hook")


def dead_code_candidates(analyses: dict[str, FileAnalysis], relations: list[dict], disc: dict, routes: list[dict]):
    incoming = defaultdict(int)
    for r in relations:
        if r.get("dst_symbol") and r["confidence"] != UNRESOLVED:
            incoming[(r["dst_path"], r["dst_symbol"])] += 1
    file_in = defaultdict(int)
    for r in relations:
        if r.get("dst_path") and r["dst_path"] != r["src_path"] and r["confidence"] != UNRESOLVED:
            file_in[r["dst_path"]] += 1
    names_elsewhere = defaultdict(set)   # name -> files that mention it
    for p, fa in analyses.items():
        for n in set(fa.names_used) | set(fa.attrs_used):
            names_elsewhere[n].add(p)
    entry_files = {e["path"] for e in disc.get("entry_points", [])}
    dynamic_files = {p for p, fa in analyses.items() if any(d.code in ("dynamic-import", "reflection", "eval") for d in fa.diagnostics)}
    out = []
    for p, fa in analyses.items():
        is_test = any(part in ("tests", "test", "__tests__") for part in p.split("/")) or posixpath.basename(p).startswith("test_") \
            or ".test." in p or ".spec." in p
        if is_test:
            continue
        exported = {e[1] for e in fa.exports}
        for s in fa.symbols:
            if s.kind not in ("function", "method", "class", "component"):
                continue
            if s.name.startswith("__") and s.name.endswith("__"):
                continue
            reasons, caveats = [], []
            if incoming[(p, s.qualname)]:
                continue
            mentions = names_elsewhere.get(s.name, set())
            mentioned_in_own = p in mentions
            mentioned_elsewhere = mentions - {p}
            if mentioned_elsewhere:
                continue   # textual identifier usage elsewhere: not a candidate (could be a dynamic call)
            if s.decorators and any(any(h in d.lower() for h in FRAMEWORK_DECORATOR_HINTS) for d in s.decorators):
                continue   # framework registration via decorator
            if s.kind == "method":
                # overriding a method of an external/base class is common (framework hooks)
                if s.name in ("get", "post", "put", "delete", "dispatch", "save", "clean", "setUp", "tearDown", "render",
                              "constructor", "componentDidMount", "handle", "ready", "get_queryset", "get_context_data"):
                    continue
            if mentioned_in_own and s.kind != "method":
                # used only within its own file by a name we could not bind (e.g. callback); keep but weaker
                caveats.append("the name appears elsewhere in its own file without a resolved relation")
            reasons.append("no resolved incoming calls, references, inheritance or routes")
            reasons.append("the identifier does not appear in any other analyzed file")
            if s.exported or s.name in exported:
                caveats.append("exported from its module: may be used by code outside the analyzed project")
            if p in entry_files:
                caveats.append("defined in an entry-point file")
            if dynamic_files:
                caveats.append(f"the project contains {len(dynamic_files)} file(s) with dynamic imports/reflection")
            strength = "low" if caveats else "moderate"
            out.append({"kind": s.kind, "path": p, "qualname": s.qualname, "line": s.line, "reasons": reasons,
                        "caveats": caveats, "strength": strength, "category": "symbol"})
        # unused imports (file-local, verifiable)
        used = set(fa.names_used)
        star_or_dynamic = any(n[0] == "*" for imp in fa.imports for n in imp.names) or p in dynamic_files
        exported_names = {e[0] for e in fa.exports} | {e[1] for e in fa.exports}
        for imp in fa.imports:
            if imp.kind not in ("import", "from", "esm"):
                continue
            for name, alias in imp.names:
                if name == "*" or not alias:
                    continue
                if alias not in used and alias not in exported_names:
                    if posixpath.basename(p) == "__init__.py":
                        continue  # package re-export convention
                    jsx_react = fa.language != "python" and alias == "React"
                    out.append({"kind": "import", "path": p, "qualname": alias, "line": imp.line,
                                "reasons": [f"'{alias}' is bound by this import but never read in the file"],
                                "caveats": (["file uses star imports or dynamic constructs"] if star_or_dynamic else [])
                                + (["side-effect import may be intentional"] if imp.kind == "import" else [])
                                + (["the classic JSX runtime needs React in scope even when the name is not read"] if jsx_react else []),
                                "strength": "low" if (star_or_dynamic or jsx_react) else "moderate", "category": "import"})
    # unused files
    for p, fa in analyses.items():
        base = posixpath.basename(p)
        if file_in[p] or p in entry_files or base in ("__init__.py", "manage.py", "settings.py", "conftest.py", "setup.py",
                                                      "wsgi.py", "asgi.py", "apps.py", "admin.py", "urls.py", "models.py",
                                                      "migrations.py") or "/migrations/" in f"/{p}" or base.startswith("test") \
                or ".test." in base or ".spec." in base or ".config." in base or base.endswith(".d.ts"):
            continue
        out.append({"kind": "file", "path": p, "qualname": "", "line": 1,
                    "reasons": ["no resolved imports of this file from other analyzed files"],
                    "caveats": ["may be loaded by a framework, a build tool, a script or a dynamic import"],
                    "strength": "low", "category": "file"})
    out.sort(key=lambda d: ({"moderate": 0, "low": 1}[d["strength"]], d["path"], d["line"]))
    return out


def duplicates(analyses: dict[str, FileAnalysis], min_lines: int = 5):
    """Structurally identical function/method bodies (Python: AST without positions/own name;
    JS/TS: whitespace-normalised source). Exact clones only."""
    groups = defaultdict(list)
    for p, fa in analyses.items():
        for s in fa.symbols:
            if s.kind in ("function", "method", "component") and s.body_hash and s.metrics.get("length", 0) >= min_lines:
                groups[(fa.language, s.body_hash)].append({"path": p, "qualname": s.qualname, "line": s.line,
                                                           "length": s.metrics.get("length", 0)})
    return [{"language": k[0], "members": v} for k, v in groups.items() if len(v) > 1]
