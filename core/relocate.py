"""Repair project paths after Atlas or its data folder was moved (new download, renamed folder, Vercel /var/task)."""
from pathlib import Path

from django.conf import settings

from .models import Project

DEMO_FIXTURE = Path(settings.BASE_DIR) / "tests" / "fixtures" / "atlas_demo"


def relocate_projects() -> int:
    """Point demo and uploaded-ZIP projects at their current location. Returns the number of projects fixed."""
    fixed = 0
    store = (settings.DATA_DIR / "projects").resolve()
    for p in Project.objects.only("id", "root_path", "is_demo", "source_kind"):
        if Path(p.root_path).is_dir():
            continue
        new = None
        if p.is_demo and DEMO_FIXTURE.is_dir():
            new = DEMO_FIXTURE
        else:
            parts = Path(p.root_path.replace("\\", "/")).parts
            if "projects" in parts:  # .../<old data dir>/projects/<id>/... -> <current data dir>/projects/<id>/...
                tail = parts[len(parts) - 1 - parts[::-1].index("projects") + 1:]
                cand = store.joinpath(*tail) if tail else None
                if cand and cand.is_dir():
                    new = cand
        if new:
            Project.objects.filter(pk=p.pk).update(root_path=str(new))
            fixed += 1
    return fixed


def relocate_artifacts() -> int:
    """Point export records at DATA_DIR/exports after the data folder moved."""
    from .models import Artifact
    store = (settings.DATA_DIR / "exports").resolve()
    fixed = 0
    for a in Artifact.objects.only("id", "path"):
        if Path(a.path).exists():
            continue
        parts = Path(a.path.replace("\\", "/")).parts
        if "exports" in parts:
            tail = parts[len(parts) - 1 - parts[::-1].index("exports") + 1:]
            cand = store.joinpath(*tail)
            if cand.exists():
                Artifact.objects.filter(pk=a.pk).update(path=str(cand))
                fixed += 1
    return fixed


def relocate_all() -> int:
    return relocate_projects() + relocate_artifacts()
