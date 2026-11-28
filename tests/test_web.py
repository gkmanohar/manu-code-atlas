"""Web workflow tests with the real worker, real fixture project and real persistence."""
import json
import shutil
import subprocess

import pytest

from core import worker
from core.models import Artifact, Job, Project, Relation, Scan, Symbol
from core.tokens import current_token

pytestmark = pytest.mark.django_db(transaction=True)


def scan_project(path, client=None, name="P"):
    p = Project.objects.create(name=name, root_path=str(path), source_kind="path")
    from core import services
    services.start_scan(p)
    worker.run_pending()
    return p, p.scans.first()


def test_token_required_and_session(client):
    assert client.get("/").status_code == 403
    assert client.get("/?token=wrong").status_code == 403
    assert client.get("/?token=" + current_token()).status_code == 200
    assert client.get("/").status_code == 200          # session remembered


def test_csrf_enforced_on_post(fixture_root):
    from django.test import Client
    c = Client(enforce_csrf_checks=True)
    c.get("/?token=" + current_token())
    r = c.post("/import/path/", {"path": str(fixture_root)})
    assert r.status_code == 403


def test_security_headers(authed_client):
    r = authed_client.get("/")
    assert "default-src 'self'" in r["Content-Security-Policy"] and "script-src 'self'" in r["Content-Security-Policy"]
    assert r["X-Frame-Options"] == "DENY"


def test_import_path_scan_and_all_pages(authed_client, project_copy):
    r = authed_client.post("/import/path/", {"path": str(project_copy), "name": "Fixture", "workspace": "QA"})
    assert r.status_code == 302
    p = Project.objects.get(name="Fixture")
    job = Job.objects.get(project=p)
    assert job.status == "queued"
    worker.run_pending()
    job.refresh_from_db()
    assert job.status == "succeeded", job.error
    scan = p.scans.get()
    assert scan.status == "succeeded" and scan.stats["cycles"] == 2
    assert Symbol.objects.filter(scan=scan, qualname="PriceCalculator.total").exists()
    rel = Relation.objects.get(scan=scan, kind="calls", src_symbol__qualname="list_products", dst_symbol__qualname="normalize")
    assert rel.confidence == "verified" and "helpers.normalize" in rel.evidence
    pid = p.id
    pages = ["", "universe/", "map/", "architecture/", "explorer/", "explorer/?file=catalog/services.py&line=12",
             "symbols/?q=PriceCalc", "symbols/?q=nrmalize", "dependencies/", "dependencies/?file=catalog/services.py",
             "impact/?file=catalog/helpers.py&symbol=normalize", "impact/?file=catalog/", "quality/", "dead-code/",
             "dead-code/?category=import", "git/", "routes/", "database/", "compare/", "docs/", "city/", "coverage/",
             "coverage/?status=failed", "capabilities/", "settings/"]
    for page in pages:
        resp = authed_client.get(f"/p/{pid}/{page}")
        assert resp.status_code == 200, page
    assert b"normalize" in authed_client.get(f"/p/{pid}/symbols/?q=nrmalize").content   # fuzzy match


def test_graph_and_inspector_api(authed_client, project_copy):
    p, scan = scan_project(project_copy)
    g = authed_client.get(f"/p/{p.id}/api/graph/?level=package&depth=1").json()
    ids = {e["data"]["id"] for e in g["elements"]}
    assert "pkg:catalog" in ids and "pkg:frontend" in ids
    g = authed_client.get(f"/p/{p.id}/api/graph/?level=file&focus=catalog/services.py&hops=1").json()
    nodes = {e["data"]["id"] for e in g["elements"] if "source" not in e["data"]}
    assert nodes == {"file:catalog/services.py", "file:catalog/helpers.py", "file:catalog/models.py",
                     "file:catalog/base.py", "file:catalog/views.py"}
    edge = next(e for e in g["elements"] if e["data"].get("source") == "file:catalog/services.py" and e["data"]["target"] == "file:catalog/helpers.py")
    ev = authed_client.get(f"/p/{p.id}/api/relations/?ids=" + ",".join(map(str, edge["data"]["relation_ids"]))).json()
    assert all(r["evidence"] and r["method"] for r in ev["relations"])
    g = authed_client.get(f"/p/{p.id}/api/graph/?level=symbol&kinds=calls&conf=verified").json()
    assert all(e["data"]["confidence"] == "verified" for e in g["elements"] if "source" in e["data"])
    node = authed_client.get(f"/p/{p.id}/api/node/?path=catalog/base.py&symbol=BaseService.tax").json()
    assert node["incoming"][0]["src_symbol"] == "PriceCalculator.total" and node["incoming"][0]["confidence"] == "high"
    src = authed_client.get(f"/p/{p.id}/api/source/?id={node['file_id']}").json()
    assert "def tax" in src["text"] and not src["changed_since_scan"]
    res = authed_client.get(f"/p/{p.id}/api/search/?q=PriceCalc").json()["results"]
    assert res[0]["label"] == "PriceCalculator"
    city = authed_client.get(f"/p/{p.id}/api/city/").json()
    assert {d["name"] for d in city["districts"]} >= {"catalog", "frontend"}


def test_layout_save_and_load(authed_client, project_copy):
    p, _ = scan_project(project_copy)
    r = authed_client.post(f"/p/{p.id}/api/layouts/", data=json.dumps({"name": "L1", "view": "map", "params": {"level": "file"},
                           "positions": {"file:a.py": {"x": 1, "y": 2}}, "labels": {"file:a.py": "Alpha"}}), content_type="application/json",
                           HTTP_X_CSRFTOKEN="x")
    assert r.status_code == 200
    lay = authed_client.get(f"/p/{p.id}/api/layouts/{r.json()['id']}/").json()
    assert lay["positions"]["file:a.py"] == {"x": 1.0, "y": 2.0} and lay["labels"]["file:a.py"] == "Alpha"


def test_impact_risk_and_paths(project_copy):
    from core import insights
    p, scan = scan_project(project_copy)
    r = insights.impact(scan, "catalog/helpers.py", "normalize")
    assert r["direct"] == ["catalog/services.py"]
    assert set(r["indirect"]) >= {"catalog/views.py", "catalog/urls.py"}
    assert r["routes"] and r["level"] in ("moderate", "high")
    assert any("dynamic construct" in x for x in r["reasons"])
    row = next(x for x in r["rows"] if x["symbol"] == "list_products")
    assert row["relation"]["evidence"] and row["depth"] == 1
    r2 = insights.impact(scan, "catalog/cycle_a.py", None)
    assert r2["level"] == "high" and any("cycle" in x for x in r2["reasons"])


def test_rescan_uses_cache_and_compare_detects_changes(authed_client, project_copy):
    p, s1 = scan_project(project_copy)
    (project_copy / "catalog" / "helpers.py").write_text(
        "def normalize(text):\n    return text.strip().upper()\n\n\ndef brand_new():\n    return 1\n")
    (project_copy / "catalog" / "unused_new.py").write_text("from catalog import helpers\n")
    from core import services
    services.start_scan(p)
    worker.run_pending()
    s2 = p.scans.get(number=2)
    assert s2.status == "succeeded"
    assert s2.coverage["files_reused_from_cache"] >= s1.coverage["files_parsed"] - 2
    from core import insights
    d = insights.compare(s1, s2)
    assert "catalog/unused_new.py" in d["files"]["added"]
    assert "catalog/helpers.py" in d["files"]["changed"]
    mods = {(x["path"], x["qualname"]) for x in d["symbols"]["modified"]}
    assert ("catalog/helpers.py", "normalize") in mods
    removed = {(x["path"], x["qualname"]) for x in d["symbols"]["removed"]}
    assert ("catalog/helpers.py", "unused_helper") in removed and ("catalog/helpers.py", "factorial") in removed
    added = {(x["path"], x["qualname"]) for x in d["symbols"]["added"]}
    assert ("catalog/helpers.py", "brand_new") in added
    assert authed_client.get(f"/p/{p.id}/compare/?a=1&b=2").status_code == 200
    g = authed_client.get(f"/p/{p.id}/api/graph/?level=file&compare=1").json()
    assert any(e["data"].get("diff") == "added" for e in g["elements"])


def test_exports_and_docs(authed_client, project_copy):
    p, scan = scan_project(project_copy)
    for what in ("docs", "json", "csv", "graphml"):
        r = authed_client.post(f"/p/{p.id}/docs/", {"what": what})
        assert r.status_code == 302
    worker.run_pending()
    kinds = set(Artifact.objects.filter(scan=scan).values_list("kind", flat=True))
    assert kinds == {"docs-md", "docs-html", "json", "csv", "graphml"}
    md = Artifact.objects.get(scan=scan, kind="docs-md")
    text = open(md.path).read()
    assert "Dependency cycles" in text and "catalog/cycle_a.py" in text and "Known limitations" in text
    html = open(Artifact.objects.get(scan=scan, kind="docs-html").path).read()
    assert "<svg" in html and "http://" not in html.replace("http://www.w3.org/2000/svg", "")
    data = json.loads(open(Artifact.objects.get(scan=scan, kind="json").path).read())
    assert data["relations"] and data["coverage"]["files_failed"] == 1
    csv_text = open(Artifact.objects.get(scan=scan, kind="csv").path).read()
    assert csv_text.startswith("kind,confidence")
    a = Artifact.objects.get(scan=scan, kind="json")
    assert authed_client.get(f"/p/{p.id}/artifact/{a.id}/").status_code == 200
    other = Project.objects.create(name="other", root_path="/tmp", source_kind="path")
    assert authed_client.get(f"/p/{other.id}/artifact/{a.id}/").status_code == 404


def test_cancel_and_retry(authed_client, project_copy):
    from core import services
    p = Project.objects.create(name="C", root_path=str(project_copy), source_kind="path")
    job = services.start_scan(p)
    authed_client.post(f"/jobs/{job.id}/cancel/", {})
    worker.run_pending()
    job.refresh_from_db()
    assert job.status == "cancelled" and p.scans.get().status == "cancelled"
    authed_client.post(f"/jobs/{job.id}/retry/", {})
    worker.run_pending()
    assert p.scans.filter(status="succeeded").exists()
    jobs = authed_client.get(f"/jobs/api/?project={p.id}").json()["jobs"]
    assert {j["status"] for j in jobs} == {"cancelled", "succeeded"}


def test_failed_scan_reports_error(authed_client, tmp_path):
    p = Project.objects.create(name="Gone", root_path=str(tmp_path / "nope"), source_kind="path")
    from core import services
    services.start_scan(p)
    worker.run_pending()
    s = p.scans.get()
    assert s.status == "failed" and "not found" in s.error
    job = p.jobs.get()
    assert job.status == "failed" and "FileNotFoundError" in job.error
    assert b"not found" in authed_client.get(f"/p/{p.id}/").content


def test_zip_upload_end_to_end(authed_client, fixture_root, tmp_path):
    archive = shutil.make_archive(str(tmp_path / "fx"), "zip", root_dir=fixture_root.parent, base_dir=fixture_root.name)
    with open(archive, "rb") as f:
        r = authed_client.post("/import/zip/", {"archive": f, "name": "Zipped"})
    assert r.status_code == 302
    worker.run_pending()
    p = Project.objects.get(name="Zipped")
    s = p.scans.get()
    assert s.status == "succeeded" and s.stats["cycles"] == 2
    r = authed_client.post(f"/p/{p.id}/settings/", {"action": "delete"})
    assert not Project.objects.filter(pk=p.pk).exists()


def test_git_history(project_copy):
    if not shutil.which("git"):
        pytest.skip("git not installed")
    g = lambda *a: subprocess.run(["git", "-C", str(project_copy), *a], check=True, capture_output=True,
                                  env={"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "a",
                                       "GIT_COMMITTER_EMAIL": "a@x", "HOME": str(project_copy), "PATH": "/usr/bin:/bin"})
    g("init", "-q"); g("add", "."); g("commit", "-qm", "one")
    for i in range(2):
        (project_copy / "catalog" / "helpers.py").write_text(f"def normalize(t):\n    return t  # {i}\n")
        (project_copy / "catalog" / "services.py").write_text((project_copy / "catalog" / "services.py").read_text() + f"\n# {i}\n")
        g("commit", "-qam", f"c{i}")
    from engine import git_intel
    st = git_intel.status(str(project_copy))
    assert st["available"] and st["commits"] == 3
    h = git_intel.history(str(project_copy))
    files = {f["path"]: f for f in h["files"]}
    assert files["catalog/helpers.py"]["commits"] == 3 and files["catalog/helpers.py"]["contributors"] == 1
    assert any({c["a"], c["b"]} == {"catalog/helpers.py", "catalog/services.py"} and c["together"] == 3 for c in h["co_changes"])
    assert "author" not in json.dumps(h["files"])
