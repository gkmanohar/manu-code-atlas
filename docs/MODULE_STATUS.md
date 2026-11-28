# Module status (verified by tests unless noted)

| Module | Status | Notes |
|---|---|---|
| A Command Center | complete | all numbers come from the scan record |
| B Project Universe | complete | folder depth 1–3 |
| C Code Map | complete | folder/file/symbol levels, focus, filters, drill-down, export, saved layouts, scan diff |
| D Code Explorer | complete | CodeMirror read-only, relation markers, outline, diagnostics |
| E Symbol Explorer | complete | exact/prefix/substring/fuzzy |
| F Dependency Intelligence | complete | closures, cycles, coupling, unresolved imports |
| G Change Impact Analyzer | complete | file, folder and symbol targets; documented risk rules |
| H Architecture Generator | complete | package, module, class, call, Django components; labels; export |
| I Code Quality | complete | McCabe, nesting, length, params, SLOC, coupling, chains, exact clones |
| J Unused code | complete | candidates only, with reasons and caveats |
| K Hotspots | complete | needs a local Git clone |
| L API Route Map | partial | Django only |
| M Database Relationships | partial | Django models only; not verified against a live DB |
| N Project Comparison | complete | file hashes + symbol structural hashes + relation identity |
| O Living Documentation | complete | Markdown, HTML with SVG; PDF via browser print |
| P Codebase City | complete | optional |
| Languages: Python, JS, TS | supported | tested |
| Languages: Java, C, C++, Go, PHP, C#, Rust | not implemented | inventoried only |
| Windows packaging | not implemented | `run_atlas.bat` launcher provided |
