"""Safe import: ZIP traversal, symlinks, size limits; local path validation."""
import io
import stat
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from core.importer import ImportErrorUser, extract_zip, safe_join, validate_local_path


def make_zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode:
                info.external_attr = mode << 16
            z.writestr(info, data)
    return SimpleUploadedFile("p.zip", buf.getvalue(), content_type="application/zip")


def test_zip_strips_common_root_and_extracts():
    up = make_zip([("proj-main/app.py", b"x = 1\n", 0), ("proj-main/pkg/m.py", b"y = 2\n", 0)])
    root, rep = extract_zip(up, "p")
    assert (root / "app.py").read_text() == "x = 1\n" and (root / "pkg" / "m.py").exists()
    assert rep["extracted"] == 2 and not rep["skipped"]


def test_zip_rejects_traversal_and_absolute_and_symlink(tmp_path):
    up = make_zip([("../evil.py", b"bad", 0), ("/abs.py", b"bad", 0), ("ok/a.py", b"a = 1", 0),
                   ("ok/link", b"/etc/passwd", stat.S_IFLNK | 0o777), ("ok/..\\..\\win.py", b"bad", 0)])
    root, rep = extract_zip(up, "p")
    reasons = {s["path"]: s["reason"] for s in rep["skipped"]}
    assert any("unsafe" in r for r in reasons.values())
    assert any("symbolic link" in r for r in reasons.values())
    assert (root / "a.py").exists() or (root / "ok" / "a.py").exists()
    assert not (root.parent.parent / "evil.py").exists()
    assert not any(p.is_symlink() for p in root.rglob("*"))


def test_zip_size_limit(settings):
    settings.ATLAS_MAX_UNZIPPED_BYTES = 10
    up = make_zip([("a.py", b"x" * 100, 0)])
    with pytest.raises(ImportErrorUser):
        extract_zip(up, "p")


def test_not_a_zip():
    with pytest.raises(ImportErrorUser):
        extract_zip(SimpleUploadedFile("p.zip", b"not a zip"), "p")


def test_validate_local_path(tmp_path, settings):
    assert validate_local_path(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(ImportErrorUser):
        validate_local_path(str(tmp_path / "missing"))
    with pytest.raises(ImportErrorUser):
        validate_local_path(str(settings.DATA_DIR))
    with pytest.raises(ImportErrorUser):
        validate_local_path("/")
    settings.ATLAS_ALLOWED_ROOTS = [str(tmp_path / "allowed")]
    (tmp_path / "allowed").mkdir()
    (tmp_path / "other").mkdir()
    assert validate_local_path(str(tmp_path / "allowed"))
    with pytest.raises(ImportErrorUser):
        validate_local_path(str(tmp_path / "other"))


def test_safe_join_blocks_escape(tmp_path):
    (tmp_path / "a.py").write_text("x")
    assert safe_join(str(tmp_path), "a.py").name == "a.py"
    with pytest.raises(PermissionError):
        safe_join(str(tmp_path), "../outside.py")


def test_symlink_outside_project_not_followed(tmp_path):
    from engine import discovery
    proj = tmp_path / "proj"; proj.mkdir()
    secret = tmp_path / "secret.py"; secret.write_text("TOKEN = 'x'\n")
    (proj / "ok.py").write_text("a = 1\n")
    (proj / "leak.py").symlink_to(secret)
    (proj / "linkdir").symlink_to(tmp_path)
    inv = discovery.inventory(str(proj))
    paths = {f["path"] for f in inv["files"]}
    assert paths == {"ok.py"}
    reasons = {s["path"]: s["reason"] for s in inv["skipped"]}
    assert "outside" in reasons["leak.py"] and "not followed" in reasons["linkdir"]
