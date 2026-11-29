"""GET /sdk/policy: the active saved policies the SDKs apply to each run."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.config import settings
from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, generate_api_key, hash_api_key
from api.app.models.policy import Policy


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    session.add_all(
        [
            Policy(
                id="pol_on",
                name="no-deletes",
                is_active=True,
                denied_actions=["delete_*"],
                rate_limits=[{"pattern": "search_*", "max_count": 5, "window_seconds": 60}],
            ),
            Policy(id="pol_off", name="old", is_active=False, denied_actions=["*"]),
        ]
    )
    session.commit()
    yield session
    session.close()


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _reset_require_auth():
    original = settings.REQUIRE_RUN_AUTH
    yield
    settings.REQUIRE_RUN_AUTH = original


def test_returns_only_active_policies(client):
    settings.REQUIRE_RUN_AUTH = False
    resp = client.get("/sdk/policy")
    assert resp.status_code == 200
    assert resp.json() == {
        "policies": [
            {
                "id": "pol_on",
                "name": "no-deletes",
                "allowed_actions": [],
                "denied_actions": ["delete_*"],
                "rate_limits": [{"pattern": "search_*", "max_count": 5, "window_seconds": 60}],
                "require_approval": [],
            }
        ]
    }


def test_needs_a_key_when_run_auth_is_required(client, db_session):
    settings.REQUIRE_RUN_AUTH = True
    assert client.get("/sdk/policy").status_code == 401

    raw = generate_api_key()
    db_session.add(APIKey(name="agent", key_hash=hash_api_key(raw), key_prefix=raw[:14]))
    db_session.commit()
    resp = client.get("/sdk/policy", headers={"Authorization": f"Bearer {raw}"})
    assert resp.status_code == 200
    assert [p["name"] for p in resp.json()["policies"]] == ["no-deletes"]
