"""Safe project import: ZIP extraction and local directory registration. Never executes project code."""
from __future__ import annotations

import os
import shutil
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from django.conf import settings


class ImportErrorUser(Exception):
    """Error safe to show to the user."""


def _safe_member(name: str) -> str | None:
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return None
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if any(p == ".." for p in parts) or not parts:
        return None
    return "/".join(parts)


def extract_zip(uploaded_file, project_name: str) -> tuple[Path, dict]:
    """Stream the upload to disk, validate the archive and extract with strict limits."""
    dest_root = settings.DATA_DIR / "projects" / uuid.uuid4().hex
    dest_root.mkdir(parents=True)
    archive = dest_root / "upload.zip"
    size = 0
    with open(archive, "wb") as out:
        for chunk in uploaded_file.chunks():
            size += len(chunk)
            if size > settings.ATLAS_MAX_ZIP_BYTES:
                out.close(); shutil.rmtree(dest_root, ignore_errors=True)
                raise ImportErrorUser(f"Archive is larger than the {settings.ATLAS_MAX_ZIP_BYTES // (1024 * 1024)} MB limit.")
            out.write(chunk)
    report = {"entries": 0, "extracted": 0, "skipped": []}
    src = dest_root / "src"
    src.mkdir()
    try:
        with zipfile.ZipFile(archive) as zf:
            infos = zf.infolist()
            if len(infos) > settings.ATLAS_MAX_ZIP_ENTRIES:
                raise ImportErrorUser(f"Archive has {len(infos)} entries; the limit is {settings.ATLAS_MAX_ZIP_ENTRIES}.")
            total = sum(i.file_size for i in infos)
            if total > settings.ATLAS_MAX_UNZIPPED_BYTES:
                raise ImportErrorUser("Archive expands beyond the configured size limit (possible zip bomb).")
            names = [_safe_member(i.filename) for i in infos if not i.is_dir()]
            names = [n for n in names if n]
            # strip a single common top-level folder (typical "project-main/..." archives)
            tops = {n.split("/", 1)[0] for n in names}
            strip = len(tops) == 1 and all("/" in n for n in names)
            report["top_folder"] = next(iter(tops)) if strip else ""
            src_resolved = src.resolve()
            for info in infos:
                report["entries"] += 1
                if info.is_dir():
                    continue
                safe = _safe_member(info.filename)
                if safe is None:
                    report["skipped"].append({"path": info.filename, "reason": "unsafe path (absolute or '..')"})
                    continue
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    report["skipped"].append({"path": safe, "reason": "symbolic link entry not extracted"})
                    continue
                if info.flag_bits & 0x1:
                    report["skipped"].append({"path": safe, "reason": "encrypted entry"})
                    continue
                rel = safe.split("/", 1)[1] if strip else safe
                target = (src / rel).resolve()
                if not str(target).startswith(str(src_resolved) + os.sep):
                    report["skipped"].append({"path": safe, "reason": "resolves outside the project folder"})
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with zf.open(info) as fin, open(target, "wb") as fout:
                    while True:
                        buf = fin.read(1024 * 256)
                        if not buf:
                            break
                        written += len(buf)
                        if written > max(info.file_size, 1) * 1.01 + 1024:
                            raise ImportErrorUser(f"Entry {safe} expands beyond its declared size.")
                        fout.write(buf)
                report["extracted"] += 1
    except zipfile.BadZipFile:
        shutil.rmtree(dest_root, ignore_errors=True)
        raise ImportErrorUser("The file is not a valid ZIP archive.")
    except ImportErrorUser:
        shutil.rmtree(dest_root, ignore_errors=True)
        raise
    finally:
        try:
            archive.unlink()
        except OSError:
            pass
    return src, report


def validate_local_path(raw: str) -> Path:
    if not raw or "\x00" in raw:
        raise ImportErrorUser("Enter a directory path.")
    p = Path(os.path.expanduser(raw.strip())).resolve()
    if not p.exists() or not p.is_dir():
        raise ImportErrorUser("That directory does not exist.")
    data_dir = settings.DATA_DIR.resolve()
    if p == data_dir or data_dir in p.parents:
        raise ImportErrorUser("The Atlas data directory cannot be imported as a project.")
    if settings.ATLAS_ALLOWED_ROOTS:
        allowed = [Path(a).resolve() for a in settings.ATLAS_ALLOWED_ROOTS]
        if not any(p == a or a in p.parents for a in allowed):
            raise ImportErrorUser("This directory is outside the allowed import roots (ATLAS_ALLOWED_ROOTS).")
    if p == Path(p.anchor):
        raise ImportErrorUser("A filesystem root cannot be imported; choose a project directory.")
    return p


def safe_join(root: str, rel: str) -> Path:
    """Resolve a project-relative path and guarantee it stays inside the project root."""
    base = Path(root).resolve()
    target = (base / rel).resolve()
    if target != base and base not in target.parents:
        raise PermissionError("path outside project")
    return target
