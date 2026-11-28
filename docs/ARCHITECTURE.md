# MANU Code Atlas — Architecture

## 1. Overview

```
Browser (localhost only, token-gated)
   │  Django templates + vanilla JS (Cytoscape, CodeMirror 5, Chart.js, Three.js — bundled locally)
   ▼
Django app `core`  ── views.py (thin) ── services.py / insights.py / exporters.py
   │                                         │
   │  SQLite (WAL)                           │  enqueue Job
   ▼                                         ▼
models.py  ◄──────── persist ───────── worker process (`manage.py atlas_worker`)
                                             │
                                             ▼
                               engine/  (pure Python, no Django)
             discovery → lang_python / lang_js → resolve → graph → pipeline → git_intel
```

- **One Django app (`core`)** holds persistence, jobs, views and services. The analysis engine lives in `engine/` and has no Django dependency, so it is testable and reusable (a CLI could call `engine.pipeline.run`).
- **Separate worker process.** Scans and exports run in `atlas_worker`, never inside a web request. `atlas_serve` starts Waitress (loopback) and one or more workers.
- **No Redis/Celery.** Jobs are rows in SQLite. A worker claims a job with an atomic `UPDATE … WHERE status='queued'`, writes progress and a heartbeat, checks `cancel_requested` between files, and stale jobs (no heartbeat for 180 s) are re-queued until `max_attempts`.

## 2. Analysis pipeline (`engine/pipeline.py`)

| Stage | Module | Output |
|---|---|---|
| Inventory | `discovery.inventory` | file list with language, size, SHA-256, status; excluded dirs; skipped paths (symlinks outside root, binaries, oversize, minified bundles) |
| Discovery | `discovery.analyze_manifests` | manifests, declared Python/JS dependencies, frameworks, entry points, directory roles, tsconfig |
| Parsing | `lang_python.analyze`, `lang_js.analyze` | `FileAnalysis`: symbols with locations and metrics, imports, calls, exports, identifiers used, diagnostics, Django URL/model facts |
| Cache | `ParseCache` table | per-file extraction keyed by (SHA-256, language, analyzer version) → unchanged files are not reparsed |
| Resolution | `resolve.Resolver` | `Relation`s with evidence and confidence |
| Framework intelligence | `pipeline.django_routes`, `pipeline.django_models` | routes, `routes_to` relations, models, `db_relation`s |
| Graph analysis | `graph.tarjan_scc`, `graph.cycle_path` | file-level cycles |
| Metrics | `pipeline.run` | per-file LOC/SLOC, counts, max/avg complexity, fan-in/fan-out |
| Candidates | `dead_code_candidates`, `duplicates` | unused-code candidates with reasons/caveats; exact clones |
| Coverage | `pipeline.run` | parsed/partial/failed/skipped/unsupported counts, unresolved counts, dynamic constructs |

Resolution always runs over the whole project (it is fast); only parsing is incremental.

## 3. Data model (`core/models.py`)

`Project` → `Scan` (stats, coverage, discovery, cycles, routes, models, limitations, dead code, duplicates, git as JSON) → `FileRecord` → `Symbol` (kind, qualname, lines/columns, metrics, body hash) and `Relation` (kind, confidence, scope, method, reason, evidence, src/dst file and symbol, lines). Plus `Diagnostic`, `ParseCache`, `Job`, `SavedLayout`, `Artifact`. Indexes cover (scan, path), (scan, name), (scan, kind), (scan, confidence).

## 4. Relation kinds

`imports`, `reexports`, `references` (an imported name bound to a definition), `calls` (includes instantiation and JSX element use), `inherits`, `implements`, `routes_to` (Django URL → view), `db_relation` (model field → model). "Defines" is derived from the symbol table (symbol → file).

## 5. Confidence rules

| Class | Assigned when | Examples |
|---|---|---|
| **verified** | a name binding is traced statically to exactly one definition, or a specifier maps deterministically to one file | `from .helpers import normalize` → `normalize()`; `import catalog.cycle_b` → file; relative JS import with extension probing; `tsconfig` path alias |
| **high** | a static rule applies but runtime can change the target | `self.m()` / `this.m()` through the class hierarchy (subclasses may override); `super().m()` (MRO simplified to first project base); names reached through re-export chains or `export *` / star imports; literal `importlib.import_module("x")` / `import("x")`; `"app_label.Model"` strings |
| **low** | heuristic | CommonJS member access where exports are not declared statically |
| **unresolved** | no target could be established | missing module, undeclared package, name not bound at module level, unknown base class |

External targets (standard library, Node built-ins, declared dependencies) are stored with `scope=external`. Imports that are neither internal nor known external get `scope=unknown` and `unresolved`.

Calls on unknown receivers (`obj.method()` where the type of `obj` is unknown) and calls into external libraries or built-ins are **counted** in coverage, not stored as edges.

## 6. Impact analysis (`core/insights.py`)

Reverse BFS over resolved relations (unresolved ones are excluded from paths and reported separately), up to 6 hops. A symbol target includes its members; a folder target analyses every file under it. Risk:

- **low**: fewer than 3 affected files
- **moderate**: 3 or more files, or an HTTP route reaches affected code
- **high**: more than 10 files, an entry point is affected, or the target is in a dependency cycle
- **critical**: more than 10 files and more than 25% of analyzed files

Unknowns (unresolved references mentioning the name, dynamic constructs in the project) are listed and never lower the level.

## 7. Metrics

- **McCabe complexity** = 1 + decision points. Python: `if/elif`, `for`, `async for`, `while`, conditional expression, `except`, `assert`, each extra boolean operand, each comprehension and its `if`s, `match` cases. JS/TS: `if`, loops, `catch`, ternary, non-default `switch` case, `&&`, `||`, `??`. Nested functions are measured separately.
- **Nesting**: deepest stack of compound statements.
- **SLOC**: lines containing at least one non-comment token (Python `tokenize`; Tree-sitter leaves for JS/TS).
- **Fan-in / fan-out**: distinct files importing / imported by a file (resolved imports and re-exports).
- **Hotspot score**: commits × max function complexity (labelled as a prioritisation aid, not a defect predictor).

## 8. Graph delivery

The browser never receives the full symbol graph of a large project. Folder level aggregates edges with counts and confidence mix; file and symbol levels are capped (default 350 most-connected nodes) and support focus + neighbourhood depth, folder prefix filters and drill-down. Edges carry relation ids; the inspector fetches evidence on demand.

## 9. Frontend

Server-rendered templates, no build step. JavaScript files: `app.js` (theme, job panel polling, global search, charts), `graph.js` (Code Map / Architecture / Universe), `explorer.js` (CodeMirror viewer), `er.js` (ER diagram), `city.js` (ES module, Three.js). No inline scripts (CSP `script-src 'self'`); data passes through `json_script` and `data-*` attributes.

## 10. Decisions

- Django 5.2 LTS (support to April 2028) rather than 6.x.
- CodeMirror 5 for read-only viewing (single prebuilt file, no bundler); Monaco would require a loader and workers.
- Cytoscape built-in layouts only (no ELK, whose licence is EPL/GPL).
- `vendor`, `node_modules`, virtualenvs and build outputs are excluded by default; users can override per project.
