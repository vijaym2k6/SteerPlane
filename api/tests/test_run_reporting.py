"""What a program that reports its own runs can and cannot do to them:
/runs/step, /runs/end, /telemetry, and addresses with a slash."""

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
from api.app.models.step import Step


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    yield session
    session.close()


@pytest.fixture
def client(db):
    original = settings.REQUIRE_RUN_AUTH
    settings.REQUIRE_RUN_AUTH = True
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()
    settings.REQUIRE_RUN_AUTH = original


def make_key(db, name="agent"):
    raw = generate_api_key()
    key = APIKey(name=name, key_hash=hash_api_key(raw), key_prefix=raw[:14])
    db.add(key)
    db.commit()
    db.refresh(key)
    return key, {"Authorization": f"Bearer {raw}"}


@pytest.fixture
def auth(db):
    return make_key(db)[1]


def start(client, auth, run_id="r1", **more):
    body = {"run_id": run_id, "agent_name": "bot", **more}
    r = client.post("/runs/start", json=body, headers=auth)
    assert r.status_code == 200, r.text


def step(client, auth, n, run_id="r1", **more):
    body = {"run_id": run_id, "step_number": n, "action": f"tool_{n}", **more}
    return client.post("/runs/step", json=body, headers=auth)


def end(client, auth, run_id="r1", **more):
    return client.post("/runs/end", json={"run_id": run_id, **more}, headers=auth)


def read(client, auth, run_id="r1"):
    return client.get(f"/runs/{run_id}", headers=auth).json()


# ── Ending a run keeps what its steps added up to ────────────────────────


def test_end_without_totals_keeps_the_recorded_ones(client, auth):
    start(client, auth)
    step(client, auth, 1, tokens=80, cost_usd=0.001)
    step(client, auth, 2, tokens=120, cost_usd=0.003)
    body = end(client, auth, status="completed").json()
    assert body["total_cost"] == pytest.approx(0.004)
    assert (body["total_steps"], body["total_tokens"]) == (2, 200)
    assert body["status"] == "completed"


def test_end_with_totals_uses_them(client, auth):
    start(client, auth)
    step(client, auth, 1, cost_usd=0.001)
    body = end(client, auth, total_cost=0.02, total_steps=5).json()
    assert (body["total_cost"], body["total_steps"]) == (0.02, 5)


def test_end_never_lowers_what_was_recorded(client, auth):
    """Older clients send 0 when they don't know the totals."""
    start(client, auth)
    step(client, auth, 1, cost_usd=0.5)
    body = end(client, auth, total_cost=0, total_steps=0).json()
    assert (body["total_cost"], body["total_steps"]) == (0.5, 1)


# ── Numbers that make no sense are refused ───────────────────────────────


@pytest.mark.parametrize(
    "bad",
    [
        {"tokens": -50},
        {"cost_usd": -1.25},
        {"tokens": -50, "cost_usd": -1.25},
        {"step_number": -1},
        {"tokens": 10**12},
    ],
)
def test_impossible_step_numbers_are_refused(client, auth, bad):
    start(client, auth)
    step(client, auth, 1, tokens=10, cost_usd=0.01)
    r = client.post(
        "/runs/step",
        json={"run_id": "r1", "step_number": 2, "action": "x", **bad},
        headers=auth,
    )
    assert r.status_code == 422
    event = {"run_id": "r1", "step_number": 2, "action": "x", **bad}
    assert client.post("/telemetry", json={"events": [event]}, headers=auth).status_code == 422
    run = read(client, auth)
    assert (run["total_cost"], run["total_tokens"], run["total_steps"]) == (0.01, 10, 1)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_not_a_number_costs_are_refused(client, auth, value):
    start(client, auth)
    headers = {**auth, "Content-Type": "application/json"}
    raw = '{"run_id":"r1","step_number":1,"action":"x","cost_usd":%s}' % value
    assert client.post("/runs/step", content=raw, headers=headers).status_code == 422
    raw = '{"run_id":"r1","total_cost":%s}' % value
    assert client.post("/runs/end", content=raw, headers=headers).status_code == 422


def test_negative_totals_and_limits_are_refused(client, auth):
    start(client, auth)
    assert end(client, auth, total_cost=-1).status_code == 422
    assert end(client, auth, total_steps=-1).status_code == 422
    for bad in ({"max_cost_usd": -1}, {"max_steps": -1}):
        r = client.post("/runs/start", json={"run_id": "r2", **bad}, headers=auth)
        assert r.status_code == 422


def test_a_clock_that_jumped_back_does_not_lose_the_step(client, auth):
    start(client, auth)
    assert step(client, auth, 1, latency_ms=-3.5).status_code == 200
    assert read(client, auth)["steps"][0]["latency_ms"] == 0


def test_long_names_are_shortened_not_a_server_error(client, auth):
    r = client.post("/runs/start", json={"run_id": "x" * 51, "agent_name": "bot"}, headers=auth)
    assert r.status_code == 422
    start(client, auth, agent_name="b" * 400)
    r = client.post(
        "/runs/step", json={"run_id": "r1", "step_number": 1, "action": "a" * 400}, headers=auth
    )
    assert r.status_code == 200
    run = read(client, auth)
    assert len(run["agent_name"]) == 200 and len(run["steps"][0]["action"]) == 200


def test_steps_out_of_order_never_lower_the_count(client, auth):
    start(client, auth)
    step(client, auth, 3, cost_usd=0.1)
    step(client, auth, 1, cost_usd=0.1)
    run = read(client, auth)
    assert run["total_steps"] == 3
    assert run["total_cost"] == pytest.approx(0.2)


# ── A run that ended takes no more work ──────────────────────────────────


@pytest.mark.parametrize("status", ["completed", "failed"])
def test_new_steps_after_the_end_are_refused(client, auth, db, status):
    start(client, auth)
    step(client, auth, 1, cost_usd=0.01)
    end(client, auth, status=status)
    r = step(client, auth, 2, cost_usd=5)
    assert r.status_code == 409
    assert status in r.json()["detail"] and "new run" in r.json()["detail"]
    run = read(client, auth)
    assert (run["status"], run["total_cost"], run["total_steps"]) == (status, 0.01, 1)
    assert len(run["steps"]) == 1
    # The same number again is not a late step either.
    assert step(client, auth, 1, cost_usd=5).status_code == 409


def test_a_step_already_counted_may_arrive_after_the_end(client, auth):
    """The npm package sends steps without waiting, so its last one can lose the race."""
    start(client, auth)
    step(client, auth, 1, tokens=10, cost_usd=0.01)
    end(client, auth, total_cost=0.03, total_steps=2)
    assert step(client, auth, 2, tokens=20, cost_usd=0.02).status_code == 200
    run = read(client, auth)
    assert (run["total_cost"], run["total_steps"], run["total_tokens"]) == (0.03, 2, 30)
    assert len(run["steps"]) == 2


def test_a_reply_still_streaming_when_the_run_ended_is_counted(client, auth, db):
    from datetime import timedelta

    from api.app.models.run import Run

    start(client, auth)
    end(client, auth, total_cost=0, total_steps=0)
    late = {"action": "llm:gpt-4o-mini", "metadata": {"source": "auto"}}
    assert step(client, auth, 1, tokens=9, cost_usd=0.02, **late).status_code == 200
    run = read(client, auth)
    assert (run["status"], run["total_cost"], run["total_steps"]) == ("completed", 0.02, 1)
    row = db.get(Run, "r1")
    row.end_time = row.end_time - timedelta(hours=1)
    db.commit()
    assert step(client, auth, 2, cost_usd=0.02, **late).status_code == 409


def test_a_killed_run_tells_its_program_to_stop(client, auth):
    start(client, auth)
    step(client, auth, 1, cost_usd=0.01)
    end(client, auth, status="terminated", error="Stopped by hand")
    r = step(client, auth, 2, cost_usd=0.02)
    assert r.status_code == 409 and "Stopped by hand" in r.json()["detail"]
    # The money was spent before the program heard, so it is counted.
    run = read(client, auth)
    assert run["total_cost"] == pytest.approx(0.03) and run["status"] == "terminated"
    # The program finishing afterwards does not turn a stop into a success.
    body = end(client, auth, status="completed", total_cost=0.03, total_steps=2).json()
    assert (body["status"], body["error"]) == ("terminated", "Stopped by hand")


def test_a_finished_run_can_still_be_stopped(client, auth):
    """A quiet gateway run is closed as completed, and Stop must still work on it."""
    start(client, auth)
    end(client, auth)
    assert end(client, auth, status="terminated", error="x").json()["status"] == "terminated"


# ── The batch route follows the same rules ───────────────────────────────


def test_batch_for_an_unknown_run_is_a_404_and_saves_nothing(client, auth, db):
    start(client, auth)
    events = [
        {"run_id": "r1", "step_number": 1, "action": "a"},
        {"run_id": "nope", "step_number": 1, "action": "a"},
    ]
    r = client.post("/telemetry", json={"events": events}, headers=auth)
    assert r.status_code == 404 and "nope" in r.json()["detail"]
    assert db.query(Step).count() == 0


def test_batch_refuses_new_steps_on_an_ended_run(client, auth):
    start(client, auth)
    start(client, auth, "r2")
    end(client, auth, "r2")
    events = [
        {"run_id": "r1", "step_number": 1, "action": "a", "cost_usd": 0.1},
        {"run_id": "r2", "step_number": 1, "action": "a", "cost_usd": 0.1},
    ]
    r = client.post("/telemetry", json={"events": events}, headers=auth)
    assert r.status_code == 409 and "r2" in r.json()["detail"]
    assert read(client, auth)["total_cost"] == 0.1
    assert read(client, auth, "r2")["total_cost"] == 0


# ── Addresses work with and without a slash at the end ───────────────────


@pytest.mark.parametrize("path", ["/api-keys", "/policies", "/runs", "/health", "/sdk/policy"])
def test_both_spellings_answer_without_a_redirect(client, auth, path):
    headers = {**auth, settings.ADMIN_TOKEN_HEADER: settings.ADMIN_TOKEN}
    plain = client.get(path, headers=headers, follow_redirects=False)
    slash = client.get(path + "/", headers=headers, follow_redirects=False)
    assert plain.status_code == slash.status_code == 200
    assert plain.json().keys() == slash.json().keys()


def test_a_post_with_a_slash_is_not_redirected(client, auth):
    r = client.post("/runs/start/", json={"run_id": "r9"}, headers=auth, follow_redirects=False)
    assert r.status_code == 200
    assert client.get("/nope/", follow_redirects=False).status_code == 404
