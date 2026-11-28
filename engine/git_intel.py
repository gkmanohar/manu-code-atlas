"""Read-only Git history analysis.

Runs the local `git` binary with an argument list (never a shell), with options that prevent
repository configuration from launching helper programs (fsmonitor, pager, hooks, textconv).
Contributor names and e-mails are never returned; only per-file contributor *counts*.
"""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
from collections import Counter, defaultdict

SAFE_ARGS = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
             "-c", "diff.external=", "--no-pager"]


def _git(root: str, *args: str, timeout: int = 60) -> str:
    exe = shutil.which("git")
    if not exe:
        raise RuntimeError("git executable not found on PATH")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    p = subprocess.run([exe, *SAFE_ARGS, "-C", root, *args], capture_output=True, text=True, timeout=timeout,
                       env=env, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300] or f"git exited with {p.returncode}")
    return p.stdout


def is_repo(root: str) -> bool:
    return os.path.isdir(os.path.join(root, ".git"))


def status(root: str) -> dict:
    if not is_repo(root):
        return {"available": False, "reason": "not a Git repository (.git directory not present)"}
    try:
        head = _git(root, "rev-parse", "--short", "HEAD").strip()
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        dirty = _git(root, "status", "--porcelain", "--untracked-files=no").strip()
        count = int(_git(root, "rev-list", "--count", "HEAD").strip() or 0)
        return {"available": True, "head": head, "branch": branch, "modified_files": len(dirty.splitlines()) if dirty else 0,
                "commits": count}
    except Exception as e:
        return {"available": False, "reason": str(e)}


def history(root: str, max_commits: int = 2000, max_files_per_commit: int = 40) -> dict:
    """Per-file change counts, last change time, contributor counts and co-change pairs."""
    if not is_repo(root):
        return {"available": False, "reason": "not a Git repository"}
    try:
        out = _git(root, "log", f"-n{max_commits}", "--no-color", "--no-renames", "--name-only",
                   "--pretty=format:@@%H|%at|%aN", timeout=120)
    except Exception as e:
        return {"available": False, "reason": str(e)}
    commits = []
    cur = None
    for line in out.splitlines():
        if line.startswith("@@"):
            h, ts, author = line[2:].split("|", 2)
            cur = {"hash": h[:10], "ts": int(ts), "author": author, "files": []}
            commits.append(cur)
        elif line.strip() and cur is not None:
            cur["files"].append(line.strip())
    changes = Counter()
    last = {}
    authors = defaultdict(set)
    pairs = Counter()
    skipped_large = 0
    for c in commits:
        for f in c["files"]:
            changes[f] += 1
            last.setdefault(f, c["ts"])
            authors[f].add(c["author"])
        if len(c["files"]) > max_files_per_commit:
            skipped_large += 1
            continue
        for a, b in itertools.combinations(sorted(set(c["files"])), 2):
            pairs[(a, b)] += 1
    files = [{"path": f, "commits": n, "last_change": last[f], "contributors": len(authors[f])} for f, n in changes.most_common()]
    co = [{"a": a, "b": b, "together": n,
           "ratio": round(n / min(changes[a], changes[b]), 2)} for (a, b), n in pairs.most_common(200) if n >= 2]
    return {"available": True, "commits_analyzed": len(commits), "max_commits": max_commits, "files": files,
            "co_changes": co, "large_commits_ignored_for_pairs": skipped_large,
            "first_ts": commits[-1]["ts"] if commits else None, "last_ts": commits[0]["ts"] if commits else None}
