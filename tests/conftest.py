import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import Settings, create_app  # noqa: E402


@pytest.fixture
def app(tmp_path):
    app = create_app(Settings(tmp_path, background_sync=False))
    app.testing = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()
