"""Project discovery: safe file inventory, language detection, manifests, frameworks, entry points.

Never executes or imports project code. Reads files as bytes only.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import tomllib
from pathlib import Path

DEFAULT_EXCLUDES = [
    ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", "node_modules", "__pycache__",
    "dist", "build", ".next", ".nuxt", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", ".idea", ".vscode", "coverage", ".coverage", "htmlcov", "*.egg-info", ".parcel-cache",
    "target", "bower_components", ".turbo", ".svelte-kit", "out", "vendor",
]
MINIFIED_SUFFIXES = (".min.js", ".min.mjs", ".min.css", ".bundle.js", ".chunk.js")
MAX_FILE_BYTES_DEFAULT = 2 * 1024 * 1024

EXT_LANG = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "typescript",
    ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".go": "go", ".php": "php", ".cs": "csharp", ".rs": "rust", ".rb": "ruby", ".kt": "kotlin",
    ".swift": "swift", ".html": "html", ".htm": "html", ".css": "css", ".scss": "css",
    ".json": "json", ".toml": "toml", ".yaml": "yaml", ".yml": "yaml", ".md": "markdown",
    ".sql": "sql", ".sh": "shell", ".txt": "text", ".cfg": "config", ".ini": "config",
}
# Languages with an implemented analyzer. Everything else is inventoried, not analyzed.
ANALYZED_LANGUAGES = {"python", "javascript", "typescript"}
SOURCE_LANGUAGES = {"python", "javascript", "typescript", "java", "c", "cpp", "go", "php",
                    "csharp", "rust", "ruby", "kotlin", "swift"}

MANIFESTS = {
    "requirements.txt": "Python requirements", "pyproject.toml": "Python project (PEP 621)",
    "setup.py": "Python setup script", "setup.cfg": "Python setup config", "Pipfile": "Pipenv",
    "package.json": "npm package", "tsconfig.json": "TypeScript config", "manage.py": "Django management script",
    "pom.xml": "Maven", "build.gradle": "Gradle", "build.gradle.kts": "Gradle (Kotlin)", "go.mod": "Go module",
    "Cargo.toml": "Rust crate", "composer.json": "PHP Composer", "Gemfile": "Ruby Bundler",
    "Dockerfile": "Docker", "docker-compose.yml": "Docker Compose", "Makefile": "Make",
    "vite.config.ts": "Vite", "vite.config.js": "Vite", "webpack.config.js": "Webpack", "next.config.js": "Next.js",
}


def is_excluded(rel_parts: tuple[str, ...], patterns: list[str]) -> str | None:
    for part in rel_parts:
        for pat in patterns:
            if fnmatch.fnmatch(part, pat):
                return pat
    return None


def detect_language(path: str) -> str:
    p = Path(path)
    if p.name == "Dockerfile":
        return "docker"
    return EXT_LANG.get(p.suffix.lower(), "other")


def _is_binary(head: bytes) -> bool:
    return b"\x00" in head


def _looks_minified(data: bytes) -> bool:
    """Heuristic: long files whose average line length exceeds 300 characters."""
    if len(data) < 20000:
        return False
    lines = data.count(b"\n") + 1
    return len(data) / lines > 300


def inventory(root: str, excludes: list[str] | None = None, includes_override: list[str] | None = None,
              max_file_bytes: int = MAX_FILE_BYTES_DEFAULT, cancel=None) -> dict:
    """Walk the project without following symlinks outside the root.

    Returns {"files": [...], "excluded_dirs": [...], "skipped": [...]}.
    """
    root_p = Path(root).resolve()
    patterns = [p for p in (excludes if excludes is not None else DEFAULT_EXCLUDES)
                if p not in (includes_override or [])]
    files, excluded_dirs, skipped = [], [], []
    for dirpath, dirnames, filenames in os.walk(root_p, followlinks=False):
        if cancel and cancel():
            raise InterruptedError("cancelled")
        d = Path(dirpath)
        rel_dir = d.relative_to(root_p)
        keep = []
        for dn in sorted(dirnames):
            rel = (rel_dir / dn)
            pat = is_excluded(rel.parts[-1:], patterns)
            full = d / dn
            if full.is_symlink():
                skipped.append({"path": rel.as_posix(), "reason": "symlinked directory not followed"})
                continue
            if pat:
                excluded_dirs.append({"path": rel.as_posix(), "rule": pat})
                continue
            keep.append(dn)
        dirnames[:] = keep
        for fn in sorted(filenames):
            full = d / fn
            rel = (rel_dir / fn).as_posix()
            if fn.endswith((".pyc", ".pyo")):
                continue  # compiled bytecode is never source evidence
            if full.is_symlink():
                try:
                    target = full.resolve(strict=True)
                    target.relative_to(root_p)
                except (OSError, ValueError):
                    skipped.append({"path": rel, "reason": "symlink points outside the project"})
                    continue
                skipped.append({"path": rel, "reason": "symlink inside project (target analyzed directly)"})
                continue
            try:
                size = full.stat().st_size
            except OSError as e:
                skipped.append({"path": rel, "reason": f"unreadable: {e.__class__.__name__}"})
                continue
            lang = detect_language(fn)
            rec = {"path": rel, "language": lang, "size": size, "sha256": "", "status": "inventoried", "reason": ""}
            if size > max_file_bytes:
                rec["status"] = "skipped"; rec["reason"] = f"larger than {max_file_bytes} bytes"
            else:
                try:
                    data = full.read_bytes()
                except OSError as e:
                    rec["status"] = "skipped"; rec["reason"] = f"unreadable: {e.__class__.__name__}"
                    data = b""
                if data and _is_binary(data[:8192]):
                    rec["status"] = "skipped"; rec["reason"] = "binary file"
                elif lang in ("javascript", "typescript") and (fn.endswith(MINIFIED_SUFFIXES) or _looks_minified(data)):
                    rec["status"] = "skipped"; rec["reason"] = "minified or bundled build output (rename or remove the rule to analyze)"
                rec["sha256"] = hashlib.sha256(data).hexdigest() if data or size == 0 else ""
                head = data[:600].lower()
                rec["generated"] = any(m in head for m in (b"@generated", b"do not edit", b"auto-generated", b"autogenerated",
                                                            b"generated by django"))
                if rec["status"] == "inventoried":
                    rec["status"] = "pending" if lang in ANALYZED_LANGUAGES else (
                        "unsupported" if lang in SOURCE_LANGUAGES else "not_source")
                    if rec["status"] == "unsupported":
                        rec["reason"] = f"no {lang} analyzer implemented yet"
            files.append(rec)
    return {"files": files, "excluded_dirs": excluded_dirs, "skipped": skipped}


def read_text(root: str, rel: str) -> str:
    data = (Path(root) / rel).read_bytes()
    for enc in ("utf-8", "utf-8-sig"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


_JSONC_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.S)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def load_jsonc(text: str):
    """Parse JSON with comments and trailing commas (tsconfig style)."""
    stripped = _JSONC_COMMENT.sub(lambda m: m.group(1) or "", text)
    stripped = _TRAILING_COMMA.sub(r"\1", stripped)
    return json.loads(stripped)


def _req_names(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9_.\-]+)", line)
        if m:
            out.append(m.group(1))
    return out


def analyze_manifests(root: str, files: list[dict]) -> dict:
    """Detect manifests, declared dependencies, frameworks, entry points and directory roles."""
    paths = {f["path"] for f in files}
    found = []
    py_deps, js_deps = set(), set()
    frameworks = set()
    entry_points = []
    tsconfigs = {}
    package_jsons = {}
    for f in files:
        name = Path(f["path"]).name
        if name in MANIFESTS:
            found.append({"path": f["path"], "kind": MANIFESTS[name]})
        try:
            if name == "requirements.txt" or (name.startswith("requirements") and name.endswith(".txt")):
                py_deps.update(_req_names(read_text(root, f["path"])))
            elif name == "pyproject.toml":
                data = tomllib.loads(read_text(root, f["path"]))
                for dep in data.get("project", {}).get("dependencies", []) or []:
                    m = re.match(r"([A-Za-z0-9_.\-]+)", dep)
                    if m:
                        py_deps.add(m.group(1))
                poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}
                py_deps.update(k for k in poetry if k != "python")
                for script, target in (data.get("project", {}).get("scripts", {}) or {}).items():
                    entry_points.append({"path": f["path"], "kind": "console script", "detail": f"{script} = {target}"})
            elif name == "package.json":
                data = json.loads(read_text(root, f["path"]))
                package_jsons[f["path"]] = data
                for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                    js_deps.update((data.get(k) or {}).keys())
                main = data.get("main") or data.get("module")
                if isinstance(main, str):
                    base = Path(f["path"]).parent
                    entry_points.append({"path": (base / main).as_posix().lstrip("./"), "kind": "package.json main", "detail": main})
                if isinstance(data.get("bin"), dict):
                    for b, tgt in data["bin"].items():
                        entry_points.append({"path": (Path(f["path"]).parent / tgt).as_posix(), "kind": "package bin", "detail": b})
            elif name == "tsconfig.json":
                tsconfigs[f["path"]] = load_jsonc(read_text(root, f["path"]))
        except Exception as e:  # malformed manifest: report, continue
            found.append({"path": f["path"], "kind": f"unreadable manifest ({e.__class__.__name__})"})

    lower_py = {d.lower().replace("_", "-") for d in py_deps}
    if "django" in lower_py or any(Path(p).name == "manage.py" for p in paths):
        frameworks.add("Django")
    for fw, key in [("Flask", "flask"), ("FastAPI", "fastapi"), ("pytest", "pytest")]:
        if key in lower_py:
            frameworks.add(fw)
    for fw, key in [("React", "react"), ("Vue", "vue"), ("Angular", "@angular/core"), ("Express", "express"),
                    ("Next.js", "next"), ("Svelte", "svelte"), ("Vite", "vite"), ("Jest", "jest"), ("TypeScript", "typescript")]:
        if key in js_deps:
            frameworks.add(fw)

    for p in sorted(paths):
        name = Path(p).name
        if name == "manage.py":
            entry_points.append({"path": p, "kind": "Django manage.py", "detail": ""})
        elif name in ("wsgi.py", "asgi.py"):
            entry_points.append({"path": p, "kind": f"Django {name[:-3].upper()} application", "detail": ""})
        elif name in ("__main__.py", "main.py", "app.py", "index.js", "index.ts", "main.ts", "main.js", "server.js", "server.ts"):
            entry_points.append({"path": p, "kind": "conventional entry file", "detail": "named by convention, not verified"})

    dir_roles = {}
    for p in paths:
        parts = Path(p).parts
        for i, part in enumerate(parts[:-1]):
            low = part.lower()
            role = None
            if low in ("tests", "test", "__tests__", "spec", "specs"):
                role = "tests"
            elif low in ("docs", "doc", "documentation"):
                role = "documentation"
            elif low in ("src", "lib", "app", "apps", "packages"):
                role = "source"
            elif low in ("migrations",):
                role = "database migrations"
            elif low in ("static", "assets", "public"):
                role = "static assets"
            elif low in ("templates",):
                role = "templates"
            elif low in ("config", "settings", "conf"):
                role = "configuration"
            if role:
                dir_roles["/".join(parts[: i + 1])] = role

    return {
        "manifests": found, "python_dependencies": sorted(py_deps), "js_dependencies": sorted(js_deps),
        "frameworks": sorted(frameworks), "entry_points": entry_points, "tsconfigs": tsconfigs,
        "package_jsons": {k: {"name": v.get("name"), "main": v.get("main")} for k, v in package_jsons.items()},
        "directory_roles": dict(sorted(dir_roles.items())),
    }


def project_type(discovery: dict, lang_counts: dict) -> str:
    fws = discovery.get("frameworks", [])
    if "Django" in fws:
        return "Django web application"
    if "Next.js" in fws:
        return "Next.js application"
    if "React" in fws:
        return "React application"
    if "Express" in fws:
        return "Node.js (Express) service"
    if lang_counts:
        top = max(lang_counts, key=lang_counts.get)
        return f"{top.capitalize()} project"
    return "Unknown"
