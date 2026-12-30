"""Claude Code hooks on the open-source API (POST /hooks/claude-code)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.config import settings
from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, hash_api_key
from api.app.models.policy import Policy
from api.app.models.run import Run
from api.app.models.step import Step
from api.app.services.gateway_service import GatewayService, reset_gateway_state

SP_KEY = "sk_sp_open_source_hook_test"


@pytest.fixture()
def env():
    reset_gateway_state()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = APIKey(
        name="cc",
        key_hash=hash_api_key(SP_KEY),
        key_prefix="sk_sp_open...",
        max_cost_usd=5.0,
        max_cost_monthly=100.0,
        created_at=datetime.now(timezone.utc),
    )
    db.add(key)
    db.commit()
    app.dependency_overrides[get_db] = lambda: db

    class Env:
        client = TestClient(app)
        api_key = key

        @property
        def db(self):
            return db

        def policy(self, name, **fields):
            db.add(Policy(id=f"pol_{name}", name=name, is_active=True, **fields))
            db.commit()

        def steps(self):
            db.expire_all()
            return db.query(Step).order_by(Step.step_number).all()

        def run(self, session):
            db.expire_all()
            sess = GatewayService(db).resolve_session(key, session)
            return db.get(Run, sess.run_id)

    yield Env()
    app.dependency_overrides.clear()
    reset_gateway_state()


def _hook(env, body, key=SP_KEY):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = env.client.post("/hooks/claude-code", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _tool(tool="Bash", tool_input=None, session="s1", **extra):
    return {
        "session_id": session,
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input if tool_input is not None else {"command": "npm test"},
        "tool_use_id": "toolu_1",
        **extra,
    }


def _event(name, session="s1", usage=None, **extra):
    body = {"session_id": session, "hook_event_name": name, **extra}
    if usage is not None:
        body["steerplane_usage"] = usage
    return body


def _usage(message_id, model="claude-sonnet-5-5", **counts):
    return {"message_id": message_id, "model": model, **counts}


def _verdict(out):
    return out.get("hookSpecificOutput", {}).get("permissionDecision")


BIG = [_usage("m1", model="claude-opus-5-5", input_tokens=100000, output_tokens=10000)]


@pytest.mark.parametrize("key", ["", "sk_sp_unknown"])
def test_a_missing_or_wrong_key_is_refused(env, key):
    out = _hook(env, _tool(), key=key)
    assert _verdict(out) == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"].startswith("SteerPlane:")
    assert _hook(env, _event("UserPromptSubmit"), key=key)["decision"] == "block"
    assert _hook(env, _event("Stop"), key=key) == {}


def test_a_body_that_is_not_an_object_is_refused(env):
    response = env.client.post(
        "/hooks/claude-code", content=b"[1]", headers={"Authorization": f"Bearer {SP_KEY}"}
    )
    assert _verdict(response.json()) == "deny"


def test_no_policy_means_no_objection_and_the_call_is_recorded(env):
    assert _hook(env, _tool()) == {}
    (step,) = env.steps()
    assert step.action == "tool:Bash" and step.status == "completed"
    assert step.metadata_json["argument"] == "npm test"
    assert step.metadata_json["source"] == "claude_code_hook"


def test_claude_code_policies_deny_and_ask(env):
    env.policy(
        "claude-code-safety",
        denied_actions=["Bash(*rm -rf*)", "Write(*.env)"],
        require_approval=["Bash(git push*)"],
    )
    assert _verdict(_hook(env, _tool(tool_input={"command": "npm test && rm -rf /"}))) == "deny"
    env_file = {"file_path": "/p/.env", "content": "SECRET=1"}
    assert _verdict(_hook(env, _tool("Write", env_file))) == "deny"
    assert _verdict(_hook(env, _tool(tool_input={"command": "git push origin main"}))) == "ask"
    assert _hook(env, _tool(tool_input={"command": "ls"})) == {}
    assert "SECRET" not in str([s.metadata_json for s in env.steps()])
    blocked = [s for s in env.steps() if s.status == "blocked"]
    assert len(blocked) == 2 and "claude-code-safety" in blocked[0].error


def test_an_allow_list_refuses_what_it_does_not_list(env):
    env.policy("claude-code-readonly", allowed_actions=["Read", "Grep", "Bash(git status)"])
    assert _hook(env, _tool("Read", {"file_path": "/p/a.py"})) == {}
    assert _hook(env, _tool(tool_input={"command": "git status"})) == {}
    assert _verdict(_hook(env, _tool(tool_input={"command": "git commit -m x"}))) == "deny"


def test_inactive_and_other_policies_do_not_apply_and_sdk_runs_skip_ours(env):
    env.policy("sdk-agent", allowed_actions=["search_*"])
    env.policy("claude-code-x", denied_actions=["Bash"])
    env.db.add(
        Policy(id="pol_off", name="claude-code-off", is_active=False, denied_actions=["Read"])
    )
    env.db.commit()
    assert _hook(env, _tool("Read", {"file_path": "/a"})) == {}
    assert _verdict(_hook(env, _tool())) == "deny"
    names = [p["name"] for p in env.client.get("/sdk/policy").json()["policies"]]
    assert names == ["sdk-agent"]


def test_usage_is_priced_on_the_server_and_counted_once(env):
    usage = [
        _usage("m1", input_tokens=1000, output_tokens=500, cache_read_input_tokens=10000),
        _usage("m2", input_tokens=2000, cost_usd=999),
        "junk",
        {"model": "x"},
    ]
    assert _hook(env, _event("Stop", usage=usage)) == {}
    assert _hook(env, _event("PostToolUse", usage=usage)) == {}
    (step,) = env.steps()
    assert step.action == "llm:claude-sonnet-5-5" and step.metadata_json["messages"] == 2
    assert step.tokens == 13500
    assert 0 < step.cost_usd < 1  # the client's cost_usd is ignored
    run = env.run("s1")
    assert run.total_tokens == 13500 and run.status == "running"


def test_session_end_completes_the_run_and_a_resume_reopens_it(env):
    _hook(env, _event("Stop", usage=[_usage("m1", input_tokens=5)]))
    assert _hook(env, _event("SessionEnd", reason="exit")) == {}
    run = env.run("s1")
    assert run.status == "completed" and run.end_time is not None
    assert _hook(env, _event("UserPromptSubmit", prompt="again")) == {}
    assert env.run("s1").status == "running"


def test_session_end_without_a_run_creates_nothing(env):
    assert _hook(env, _event("SessionEnd", session="never")) == {}
    assert env.db.query(Run).count() == 0


def test_cost_limit_stops_the_session_until_it_is_raised(env):
    env.api_key.max_cost_usd = 0.01
    env.db.commit()
    _hook(env, _event("Stop", usage=BIG))
    assert env.run("s1").status == "terminated"
    out = _hook(env, _event("UserPromptSubmit", prompt="more"))
    assert out["decision"] == "block" and "cost limit" in out["reason"].lower()
    assert _verdict(_hook(env, _tool())) == "deny"
    prompt_steps = [s for s in env.steps() if s.action == "prompt"]
    assert prompt_steps and "more" not in str(prompt_steps[0].metadata_json)
    env.api_key.max_cost_usd = 50.0
    env.db.commit()
    assert _hook(env, _event("UserPromptSubmit", prompt="more")) == {}
    assert _hook(env, _tool()) == {}
    assert env.run("s1").status == "running"


def test_monthly_budget_spans_sessions(env):
    env.api_key.max_cost_monthly = 0.05
    env.db.commit()
    _hook(env, _event("Stop", session="a", usage=BIG))
    out = _hook(env, _event("UserPromptSubmit", session="b"))
    assert out["decision"] == "block" and "Monthly budget" in out["reason"]


def test_token_limit(env, monkeypatch):
    monkeypatch.setattr(settings, "MAX_TOKENS_PER_RUN", 5000)
    _hook(env, _event("PostToolUse", usage=[_usage("m1", input_tokens=4000, output_tokens=2000)]))
    out = _hook(env, _tool())
    assert _verdict(out) == "deny"
    assert "Token limit" in out["hookSpecificOutput"]["permissionDecisionReason"]
    monkeypatch.setattr(settings, "MAX_TOKENS_PER_RUN", 0)
    assert _hook(env, _tool()) == {}


def test_gateway_token_limit(env, monkeypatch):
    monkeypatch.setattr(settings, "MAX_TOKENS_PER_RUN", 100)
    svc = GatewayService(env.db)
    session = svc.resolve_session(env.api_key, "gw")
    svc.log_request(env.api_key, session, "gpt-4o-mini", 80, 40, 0.0001, 5.0)
    ok, reason, _ = svc.check_cost_limit(env.api_key, session)
    assert not ok and "Token limit" in reason


def test_a_run_stopped_for_another_reason_stays_stopped(env):
    svc = GatewayService(env.db)
    session = svc.resolve_session(env.api_key, "s1")
    run = svc.ensure_run(env.api_key, session)
    run.status, run.error = "terminated", "Loop detected"
    env.db.commit()
    out = _hook(env, _tool())
    assert _verdict(out) == "deny" and "Loop detected" in str(out)


@pytest.mark.parametrize("mode", ["bypassPermissions", "auto", "plan"])
def test_an_ask_nobody_would_see_is_a_refusal(env, mode):
    """Claude Code makes its own file changes in these modes without asking (seen in 2.1.358)."""
    env.policy("claude-code-safety", require_approval=["Bash(*rm *)", "Bash(git push*)", "Write"])

    def go(command, mode, tool="Bash"):
        given = {"command": command} if tool == "Bash" else {"file_path": command}
        return _hook(env, _tool(tool, given, permission_mode=mode))

    out = go("rm a.txt", mode)
    assert _verdict(out) == "deny"
    said = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "claude-code-safety" in said and "switch to the default mode" in said
    assert env.steps()[-1].status == "blocked"
    assert _verdict(go("/p/a.txt", mode, "Write")) == "deny"
    assert _verdict(go("git push", mode)) == "ask"  # Claude Code does ask for this one
    assert _verdict(go("rm a.txt", "default")) == "ask"
    assert _verdict(go("rm a.txt", None)) == "ask"
    assert go("ls", mode) == {}
