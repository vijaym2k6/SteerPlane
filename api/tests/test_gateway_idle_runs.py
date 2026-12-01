"""Gateway runs with their own session id close once the session goes quiet."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, hash_api_key
from api.app.models.run import Run
from api.app.models.step import Step
from api.app.services.gateway_service import (
    GatewayService,
    close_idle_gateway_runs,
    reset_gateway_state,
)


@pytest.fixture()
def env():
    reset_gateway_state()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = APIKey(
        name="idle",
        key_hash=hash_api_key("sk_sp_idle_test"),
        key_prefix="sk_sp_idle...",
        max_cost_usd=5.0,
        max_cost_monthly=100.0,
        created_at=datetime.now(timezone.utc),
    )
    db.add(key)
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    yield db, key
    app.dependency_overrides.clear()
    reset_gateway_state()


def _call(db, key, session_id):
    svc = GatewayService(db)
    session = svc.resolve_session(key, session_id)
    svc.log_request(key, session, "gpt-4o-mini", 10, 5, 0.00001, 5.0)
    return session.run_id


def _age(db, run_id, hours):
    old = datetime.now(timezone.utc) - timedelta(hours=hours)
    for step in db.query(Step).filter(Step.run_id == run_id):
        step.timestamp = old
    db.commit()


def test_quiet_sessions_close_and_busy_ones_stay_running(env):
    db, key = env
    quiet, busy = _call(db, key, "claude-code-1"), _call(db, key, "claude-code-2")
    _age(db, quiet, 2)
    assert close_idle_gateway_runs(db, idle_sec=1800, force=True) == 1
    db.expire_all()
    assert db.get(Run, quiet).status == "completed"
    assert db.get(Run, quiet).end_time is not None
    assert db.get(Run, busy).status == "running"


def test_new_activity_reopens_the_same_run(env):
    db, key = env
    run_id = _call(db, key, "claude-code-1")
    _age(db, run_id, 2)
    close_idle_gateway_runs(db, idle_sec=1800, force=True)
    assert _call(db, key, "claude-code-1") == run_id
    db.expire_all()
    run = db.get(Run, run_id)
    assert run.status == "running" and run.end_time is None


def test_listing_runs_closes_quiet_sessions(env):
    db, key = env
    run_id = _call(db, key, "claude-code-1")
    _age(db, run_id, 2)
    client = TestClient(app)
    listed = client.get("/runs").json()["runs"]
    assert [r["status"] for r in listed if r["id"] == run_id] == ["completed"]


def test_sdk_runs_are_never_touched(env):
    db, _key = env
    old = datetime.now(timezone.utc) - timedelta(days=2)
    db.add(Run(id="run_sdk_1", agent_name="bot", status="running", start_time=old))
    db.commit()
    assert close_idle_gateway_runs(db, idle_sec=1800, force=True) == 0
    assert db.get(Run, "run_sdk_1").status == "running"
