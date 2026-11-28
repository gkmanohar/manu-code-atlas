# MANU Code Atlas

**Understand your code. Visualize your architecture. Engineer with confidence.**

A local-first software intelligence web application built with Django and Python. Import a project (ZIP or local folder) and Atlas turns its source code into evidence-backed dependency graphs, architecture diagrams, impact reports, quality metrics and documentation. Every relationship it shows links back to the exact source line that established it.

- No cloud, no paid APIs, no telemetry. Imported code is **read, never executed**.
- Python, JavaScript and TypeScript are analyzed today. Other languages are inventoried but not analyzed (see *Language support*).
- Static analysis cannot see everything. Atlas reports what it could not resolve instead of hiding it.

## Online

- **Vercel:** a read-only demo with the landing page. See [docs/DEPLOY.md](docs/DEPLOY.md).
- **Render or any Docker host:** the full app behind an access token. Same guide.

## Quick start

Requires Python 3.12+ (tested on 3.13) and, optionally, `git` for history features.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py atlas_demo             # optional: adds the demo project
python manage.py atlas_serve            # or run_atlas.bat / ./run_atlas.sh
```

`atlas_serve` migrates the local SQLite database, starts a background worker process and serves the app on `http://127.0.0.1:8642`. It prints a URL containing a one-time **access token** and opens your browser. Visit that URL once per browser; without the token every page answers 403, which protects your projects from other local programs and from web pages.

Try it on the bundled synthetic fixture (clearly labelled as demo data):

```bash
python manage.py atlas_demo
```

Options: `--port`, `--workers N`, `--no-browser`, `--rotate-token`. Data lives in `./atlas_data` (override with `ATLAS_DATA_DIR`).

## What it does

| Area | What you get |
|---|---|
| Import | ZIP upload (path-traversal, symlink, encrypted-entry and zip-bomb protection) or a local directory / Git clone, read in place; workspaces; rescans; exclusion rules |
| Discovery | languages, frameworks (Django, React, Express …), manifests, entry points, directory roles, declared dependencies |
| Analysis engine | Python `ast`; Tree-sitter for JS/TS; symbol tables; import resolution (relative, packages, `tsconfig` paths, re-export chains); calls; inheritance; Django URLs and models |
| Evidence | every relation stores source file/line, target, kind, analysis method, confidence class (verified / high / low / unresolved), reason and the source line |
| Command Center | real counts from the scan, coverage, confidence mix, hubs, complex functions, Git status, scan history |
| Project Universe | folders by size and language, entry points, folder-level dependency map |
| Code Map | Cytoscape graph at folder, file or symbol level; aggregation; focus + neighbourhood depth; filters by relation, confidence, language; drill-down; incoming/outgoing highlight; inspector with evidence; PNG/JSON export; saved layouts; scan-to-scan diff overlay |
| Code Explorer | file tree, CodeMirror viewer with relation markers per line, outline, imports/importers, diagnostics; graph ↔ source navigation |
| Symbol Search | exact, prefix, substring and fuzzy search; definition, callers, dependencies, members |
| Dependencies | direct and transitive closures, cycles (Tarjan SCC), coupling, external packages, unresolved imports |
| Impact Analysis | reverse traversal from a file, folder or symbol; dependency paths with evidence; documented risk rules; unknowns listed |
| Architecture | package, module, class-relationship, call-graph and Django component diagrams; custom labels; save and export |
| Code Quality | McCabe complexity, nesting, length, parameters, SLOC, coupling, deepest chains, exact structural duplicates |
| Unused Code | candidate functions, classes, imports and files, each with reasons and caveats; never deletes anything |
| Git Intelligence | hotspots (commits × complexity) and co-change pairs from `git log`; contributor counts only |
| API Mapping | Django `urlpatterns` followed from `ROOT_URLCONF` through `include()` to view functions and classes |
| Data Models | Django models, fields and relations as an ER diagram (source-derived, not verified against a database) |
| Compare Scans | added/removed/changed files, symbols (structural hash), relations, cycles and folder-level edges |
| Documentation | Markdown and HTML architecture document with an SVG diagram; JSON, CSV and GraphML exports |
| Codebase City | optional Three.js 3D view built only from measured values |

## Language support

| Language | Status |
|---|---|
| Python | supported, tested (CPython `ast`) |
| JavaScript / JSX | supported, tested (Tree-sitter) |
| TypeScript / TSX | supported, tested (Tree-sitter + `tsconfig.json` resolution) |
| Java, C, C++, Go, PHP, C#, Rust, Ruby, Kotlin, Swift | **inventoried only**: counted and viewable, not analyzed |

The in-app *Language Support* page lists exactly what each analyzer extracts, resolves and cannot resolve.

## Known limitations

- Static analysis does not observe runtime behaviour: dependency injection, plugin discovery, monkey-patching, reflection and framework auto-registration may create relationships Atlas cannot show. Those constructs are counted and listed under *Analysis Coverage*.
- Calls on objects whose type is unknown (`obj.method()`) are counted, not drawn as edges.
- CommonJS `module.exports` assignments are not modelled; `require()` bindings resolve to the file only.
- Route mapping covers Django only. ORM analysis covers Django models only.
- Duplicate detection finds exact structural clones only.
- PDF output: open the HTML document and print to PDF (no PDF engine is bundled).
- No Windows installer yet; run with `run_atlas.bat`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest            # 69 tests: extractors, fixture regression, importer safety, web workflows, worker, Git
```

## Documentation

`docs/ARCHITECTURE.md` · `docs/SECURITY.md` · `docs/TEST_STRATEGY.md` · `docs/IMPLEMENTATION_ROADMAP.md` · `docs/MODULE_STATUS.md` · `DEPENDENCIES.md` · `LICENSES.md` · `THIRD_PARTY_NOTICES` · `CLAUDE.md` (handoff notes for continuing development)
