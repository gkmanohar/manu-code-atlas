"""Application services: run scans, persist results, query helpers. Views call these; never the engine directly."""
from __future__ import annotations

import json
import time
from collections import defaultdict

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from engine import git_intel, pipeline
from engine.model import ANALYZER_VERSION

from .models import Diagnostic, FileRecord, Job, ParseCache, Project, Relation, Scan, Symbol


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- jobs
def enqueue(kind: str, project: Project, scan: Scan | None = None, **params) -> Job:
    return Job.objects.create(kind=kind, project=project, scan=scan, params=params)


def start_scan(project: Project) -> Job:
    last = project.scans.order_by("-number").first()
    scan = Scan.objects.create(project=project, number=(last.number + 1) if last else 1, status="queued")
    return enqueue("scan", project, scan)


def active_job_for(project: Project):
    return project.jobs.filter(status__in=("queued", "running")).first()


# --------------------------------------------------------------------------- scan execution (worker side)
def run_scan_job(job: Job):
    scan = job.scan
    project = job.project
    scan.status = "running"
    scan.started_at = timezone.now()
    scan.save(update_fields=["status", "started_at"])
    last_beat = [0.0]

    def progress(pct, msg):
        now = time.time()
        if now - last_beat[0] > 0.5 or pct >= 96:
            Job.objects.filter(pk=job.pk).update(progress=pct, message=msg[:300], heartbeat=timezone.now())
            last_beat[0] = now

    def cancelled():
        return Job.objects.filter(pk=job.pk, cancel_requested=True).exists()

    def cache_get(sha, lang, ver):
        row = ParseCache.objects.filter(sha256=sha, language=lang, analyzer_version=ver).only("payload").first()
        return row.payload if row else None

    def cache_put(sha, lang, ver, payload):
        ParseCache.objects.get_or_create(sha256=sha, language=lang, analyzer_version=ver, defaults={"payload": payload})

    from pathlib import Path
    if not Path(project.root_path).is_dir():
        raise FileNotFoundError(f"project directory not found: {project.root_path}")
    try:
        result = pipeline.run(project.root_path, excludes=project.excludes or None,
                              max_file_bytes=settings.ATLAS_MAX_FILE_BYTES, cache_get=cache_get, cache_put=cache_put,
                              progress=progress, cancel=cancelled)
    except InterruptedError:
        raise Cancelled()
    progress(97, "Saving analysis")
    persist(scan, result)
    progress(99, "Reading Git history")
    try:
        scan.git = {"status": git_intel.status(project.root_path), "history": git_intel.history(project.root_path)}
    except Exception as e:  # never fail a scan because of Git
        scan.git = {"status": {"available": False, "reason": str(e)}}
    scan.status = "succeeded"
    scan.finished_at = timezone.now()
    scan.save()
    project.save(update_fields=["updated_at"])
    return {"scan": scan.pk, "coverage": result.coverage}


@transaction.atomic
def persist(scan: Scan, result) -> None:
    scan.analyzer_version = ANALYZER_VERSION
    scan.stats = result.stats
    scan.coverage = result.coverage
    scan.discovery = result.discovery
    scan.cycles = result.cycles
    scan.routes = result.routes
    scan.db_models = result.db_models
    scan.limitations = result.limitations[:5000]
    scan.dead_code = result.dead_code
    scan.duplicates = result.duplicates
    scan.save()

    frs = []
    for f in result.files:
        fa = result.analyses.get(f["path"])
        frs.append(FileRecord(scan=scan, path=f["path"], language=f["language"], size=f["size"], sha256=f["sha256"],
                              loc=f.get("loc", 0) or 0, sloc=fa.sloc if fa else 0, status=f["status"],
                              reason=f.get("reason", "")[:300], metrics=f.get("metrics", {})))
    FileRecord.objects.bulk_create(frs, batch_size=500)
    file_ids = dict(FileRecord.objects.filter(scan=scan).values_list("path", "id"))

    syms = []
    for path, fa in result.analyses.items():
        fid = file_ids[path]
        for s in fa.symbols:
            syms.append(Symbol(scan=scan, file_id=fid, kind=s.kind, name=s.name[:300], qualname=s.qualname[:600],
                               parent_qualname=(s.parent or "")[:600], line=s.line, end_line=s.end_line, col=s.col,
                               end_col=s.end_col, exported=s.exported, decorators=s.decorators, bases=s.bases + s.implements,
                               metrics=s.metrics, meta=s.meta, body_hash=s.body_hash))
    Symbol.objects.bulk_create(syms, batch_size=1000)
    sym_ids = {(fp, q): sid for sid, fp, q in Symbol.objects.filter(scan=scan).values_list("id", "file__path", "qualname")}
    # module-level qualnames for class-qualified names that may not exist (e.g. db relation by name)

    rels = []
    for r in result.relations:
        src_fid = file_ids.get(r["src_path"])
        if src_fid is None:
            continue
        rels.append(Relation(scan=scan, kind=r["kind"], confidence=r["confidence"], scope=r["scope"], method=r["method"][:80],
                             reason=r["reason"], evidence=r["evidence"][:500], src_file_id=src_fid,
                             src_symbol_id=sym_ids.get((r["src_path"], r["src_symbol"])) if r.get("src_symbol") else None,
                             dst_file_id=file_ids.get(r["dst_path"]) if r.get("dst_path") else None,
                             dst_symbol_id=sym_ids.get((r["dst_path"], r["dst_symbol"])) if r.get("dst_symbol") else None,
                             target_text=(r.get("target_text") or "")[:600], line=r["line"], col=r.get("col", 0),
                             dst_line=r.get("dst_line")))
    Relation.objects.bulk_create(rels, batch_size=1000)

    diags = []
    for path, fa in result.analyses.items():
        for d in fa.diagnostics:
            diags.append(Diagnostic(scan=scan, file_id=file_ids[path], severity=d.severity, code=d.code, line=d.line,
                                    message=d.message[:1000]))
    Diagnostic.objects.bulk_create(diags, batch_size=1000)


# --------------------------------------------------------------------------- read helpers
def relation_dicts(scan: Scan, kinds=None, min_conf=None):
    qs = Relation.objects.filter(scan=scan)
    if kinds:
        qs = qs.filter(kind__in=kinds)
    rows = qs.values("id", "kind", "confidence", "scope", "src_file__path", "src_symbol__qualname", "dst_file__path",
                     "dst_symbol__qualname", "target_text", "line", "dst_line", "method", "reason", "evidence")
    out = []
    for r in rows:
        out.append({"id": r["id"], "kind": r["kind"], "confidence": r["confidence"], "scope": r["scope"],
                    "src_path": r["src_file__path"], "src_symbol": r["src_symbol__qualname"],
                    "dst_path": r["dst_file__path"], "dst_symbol": r["dst_symbol__qualname"],
                    "target_text": r["target_text"], "line": r["line"], "dst_line": r["dst_line"],
                    "method": r["method"], "reason": r["reason"], "evidence": r["evidence"]})
    return out


def file_status_counts(scan: Scan):
    counts = defaultdict(int)
    for st in FileRecord.objects.filter(scan=scan).values_list("status", flat=True):
        counts[st] += 1
    return dict(counts)


def dump_json(obj) -> str:
    return json.dumps(obj, default=str)
