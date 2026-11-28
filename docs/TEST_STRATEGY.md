# Test strategy

Run: `python -m pytest` (69 tests, about 2 seconds). Tests use a temporary data folder automatically and never touch `atlas_data/`.

| Suite | File | What it proves |
|---|---|---|
| Extractors | `tests/test_engine_extractors.py` | Python and JS/TS symbols, locations, decorators, bases, imports, exports, calls, McCabe values, Django URL/model facts, syntax errors reported (failed / partial) |
| Fixture regression | `tests/test_engine_fixture.py` | every relationship planted in `tests/fixtures/atlas_demo` is found with the expected confidence; intentionally broken references come back **unresolved**; dynamic imports are listed; both cycles found (and only those); Django routes and model relations; unused-code candidates include the planted ones and exclude used code; duplicates; generated files; minified skipping; root-package imports; cache round-trip gives identical relations |
| Import safety | `tests/test_importer.py` | ZIP traversal / absolute / symlink / encrypted rejection, size limits, invalid archives, path validation, allowed roots, `safe_join`, symlinks outside the project not followed |
| Web & workflows | `tests/test_web.py` | token gate, CSRF enforcement, security headers, import → worker scan → every page renders, graph / inspector / evidence / source / search / city APIs, layouts, impact risk and paths, rescan with cache reuse and scan comparison (added, removed, modified symbols), exports and documentation contents, artifact access control, job cancel and retry, failed-scan reporting, ZIP upload end to end, Git history with co-change and no author names |

## Fixture (`tests/fixtures/atlas_demo`)
A small Django project (`shop`, `catalog`), a TypeScript/React front end with `tsconfig` path aliases, re-export chains, CommonJS, interfaces, class hierarchies, two import cycles (Python and TS), recursion, duplicates, a generated migration, a Python file with a syntax error, a TS file with a partial parse, dynamic imports and several intentionally unresolved references. It is labelled as demonstration data wherever it appears.

## Browser checks
During development every page was loaded in headless Chromium (Playwright) with zero JavaScript errors, and node/edge inspection, double-click focus, architecture presets, saved layouts and global search were exercised. These browser checks are scripts outside the pytest suite.

## Real-code smoke tests
The engine was run on Django 5.2's own source (906 Python files analyzed in about 4 seconds, 68 MB peak memory during an earlier run) and on this repository.
