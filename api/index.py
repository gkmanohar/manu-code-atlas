"""Vercel entry point for the read-only Atlas demo.

Vercel calls the WSGI app named `app`. vercel.json sends every request here except files in public/.
A Vercel function has no permanent disk, so the prebuilt demo database (deploy/demo.sqlite3) is copied
to /tmp when an instance starts. Nothing can be changed: ATLAS_READ_ONLY blocks every write.
"""
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "atlas_site.settings")
os.environ.setdefault("ATLAS_READ_ONLY", "1")
os.environ.setdefault("ATLAS_DATA_DIR", "/tmp/atlas_data")

data = Path(os.environ["ATLAS_DATA_DIR"])
if not (data / "atlas.sqlite3").exists():
    data.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "deploy" / "demo.sqlite3", data / "atlas.sqlite3")
    if (ROOT / "deploy" / "demo_exports").is_dir():
        shutil.copytree(ROOT / "deploy" / "demo_exports", data / "exports", dirs_exist_ok=True)

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()

from django.core.management import call_command  # noqa: E402
from core.relocate import relocate_all  # noqa: E402

call_command("migrate", verbosity=0)   # no-op when the demo database is current
relocate_all()                          # point the demo project at /var/task/tests/fixtures/atlas_demo

app = application
