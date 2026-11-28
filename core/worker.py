"""Persistent local job runner (separate process: `manage.py atlas_worker`). No Redis/Celery.

Claiming is an atomic UPDATE on the SQLite job table, so several workers can run safely.
Crashed jobs (stale heartbeat) are re-queued until `max_attempts` is reached.
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from datetime import timedelta

from django.conf import settings

from django.db import close_old_connections
from django.utils import timezone

from .models import Job, Scan
from . import services, exporters

STALE_AFTER = timedelta(seconds=180)


def recover_stale():
    cutoff = timezone.now() - STALE_AFTER
    for job in Job.objects.filter(status="running", heartbeat__lt=cutoff):
        if job.attempts < job.max_attempts:
            Job.objects.filter(pk=job.pk, status="running").update(status="queued", message="re-queued after worker stopped responding")
        else:
            Job.objects.filter(pk=job.pk).update(status="failed", error="worker stopped responding; retry limit reached",
                                                 finished_at=timezone.now())
            if job.scan_id:
                Scan.objects.filter(pk=job.scan_id).update(status="failed", error="worker stopped responding")


def claim() -> Job | None:
    for job in Job.objects.filter(status="queued").order_by("created_at")[:5]:
        if job.cancel_requested:
            Job.objects.filter(pk=job.pk, status="queued").update(status="cancelled", finished_at=timezone.now())
            if job.scan_id:
                Scan.objects.filter(pk=job.scan_id).update(status="cancelled")
            continue
        n = Job.objects.filter(pk=job.pk, status="queued").update(
            status="running", started_at=timezone.now(), heartbeat=timezone.now(), worker_pid=os.getpid(),
            attempts=job.attempts + 1, message="started")
        if n == 1:
            return Job.objects.get(pk=job.pk)
    return None


def execute(job: Job) -> None:
    try:
        if job.kind == "scan":
            result = services.run_scan_job(job)
        elif job.kind == "export":
            result = exporters.run_export_job(job)
        else:
            raise ValueError(f"unknown job kind {job.kind}")
        Job.objects.filter(pk=job.pk).update(status="succeeded", progress=100, message="done", result=result,
                                             finished_at=timezone.now())
    except services.Cancelled:
        Job.objects.filter(pk=job.pk).update(status="cancelled", message="cancelled by user", finished_at=timezone.now())
        if job.scan_id:
            Scan.objects.filter(pk=job.scan_id).update(status="cancelled", finished_at=timezone.now())
    except Exception as e:
        tb = traceback.format_exc(limit=6)
        Job.objects.filter(pk=job.pk).update(status="failed", error=f"{e.__class__.__name__}: {e}\n{tb}"[:5000],
                                             message="failed", finished_at=timezone.now())
        if job.scan_id:
            Scan.objects.filter(pk=job.scan_id).update(status="failed", error=f"{e.__class__.__name__}: {e}",
                                                       finished_at=timezone.now())


HEARTBEAT_NAME = "worker.heartbeat"


def heartbeat_path():
    return settings.DATA_DIR / HEARTBEAT_NAME


def beat():
    """Touch the heartbeat file so the web server can tell a worker is alive."""
    try:
        heartbeat_path().write_text(f"{os.getpid()} {time.time():.0f}", encoding="ascii")
    except OSError:
        pass


def worker_alive(max_age: float = 20.0) -> bool:
    try:
        return time.time() - heartbeat_path().stat().st_mtime < max_age
    except OSError:
        return False


def log_error(where: str):
    """Record an unexpected worker error in DATA_DIR/logs/worker.log and on stderr."""
    text = f"[{timezone.now().isoformat()}] worker error in {where}:\n{traceback.format_exc()}\n"
    sys.stderr.write(text)
    try:
        d = settings.DATA_DIR / "logs"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "worker.log", "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def run_forever(poll: float = 1.0, once: bool = False):
    while True:
        if not once:
            beat()
        try:
            close_old_connections()
            recover_stale()
            job = claim()
        except Exception:
            # e.g. "database is locked" while another process writes: log, wait, try again.
            if once:
                raise
            log_error("polling")
            close_old_connections()
            time.sleep(min(10.0, poll * 3))
            continue
        if job is not None:
            execute(job)
            if once:
                return True
            continue
        if once:
            return False
        time.sleep(poll)


def run_pending():
    """Process every queued job synchronously (used by tests and `atlas_worker --drain`)."""
    while run_forever(once=True):
        pass
