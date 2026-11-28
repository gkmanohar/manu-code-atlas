"""Prepare the read-only Vercel demo. Run from the project folder, then commit `public/` and `deploy/`.

    python deploy/build_vercel.py

1. Builds a fresh database with the demo project scanned and its documentation exported
   -> deploy/demo.sqlite3 and deploy/demo_exports/
2. Collects static files into public/static/ (Vercel serves public/ from its CDN).
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deploy"


def manage(*args, env):
    subprocess.run([sys.executable, str(ROOT / "manage.py"), *args], cwd=ROOT, env=env, check=True)


def main():
    work = Path(tempfile.mkdtemp(prefix="atlas_vercel_"))
    env = dict(os.environ, ATLAS_DATA_DIR=str(work), ATLAS_REQUIRE_TOKEN="0")
    env.pop("ATLAS_READ_ONLY", None)
    print("1/3 Scanning the demo project")
    manage("atlas_demo", env=env)
    print("2/3 Exporting its documentation")
    code = ("from core.models import Project; from core import services, worker; "
            "p = Project.objects.get(is_demo=True); s = p.scans.filter(status='succeeded').last(); "
            "[services.enqueue('export', p, s, scan_id=s.pk, what=w) for w in ('docs', 'json', 'csv', 'graphml')]; "
            "worker.run_pending(); print(s.artifacts.count(), 'files')")
    manage("shell", "-c", code, env=env)
    db = OUT / "demo.sqlite3"
    db.unlink(missing_ok=True)
    src = sqlite3.connect(work / "atlas.sqlite3")
    src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    dst = sqlite3.connect(db)
    src.backup(dst)
    dst.execute("DELETE FROM django_session")
    dst.commit()
    dst.execute("VACUUM")
    dst.close(); src.close()
    shutil.rmtree(OUT / "demo_exports", ignore_errors=True)
    shutil.copytree(work / "exports", OUT / "demo_exports")
    print("3/3 Collecting static files into public/static")
    shutil.rmtree(ROOT / "public" / "static", ignore_errors=True)
    manage("collectstatic", "--noinput", "-v", "0", env=dict(env, ATLAS_STATIC_ROOT=str(ROOT / "public" / "static")))
    shutil.rmtree(work, ignore_errors=True)
    print(f"Done. {db.stat().st_size // 1024} KB database. Commit public/ and deploy/, then push.")


if __name__ == "__main__":
    main()
