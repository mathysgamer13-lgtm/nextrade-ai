from __future__ import annotations

import os

os.environ.update(ENVIRONMENT="test", ENGINE_EMBEDDED="false", SETUP_TOKEN="jeton-installation", ENGINE_TOKEN="jeton-moteur", SECRET_KEY="cle-de-test",
                  BACKUP_KEY="b0ZmUjV2ZlhqTmNSZlVqWG4ycjV1OHgvQT9EKEctS2E=", ENGINE_RUNNER="cli")

import pytest
from sqlalchemy import text

from app import models  # noqa: F401
from app.config import get_settings
from app.data import service
from app.data.service import MarketData
from app.db import Base, make_engine, set_engine
from app.tenant import acting

from .fakes import FakeProvider


@pytest.fixture(autouse=True)
def compte():
    """Par défaut, un test agit pour le propriétaire."""
    with acting(1):
        yield


@pytest.fixture(autouse=True)
def db(tmp_path, compte):
    """SQLite par défaut ; PostgreSQL si TEST_DATABASE_URL est défini."""
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path}/t.db"
    get_settings.cache_clear()
    os.environ["DATABASE_URL"] = url
    eng = make_engine(get_settings().database_url)
    if eng.dialect.name == "postgresql":
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    Base.metadata.create_all(eng)
    set_engine(eng)
    from app.bootstrap import ensure_rows
    ensure_rows()
    from app.brain import models as mstore
    mstore._cache.clear()
    yield eng
    eng.dispose()


@pytest.fixture
def md():
    m = MarketData({n: FakeProvider(n) for n in ("binance", "kraken", "yahoo")})
    service.set_market_data(m)
    yield m
    service.set_market_data(None)


@pytest.fixture
def seeded(md):
    from app.data.universe import seed
    from app.db import session_scope
    from app.models import Asset
    seed(md)
    with session_scope() as s:
        for a in s.query(Asset):
            a.turnover_eur = 1e8
    return md


@pytest.fixture
def client(seeded):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app, headers={"X-Requested-With": "nextrade"}, base_url="http://testserver") as c:
        yield c


@pytest.fixture
def auth(client):
    r = client.post("/api/auth/setup", json={"email": "Moi@Exemple.fr", "password": "Emeraude-Nuit-42", "setup_token": "jeton-installation"})
    assert r.status_code == 200, r.text
    return client
