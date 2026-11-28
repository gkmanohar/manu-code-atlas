import os
import shutil
import tempfile
from pathlib import Path

_DATA = tempfile.mkdtemp(prefix="atlas_test_")
os.environ["ATLAS_DATA_DIR"] = _DATA
os.environ.setdefault("ATLAS_REQUIRE_TOKEN", "1")

import pytest  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "atlas_demo"


@pytest.fixture(scope="session")
def fixture_root():
    return FIXTURE


@pytest.fixture
def project_copy(tmp_path):
    dst = tmp_path / "proj"
    shutil.copytree(FIXTURE, dst, symlinks=True)
    return dst


@pytest.fixture
def authed_client(client):
    from core.tokens import current_token
    client.get("/?token=" + current_token())
    return client
