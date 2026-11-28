"""Persistence for MANU Code Atlas (local SQLite)."""
from __future__ import annotations

from django.db import models
from django.utils import timezone


class Project(models.Model):
    SOURCE_CHOICES = [("zip", "ZIP upload"), ("path", "Local directory"), ("demo", "Demonstration fixture")]
    name = models.CharField(max_length=200)
    root_path = models.CharField(max_length=1024)
    source_kind = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    workspace = models.CharField(max_length=120, default="Default", db_index=True)
    excludes = models.JSONField(default=list, blank=True)       # empty list → default rules
    includes_override = models.JSONField(default=list, blank=True)
    is_demo = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.name

    @property
    def latest_scan(self):
        return self.scans.filter(status="succeeded").order_by("-number").first()


class Scan(models.Model):
    STATUS = [("queued", "Queued"), ("running", "Running"), ("succeeded", "Succeeded"), ("failed", "Failed"),
              ("cancelled", "Cancelled")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="scans")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=STATUS, default="queued", db_index=True)
    analyzer_version = models.CharField(max_length=20, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    stats = models.JSONField(default=dict, blank=True)
    coverage = models.JSONField(default=dict, blank=True)
    discovery = models.JSONField(default=dict, blank=True)
    cycles = models.JSONField(default=list, blank=True)
    routes = models.JSONField(default=list, blank=True)
    db_models = models.JSONField(default=list, blank=True)
    limitations = models.JSONField(default=list, blank=True)
    dead_code = models.JSONField(default=list, blank=True)
    duplicates = models.JSONField(default=list, blank=True)
    git = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        unique_together = [("project", "number")]
        ordering = ["-number"]

    def __str__(self):
        return f"{self.project.name} scan #{self.number}"

    @property
    def duration(self):
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


class FileRecord(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="files")
    path = models.CharField(max_length=1024)
    language = models.CharField(max_length=30, db_index=True)
    size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    loc = models.IntegerField(default=0)
    sloc = models.IntegerField(default=0)
    status = models.CharField(max_length=20, db_index=True)   # parsed|partial|failed|skipped|unsupported|not_source
    reason = models.CharField(max_length=300, blank=True)
    metrics = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["scan", "path"])]
        ordering = ["path"]

    def __str__(self):
        return self.path


class Symbol(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="symbols")
    file = models.ForeignKey(FileRecord, on_delete=models.CASCADE, related_name="symbols")
    kind = models.CharField(max_length=20, db_index=True)
    name = models.CharField(max_length=300, db_index=True)
    qualname = models.CharField(max_length=600)
    parent_qualname = models.CharField(max_length=600, blank=True)
    line = models.IntegerField()
    end_line = models.IntegerField()
    col = models.IntegerField(default=0)
    end_col = models.IntegerField(default=0)
    exported = models.BooleanField(default=False)
    decorators = models.JSONField(default=list, blank=True)
    bases = models.JSONField(default=list, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    meta = models.JSONField(default=dict, blank=True)
    body_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        indexes = [models.Index(fields=["scan", "name"]), models.Index(fields=["scan", "file", "qualname"])]
        ordering = ["file__path", "line"]

    def __str__(self):
        return f"{self.qualname} ({self.kind})"


class Relation(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="relations")
    kind = models.CharField(max_length=20, db_index=True)
    confidence = models.CharField(max_length=12, db_index=True)
    scope = models.CharField(max_length=10, default="internal")
    method = models.CharField(max_length=80)
    reason = models.TextField(blank=True)
    evidence = models.TextField(blank=True)
    src_file = models.ForeignKey(FileRecord, on_delete=models.CASCADE, related_name="out_relations")
    src_symbol = models.ForeignKey(Symbol, null=True, blank=True, on_delete=models.CASCADE, related_name="out_relations")
    dst_file = models.ForeignKey(FileRecord, null=True, blank=True, on_delete=models.CASCADE, related_name="in_relations")
    dst_symbol = models.ForeignKey(Symbol, null=True, blank=True, on_delete=models.CASCADE, related_name="in_relations")
    target_text = models.CharField(max_length=600, blank=True)
    line = models.IntegerField(default=0)
    col = models.IntegerField(default=0)
    dst_line = models.IntegerField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["scan", "kind"]), models.Index(fields=["scan", "confidence"])]


class Diagnostic(models.Model):
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="diagnostics")
    file = models.ForeignKey(FileRecord, on_delete=models.CASCADE, related_name="diagnostics")
    severity = models.CharField(max_length=12)
    code = models.CharField(max_length=40, blank=True)
    line = models.IntegerField(default=0)
    message = models.TextField()


class ParseCache(models.Model):
    """Per-file extraction keyed by content hash + analyzer version (incremental rescans)."""
    sha256 = models.CharField(max_length=64)
    language = models.CharField(max_length=30)
    analyzer_version = models.CharField(max_length=20)
    payload = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("sha256", "language", "analyzer_version")]


class Job(models.Model):
    STATUS = [("queued", "Queued"), ("running", "Running"), ("succeeded", "Succeeded"), ("failed", "Failed"),
              ("cancelled", "Cancelled")]
    kind = models.CharField(max_length=30)                # scan|git|docs|export
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="jobs", null=True)
    scan = models.ForeignKey(Scan, on_delete=models.SET_NULL, null=True, blank=True, related_name="jobs")
    params = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="queued", db_index=True)
    progress = models.IntegerField(default=0)
    message = models.CharField(max_length=300, blank=True)
    error = models.TextField(blank=True)
    cancel_requested = models.BooleanField(default=False)
    attempts = models.IntegerField(default=0)
    max_attempts = models.IntegerField(default=2)
    worker_pid = models.IntegerField(null=True, blank=True)
    heartbeat = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_active(self):
        return self.status in ("queued", "running")


class SavedLayout(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="layouts")
    name = models.CharField(max_length=120)
    view = models.CharField(max_length=40)
    params = models.JSONField(default=dict, blank=True)
    positions = models.JSONField(default=dict, blank=True)
    labels = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]


class Artifact(models.Model):
    """Generated documentation and exports stored under DATA_DIR/exports."""
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="artifacts")
    kind = models.CharField(max_length=20)       # docs-md|docs-html|json|csv|graphml
    filename = models.CharField(max_length=300)
    path = models.CharField(max_length=1024)
    size = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
