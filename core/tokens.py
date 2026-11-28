import secrets

from django.conf import settings


def current_token() -> str:
    import os
    if os.environ.get("ATLAS_ACCESS_TOKEN"):
        return os.environ["ATLAS_ACCESS_TOKEN"].strip()
    f = settings.DATA_DIR / "access_token"
    if not f.exists():
        rotate()
    return f.read_text().strip()


def rotate() -> str:
    f = settings.DATA_DIR / "access_token"
    tok = secrets.token_urlsafe(32)
    f.write_text(tok)
    try:
        f.chmod(0o600)
    except OSError:
        pass
    return tok
