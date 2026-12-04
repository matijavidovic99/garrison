import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from garrison import create_app, db  # noqa: E402
from garrison.config import Config  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    return Config(DATA_DIR=str(tmp_path), DATABASE_PATH=str(tmp_path / "t.db"), FILES_DIR=str(tmp_path / "files"),
                  SECRET_KEY="test", ADMIN_PASSWORD="pw-123", CRON_TOKEN="cron-xyz", TESTING=True,
                  SMTP_HOST="", ACLED_EMAIL="", ACLED_PASSWORD="")


@pytest.fixture
def app(cfg):
    return create_app(cfg)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def conn(cfg):
    c = db.connect(cfg.DATABASE_PATH)
    db.init(c)
    yield c
    c.close()


def login(client):
    r = client.post("/console/login", data={"password": "pw-123"})
    assert r.status_code == 302
    with client.session_transaction() as s:
        return s["csrf"]
