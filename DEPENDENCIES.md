# Dependencies

Checked against PyPI and the npm registry on 2026-11-28. No dependency needs network access at runtime, telemetry, an account or a paid plan.

## Python (runtime)

| Package | Version | Licence | Purpose | Network | Cost | Maintenance (last release seen) |
|---|---|---|---|---|---|---|
| Django | 5.2.19 | BSD-3-Clause | web framework, ORM, templates | none | none | 2026-11 (LTS to 2028-04) |
| tree-sitter | 0.27.0 | MIT | parser runtime | none | none | 2026-11 |
| tree-sitter-javascript | 0.25.0 | MIT | JS/JSX grammar | none | none | 2025-09 |
| tree-sitter-typescript | 0.23.2 | MIT | TS/TSX grammars | none | none | 2024-11 (stable) |
| waitress | 3.0.2 | ZPL-2.1 | local WSGI server | loopback only | none | 2024-11 (stable) |
| whitenoise | 6.12.0 | MIT | static file serving | none | none | 2026-02 |
| Markdown | 3.11.4 | BSD-3-Clause | HTML documentation | none | none | 2026-11 |

## Python (development)

| Package | Version | Licence | Purpose |
|---|---|---|---|
| pytest | 9.2.0 | MIT | tests |
| pytest-django | 4.14.0 | BSD-3-Clause | Django test integration |
| playwright | 1.65.2 | Apache-2.0 | optional browser smoke tests |

## Bundled front-end assets (`static/vendor/`, served locally)

| Library | Version | Licence | Purpose |
|---|---|---|---|
| Cytoscape.js | 3.35.0 | MIT | graphs |
| CodeMirror | 5.65.21 | MIT | source viewer |
| Chart.js | 4.6.2 | MIT | charts |
| three.js (+ OrbitControls) | 0.187.0 | MIT | optional 3D city |
| Plus Jakarta Sans, JetBrains Mono (Fontsource) | 5.3.0 | OFL-1.1 | fonts |

## External tools (optional)

| Tool | Used for | Required? |
|---|---|---|
| `git` | history, hotspots, co-change | optional; features show "not available" without it |

## Rejected

| Candidate | Reason |
|---|---|
| Celery / Redis / RabbitMQ | not needed; jobs run from SQLite |
| Monaco Editor | needs AMD loader and web workers; CodeMirror 5 is enough for read-only viewing |
| ELK (elkjs) | EPL-2.0 / GPL-3.0 |
| Any CDN | breaks offline use and privacy |


- `static/img/bg-dark.jpg`, `static/img/bg-light.jpg`: backdrop images rendered locally from a three.js scene in `tools/backdrop/`. No third-party image content.
