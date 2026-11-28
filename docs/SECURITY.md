# Security and privacy

MANU Code Atlas may read confidential repositories. The design assumes imported code, archives and Git history are **untrusted input**.

## Never executes project code
- Python is parsed with `ast.parse`; JS/TS with Tree-sitter. No import, `eval`, build, install, test run or script execution.
- `git` is invoked read-only (`log`, `status`, `rev-parse`) with an argument list (no shell), `-c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat -c diff.external=`, `--no-pager`, `GIT_*` environment variables stripped, `GIT_TERMINAL_PROMPT=0`, a timeout, and no stdin.

## Import safety
- ZIP: streamed to disk with a size cap; entry-count cap; total-uncompressed cap; per-entry ratio check while extracting; absolute paths, `..`, drive letters, symlink entries and encrypted entries are skipped and reported; every target path is resolved and must stay inside the project folder.
- Local folders: must exist, cannot be a filesystem root or the Atlas data folder, and can be restricted with `ATLAS_ALLOWED_ROOTS`.
- The walker never follows symlinked directories; file symlinks pointing outside the project are skipped. Files over 2 MB, binaries and minified bundles are skipped and listed.
- Source viewing re-checks that the requested file resolves inside the project root.

## Local server
- Binds to `127.0.0.1` by default; binding elsewhere prints a warning.
- Access token: random, stored in the data folder with `0600` permissions, required once per browser session (`?token=`); otherwise 403. Protects against other local programs and DNS-rebinding pages. `ALLOWED_HOSTS` is limited to loopback names.
- CSRF protection on every POST (including JSON layout saves); `SameSite=Strict` cookies; `HttpOnly` session cookie.
- Content Security Policy `default-src 'self'; script-src 'self'` (no inline scripts), `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, strict referrer policy.
- Upload and request size limits. Generated HTML documents are served with a sandboxing CSP.
- Exports: CSV cells starting with `= + - @` are prefixed to prevent spreadsheet formula injection. Artifact downloads are checked to belong to the project and to live under the exports folder.

## Privacy
- No telemetry, analytics, update checks or remote fonts/scripts. Every asset is bundled.
- Git views show per-file contributor **counts**, never names or e-mails.

## Not covered
- Same-user malware can read the token file or the SQLite database. Use OS account separation for hostile environments.
- The app has no multi-user accounts; it is a single-user local tool. Do not expose it on a network.
