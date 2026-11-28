"""Regression tests for robustness fixes: junk query values, ZIP naming, worker liveness and error survival."""
import shutil
import time

import pytest

from core import worker
from core.models import Job, Project

pytestmark = pytest.mark.django_db


@pytest.fixture
def scanned(authed_client, project_copy):
    authed_client.post("/import/path/", {"path": str(project_copy), "name": "Robust"})
    worker.run_pending()
    return Project.objects.get(name="Robust")


@pytest.mark.parametrize("q", ["?depth=abc", "?hops=x", "?limit=x", "?compare=abc", "?depth=999&hops=-5&limit=0"])
def test_graph_api_ignores_junk_numbers(authed_client, scanned, q):
    r = authed_client.get(f"/p/{scanned.id}/api/graph/{q}")
    assert r.status_code == 200 and "elements" in r.json()


def test_source_api_junk_id_is_404_not_500(authed_client, scanned):
    assert authed_client.get(f"/p/{scanned.id}/api/source/?id=abc").status_code == 404


def test_zip_project_named_after_inner_folder(authed_client, fixture_root, tmp_path):
    archive = shutil.make_archive(str(tmp_path / "download_123"), "zip", root_dir=fixture_root.parent, base_dir=fixture_root.name)
    with open(archive, "rb") as f:
        assert authed_client.post("/import/zip/", {"archive": f}).status_code == 302
    assert Project.objects.filter(name=fixture_root.name).exists()


def test_jobs_api_reports_worker_liveness(authed_client, settings):
    hb = worker.heartbeat_path()
    hb.unlink(missing_ok=True)
    assert authed_client.get("/jobs/api/").json()["worker"] is False
    worker.beat()
    assert authed_client.get("/jobs/api/").json()["worker"] is True


def test_worker_survives_a_polling_error(monkeypatch):
    calls = {"n": 0}
    real_claim = worker.claim

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        raise SystemExit  # stop the loop after the second, healthy poll

    monkeypatch.setattr(worker, "claim", flaky)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    with pytest.raises(SystemExit):
        worker.run_forever(poll=0)
    assert calls["n"] == 2  # the first error was logged and the loop carried on
    assert (worker.settings.DATA_DIR / "logs" / "worker.log").exists()


def test_waiting_page_shows_live_progress(authed_client, project_copy):
    authed_client.post("/import/path/", {"path": str(project_copy), "name": "Waiting"})
    p = Project.objects.get(name="Waiting")
    html = authed_client.get(f"/p/{p.id}/").content.decode()
    assert "data-scan-wait" in html and "Parse source" in html
    worker.run_pending()
    assert "data-scan-wait" not in authed_client.get(f"/p/{p.id}/").content.decode()


def test_relocate_repairs_moved_demo_and_zip_projects(settings, tmp_path):
    from core.relocate import DEMO_FIXTURE, relocate_all
    demo = Project.objects.create(name="D", root_path="/old/machine/atlas/tests/fixtures/atlas_demo", is_demo=True, source_kind="demo")
    real = settings.DATA_DIR / "projects" / "7" / "src"
    real.mkdir(parents=True)
    zp = Project.objects.create(name="Z", root_path=r"C:\Users\x\Downloads\atlas\atlas_data\projects\7\src", source_kind="zip")
    ok = Project.objects.create(name="K", root_path=str(tmp_path), source_kind="path")
    gone = Project.objects.create(name="G", root_path="/nowhere/at/all", source_kind="path")
    assert relocate_all() == 2
    demo.refresh_from_db(); zp.refresh_from_db(); ok.refresh_from_db(); gone.refresh_from_db()
    assert demo.root_path == str(DEMO_FIXTURE)
    assert zp.root_path == str(real.resolve())
    assert ok.root_path == str(tmp_path) and gone.root_path == "/nowhere/at/all"  # untouched


def test_read_only_mode_blocks_every_change(client, settings, project_copy):
    settings.ATLAS_READ_ONLY = True
    settings.ATLAS_REQUIRE_TOKEN = False
    p = Project.objects.create(name="RO", root_path=str(project_copy), source_kind="path")
    assert client.post(f"/p/{p.id}/scan/").status_code == 302 and not p.scans.exists()
    assert client.post(f"/p/{p.id}/api/layouts/", {}, HTTP_ACCEPT="application/json").status_code == 403
    assert client.post(f"/p/{p.id}/settings/", {"action": "delete"}).status_code == 302
    assert Project.objects.filter(pk=p.pk).exists()
    assert b"See how your code fits together" in client.get("/").content
