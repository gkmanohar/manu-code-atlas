# CLAUDE.md — handoff notes for MANU Code Atlas

## Run
```
pip install -r requirements-dev.txt
python -m pytest                 # must stay green (69 tests)
python manage.py atlas_demo      # demo project from tests/fixtures/atlas_demo
python manage.py atlas_serve     # http://127.0.0.1:8642/?token=...
```
WhiteNoise caches static files at startup: restart `atlas_serve` after editing JS/CSS (or set `ATLAS_DEBUG=1`).

## Layout
- `engine/` — pure analysis (no Django). `pipeline.run()` is the entry point. Add a language by writing `lang_<x>.py` returning `FileAnalysis`, registering it in `pipeline.ANALYZERS` and `discovery.ANALYZED_LANGUAGES`, extending `Resolver.run`, adding `LANGUAGE_CAPABILITIES`, and adding fixtures + regression tests first.
- `core/` — Django app: `models.py`, `services.py` (scan job + persistence), `insights.py` (graph, impact, compare, hotspots), `exporters.py`, `worker.py`, `importer.py`, `views.py`, `middleware.py` (token gate, CSP).
- `templates/`, `static/js/` (`app.js`, `graph.js`, `explorer.js`, `er.js`, `city.js`), `static/css/atlas.css`, `static/vendor/`.
- Bump `engine.model.ANALYZER_VERSION` whenever extraction output changes (invalidates the parse cache).

## Rules
- Never execute or import analyzed code. Never add network calls or CDN assets.
- Every relation needs evidence, method, reason and a confidence class from `docs/ARCHITECTURE.md` §5.
- Do not drop unresolved items; store or count them and surface them in Coverage.
- Keep views thin; no inline `<script>` (CSP).

## Status
Phases 1–6 and 8 (except installer) are done; see `docs/MODULE_STATUS.md` and `docs/IMPLEMENTATION_ROADMAP.md` for next steps (Java/Go analyzers first).

## Design system ("Soft Glass")
- Tokens live at the top of `static/css/atlas.css` for `[data-theme=light]` (default) and `[data-theme=dark]`. Use the variables (`--glass*`, `--solid*`, `--rim`, `--sep*`, `--text`, `--muted`, `--faint`, `--accent`, `--cta-1/2`, `--c1..c8`, confidence colours) instead of hex values.
- Shell surfaces (sidebar, top bar, main panel, jobs drawer) use `backdrop-filter`; cards inside them do not, to keep painting cheap. Graph, explorer and city pages use `.main.flush` with a near-solid background so canvas redraws stay smooth.
- Chart.js, Cytoscape (graph.js, er.js) and three.js (city.js) read colours from the CSS variables and re-style on the `atlas:theme` event.
- Icons and illustrations are inline SVG in `templates/icons.html` (`logo`, `art`, and stroke icons). Font: Plus Jakarta Sans (bundled, OFL).

### Design system: Atlas Glass (v5, current)
- Frosted panels float on a defocused room backdrop (`static/img/bg-*.jpg`, source in `tools/backdrop/`). Dark is the default theme.
- Shell: glass icon rail (labels show on hover and keyboard focus via `data-label`), top bar of glass pills, floating project dock with the jobs pill at the bottom right.
- Depths: `--glass` (cards, rail, dock; blurred, lit edge from `:after` gradient mask), `--tile` (inside cards, never blurred), `--pop` (menus, tooltips).
- Colour: orange (`--o1/--o2`) for actions and the one highlighted value; violet (`--v1/--v2`) for data; green, amber and red for status only.
- Widgets: `.ic` gradient icon chips (`ic-o/-v/-r/-g/-glass`), `.tubes` bar chart with `.bub` value bubble, `.dial` 270-degree gauge, `.donut`, `.modes` tiles, `.lrow` list rows.
- `static/css/atlas.css` = base component library + one v5 layer. Old override layers were removed; a backup of v4 is not kept in the repo.

### Deployment and robustness (current)
- `ATLAS_READ_ONLY=1` (Vercel, via `atlas_site/wsgi.py`): `/` shows the landing page, `ReadOnlyMiddleware` refuses every non-GET request, changing controls are hidden (`read_only` in templates), no token.
- `deploy/build_vercel.py` rebuilds `deploy/demo.sqlite3`, `deploy/demo_exports/` and `public/static/`. Rerun after static or scanner changes.
- Full app: `Dockerfile` + `render.yaml`; env `ATLAS_ACCESS_TOKEN`, `ATLAS_ALLOWED_HOSTS`, `ATLAS_CSRF_TRUSTED_ORIGINS`, `ATLAS_SECRET_KEY`, `ATLAS_BEHIND_PROXY`.
- `core/relocate.py` repairs demo, ZIP-project and export paths after the folder moved; called by `atlas_serve` and `atlas_site/wsgi.py`.
- Worker: survives polling errors (logs to `DATA_DIR/logs/worker.log`), writes `worker.heartbeat`; `atlas_serve` restarts dead workers; `/jobs/api/` reports `worker`.
- Waiting page (`_no_scan_inline.html`, `[data-scan-wait]` in app.js) polls progress and reloads when the scan finishes.
- Landing page `/welcome/` (`core/landing.html`), opening animation `_intro.html` (once per session, `sessionStorage['atlas-intro']`).
- Query integers go through `views._int()`; never call `int(request.GET[...])` directly.
