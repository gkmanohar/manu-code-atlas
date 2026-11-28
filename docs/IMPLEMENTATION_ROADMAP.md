# Implementation roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 Foundation | Django app, projects, SQLite, ZIP/path import, discovery, language detection, Command Center, design system | **done** |
| 2 Source analysis | Python AST analyzer, Tree-sitter JS/TS, symbol extraction, import resolution, relation model, persistence, parse cache | **done** |
| 3 Visual exploration | Code Map, Project Universe, Code Explorer, Symbol Search, source navigation, dependency visualization | **done** |
| 4 Intelligence | dependency analysis, cycles, impact analyzer, complexity metrics, unused-code candidates, hotspots | **done** |
| 5 Architecture & advanced | architecture diagrams, Django route map, Django model ER, scan comparison, Git intelligence, living documentation | **done** (Django only for routes/ORM) |
| 6 Advanced visualization | 3D Codebase City, filters, clustering (folder aggregation), saved layouts | **done** (no automatic community clustering) |
| 7 Language expansion | Java, C, C++, Go, PHP, C#, Rust | **not started** — inventoried only |
| 8 Stability & delivery | regression tests, security tests, docs | **done**; Windows installer **not started** |

## Next steps (priority order)
1. **Java and Go analyzers** with Tree-sitter grammars (`tree-sitter-java`, `tree-sitter-go`, MIT). Same `FileAnalysis` contract; add fixture folders and regression tests before enabling them in `ANALYZERS`.
2. **Flask / FastAPI / Express route mapping** next to `django_routes`.
3. **SQLAlchemy model detection** next to `django_models`.
4. **Type-aware call resolution for Python** (local variable assignments of project classes, e.g. `calc = PriceCalculator(); calc.total()`), labelled `high`.
5. **Windows packaging**: PyInstaller one-folder build of `atlas_serve`, optional PyWebView window.
6. **Near-duplicate detection** (token shingling) and community clustering for very large graphs.
7. **Optional local AI explanations** (disabled by default; local model provider only).
