import os
import shutil
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "atlas_site.settings")

ON_VERCEL = bool(os.environ.get("VERCEL"))
if ON_VERCEL:
    # Vercel has no permanent disk and loads this file for Django projects.
    # Run the prebuilt demo database read-only from /tmp (see api/index.py and docs/DEPLOY.md).
    os.environ.setdefault("ATLAS_READ_ONLY", "1")
    os.environ.setdefault("ATLAS_DATA_DIR", "/tmp/atlas_data")
    _root = Path(__file__).resolve().parent.parent
    _data = Path(os.environ["ATLAS_DATA_DIR"])
    if not (_data / "atlas.sqlite3").exists():
        _data.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_root / "deploy" / "demo.sqlite3", _data / "atlas.sqlite3")
        if (_root / "deploy" / "demo_exports").is_dir():
            shutil.copytree(_root / "deploy" / "demo_exports", _data / "exports", dirs_exist_ok=True)

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()

if ON_VERCEL:
    from django.core.management import call_command  # noqa: E402
    from core.relocate import relocate_all  # noqa: E402

    call_command("migrate", verbosity=0)  # no-op when the demo database is current
    relocate_all()                         # point the demo project at the deployed fixture folder
    app = application
