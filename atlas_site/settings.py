"""MANU Code Atlas settings — local-first, loopback-only by default."""
import os
import secrets
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if os.environ.get("ATLAS_DATA_DIR"):
    DATA_DIR = Path(os.environ["ATLAS_DATA_DIR"]).resolve()
elif "pytest" in sys.modules:  # never let tests touch the real data directory
    import tempfile
    DATA_DIR = Path(tempfile.mkdtemp(prefix="atlas_test_"))
else:
    DATA_DIR = (BASE_DIR / "atlas_data").resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "projects").mkdir(exist_ok=True)
(DATA_DIR / "exports").mkdir(exist_ok=True)
(DATA_DIR / "staticfiles").mkdir(exist_ok=True)

_key_file = DATA_DIR / "secret_key"
if not _key_file.exists():
    _key_file.write_text(secrets.token_urlsafe(50))
    try:
        os.chmod(_key_file, 0o600)
    except OSError:
        pass
SECRET_KEY = os.environ.get("ATLAS_SECRET_KEY") or _key_file.read_text().strip()

DEBUG = os.environ.get("ATLAS_DEBUG") == "1"
# Read-only public demo (Vercel): no uploads, scans or edits; no access token needed.
ATLAS_READ_ONLY = os.environ.get("ATLAS_READ_ONLY") == "1"
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]", "testserver"]
ALLOWED_HOSTS += [h.strip() for h in os.environ.get("ATLAS_ALLOWED_HOSTS", "").split(",") if h.strip()]
if ATLAS_READ_ONLY or os.environ.get("VERCEL"):
    ALLOWED_HOSTS.append(".vercel.app")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("ATLAS_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
if os.environ.get("ATLAS_BEHIND_PROXY") == "1" or os.environ.get("VERCEL"):  # HTTPS terminated by the host
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.LocalAccessMiddleware",
    "core.middleware.ReadOnlyMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
]
ROOT_URLCONF = "atlas_site.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.messages.context_processors.messages",
        "core.context.atlas_context",
    ]},
}]
WSGI_APPLICATION = "atlas_site.wsgi.application"

DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": DATA_DIR / "atlas.sqlite3",
    "OPTIONS": {
        "timeout": 30,
        "transaction_mode": "IMMEDIATE",
        "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;",
    },
}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
CSRF_COOKIE_SAMESITE = "Strict"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

# Upload / import limits
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
ATLAS_MAX_ZIP_BYTES = int(os.environ.get("ATLAS_MAX_ZIP_BYTES", 300 * 1024 * 1024))
ATLAS_MAX_UNZIPPED_BYTES = int(os.environ.get("ATLAS_MAX_UNZIPPED_BYTES", 1024 * 1024 * 1024))
ATLAS_MAX_ZIP_ENTRIES = int(os.environ.get("ATLAS_MAX_ZIP_ENTRIES", 60000))
ATLAS_MAX_FILE_BYTES = int(os.environ.get("ATLAS_MAX_FILE_BYTES", 2 * 1024 * 1024))
# Optional allow-list of directories that may be imported by path (empty = any local directory).
ATLAS_ALLOWED_ROOTS = [p for p in os.environ.get("ATLAS_ALLOWED_ROOTS", "").split(os.pathsep) if p]
# Local access token (printed by `manage.py atlas_serve`). Disable only for automated tests.
ATLAS_REQUIRE_TOKEN = os.environ.get("ATLAS_REQUIRE_TOKEN", "1") == "1" and not ATLAS_READ_ONLY

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(os.environ["ATLAS_STATIC_ROOT"]) if os.environ.get("ATLAS_STATIC_ROOT") else DATA_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}
