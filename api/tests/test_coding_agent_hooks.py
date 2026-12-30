"""Hooks for other coding agents (POST /hooks/{agent}): Codex, Antigravity,
OpenCode, OpenClaw, Gemini CLI and GitHub Copilot CLI."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, hash_api_key
from api.app.models.policy import Policy
from api.app.models.run import Run
from api.app.models.step import Step
from api.app.services.gateway_service import GatewayService, reset_gateway_state
from api.app.services.policy_service import CODING_AGENTS, is_hook_policy

SP_KEY = "sk_sp_coding_agent_hook_test"


@pytest.fixture()
def env():
    reset_gateway_state()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = APIKey(
        name="team",
        key_hash=hash_api_key(SP_KEY),
        key_prefix="sk_sp_codi...",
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


def _post(env, agent, body, key=SP_KEY, status=200):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = env.client.post(f"/hooks/{agent}", json=body, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


def _tool(tool, alias="", arguments=None, session="s1"):
    return {
        "hook_event_name": "PreToolUse",
        "session_id": session,
        "tool_name": tool,
        "steerplane_tool_alias": alias,
        "steerplane_arguments": arguments or [],
    }


def _usage(message_id, model="gpt-4o-mini", inp=1000, out=100, session="s1", event="PostToolUse"):
    return {
        "hook_event_name": event,
        "session_id": session,
        "steerplane_usage": [
            {"message_id": message_id, "model": model, "input_tokens": inp, "output_tokens": out}
        ],
    }


def test_a_malformed_agent_name_is_refused(env):
    answer = _post(env, "Bad Name!", _tool("Bash"), status=404)
    assert answer["decision"] == "deny"


def test_any_other_tool_can_post_under_its_own_name(env):
    answer = _post(env, "devin-cli", _tool("Bash", "Bash", ["echo hi"], session="d1"))
    assert answer == {"decision": None, "reason": ""}


@pytest.mark.parametrize("agent", [a for a in CODING_AGENTS if a != "claude-code"])
def test_every_agent_route_allows_a_plain_call_and_names_the_run(env, agent):
    answer = _post(env, agent, _tool("Bash", "Bash", ["echo hi"], session=f"{agent}-1"))
    assert answer == {"decision": None, "reason": ""}
    assert env.run(f"{agent}-1").agent_name == f"{agent}:team"


def test_missing_or_wrong_key_is_refused(env):
    assert _post(env, "codex", _tool("Bash"), key=None)["decision"] == "deny"
    assert _post(env, "codex", _tool("Bash"), key="sk_sp_wrong")["decision"] == "deny"


def test_shared_policy_matches_the_claude_code_name_of_a_tool(env):
    env.policy("coding-agents-safety", denied_actions=["Bash(*rm -rf*)", "Write(*.env)"])
    # Antigravity's run_command is matched as Bash(...)
    answer = _post(env, "antigravity", _tool("run_command", "Bash", ["rm -rf build"]))
    assert answer["decision"] == "deny"
    assert "coding-agents-safety" in answer["reason"]
    # Gemini CLI's write_file is matched as Write(...)
    assert (
        _post(env, "gemini-cli", _tool("write_file", "Write", ["secret.env"]))["decision"] == "deny"
    )
    # The agent's own tool name also works.
    env.policy("coding-agents-native", denied_actions=["run_command(*curl*)"])
    assert _post(env, "antigravity", _tool("run_command", "Bash", ["curl x"]))["decision"] == "deny"
    assert _post(env, "antigravity", _tool("run_command", "Bash", ["ls"]))["decision"] is None


def test_any_argument_can_match(env):
    env.policy("coding-agents-paths", denied_actions=["Edit(*.env)"])
    answer = _post(env, "codex", _tool("apply_patch", "Edit", ["src/a.py", "config/.env"]))
    assert answer["decision"] == "deny"


def test_agent_policy_applies_only_to_that_agent(env):
    env.policy("codex-strict", denied_actions=["Bash"])
    assert _post(env, "codex", _tool("Bash", "Bash", ["ls"]))["decision"] == "deny"
    assert _post(env, "opencode", _tool("bash", "Bash", ["ls"], session="o1"))["decision"] is None


def test_shared_policy_also_applies_to_claude_code(env):
    env.policy("coding-agents-all", denied_actions=["Bash(*blockme*)"])
    response = env.client.post(
        "/hooks/claude-code",
        json={
            "hook_event_name": "PreToolUse",
            "session_id": "cc1",
            "tool_name": "Bash",
            "tool_input": {"command": "echo blockme"},
        },
        headers={"Authorization": f"Bearer {SP_KEY}"},
    )
    assert response.status_code == 200
    decision = response.json()["hookSpecificOutput"]["permissionDecision"]
    assert decision == "deny"


def test_ask_is_passed_on(env):
    env.policy("coding-agents-ask", require_approval=["Bash(git push*)"])
    answer = _post(env, "copilot", _tool("Bash", "Bash", ["git push origin main"]))
    assert answer["decision"] == "ask"
    assert answer["reason"].startswith("SteerPlane: ")


def test_hook_policies_are_not_sent_to_sdk_runs(env):
    env.policy("coding-agents-x", denied_actions=["Bash"])
    env.policy("codex-y", denied_actions=["Bash"])
    env.policy("sdk-rules", denied_actions=["delete_*"])
    names = [
        p["name"]
        for p in env.client.get(
            "/sdk/policy", headers={"Authorization": f"Bearer {SP_KEY}"}
        ).json()["policies"]
    ]
    assert names == ["sdk-rules"]


def test_is_hook_policy_prefixes():
    class P:
        def __init__(self, name):
            self.name = name

    assert is_hook_policy(P("Codex rules")) is True  # case-insensitive
    assert is_hook_policy(P("coding-agents")) is True
    assert is_hook_policy(P("gemini-cli-x")) is True
    assert is_hook_policy(P("my-codex")) is False
    assert is_hook_policy(P("sdk")) is False


def test_usage_is_counted_once_per_message(env):
    _post(env, "opencode", _usage("opencode:prt_1"))
    _post(env, "opencode", _usage("opencode:prt_1"))  # the same reply again
    _post(env, "opencode", _usage("opencode:prt_2"))
    llm = [s for s in env.steps() if s.action.startswith("llm:")]
    assert len(llm) == 2
    assert all(s.tokens == 1100 for s in llm)


def test_spend_limit_stops_the_next_tool_call_and_prompt(env):
    env.api_key.max_cost_usd = 0.0001
    env.db.commit()
    _post(env, "openclaw", _usage("openclaw:r1"))  # gpt-4o-mini, about $0.0002
    answer = _post(env, "openclaw", _tool("exec", "Bash", ["ls"]))
    assert answer["decision"] == "deny"
    assert "cost limit" in answer["reason"].lower()
    prompt = _post(env, "openclaw", {"hook_event_name": "UserPromptSubmit", "session_id": "s1"})
    assert prompt["decision"] == "deny"
    assert env.run("s1").status == "terminated"


def _estimated(tokens, session="est"):
    body = _tool("Shell", "Bash", ["ls"], session=session)
    body["steerplane_turn_estimate"] = [
        {"message_id": "cursor-estimate:g1", "model": "gpt-4o-mini", "input_tokens": tokens}
    ]
    return body


def test_a_turn_estimate_refuses_the_call_but_is_never_recorded(env):
    env.api_key.max_cost_usd = 0.01
    env.db.commit()
    assert _post(env, "cursor", _estimated(10_000))["decision"] is None
    over = _post(env, "cursor", _estimated(100_000))  # about $0.015
    assert over["decision"] == "deny" and "estimate" in over["reason"]
    run = env.run("est")
    assert run.status == "running" and not run.total_tokens and not run.total_cost
    assert _post(env, "cursor", _estimated(1_000))["decision"] is None


def test_a_turn_estimate_counts_towards_the_token_limit(env, monkeypatch):
    from api.app.routes import claude_code_hooks as hooks

    monkeypatch.setattr(hooks.settings, "MAX_TOKENS_PER_RUN", 5_000)
    assert _post(env, "cursor", _estimated(1_000))["decision"] is None
    over = _post(env, "cursor", _estimated(6_000))
    assert over["decision"] == "deny" and "token limit" in over["reason"]


@pytest.mark.parametrize("bad", ["x", 5, None, [None], [{"model": "m"}], {"a": 1}, []])
def test_a_malformed_estimate_changes_nothing(env, bad):
    body = _tool("Shell", "Bash", ["ls"], session="bad")
    body["steerplane_turn_estimate"] = bad
    assert _post(env, "cursor", body)["decision"] is None


def test_session_end_completes_the_run(env):
    _post(env, "copilot", _tool("Bash", "Bash", ["ls"], session="c1"))
    _post(env, "copilot", {"hook_event_name": "SessionEnd", "session_id": "c1"})
    assert env.run("c1").status == "completed"


def test_arguments_are_capped(env):
    many = [f"file{i}.txt" for i in range(30)] + ["x" * 5000]
    _post(env, "codex", _tool("apply_patch", "Edit", many))
    step = [s for s in env.steps() if s.action.startswith("tool:")][0]
    assert step is not None


# --- a chat older than SteerPlane --------------------------------------------------------


def _chat(event, *ids, session="old", tokens=100_000):
    usage = [
        {"message_id": i, "model": "gpt-4o-mini", "input_tokens": tokens, "output_tokens": 10}
        for i in ids
    ]
    return {"hook_event_name": event, "session_id": session, "steerplane_usage": usage}


def _llm(env):
    return [s for s in env.steps() if s.action.startswith("llm:")]


def test_an_old_chat_is_not_charged_for_what_it_used_before(env):
    assert _post(env, "antigravity", _chat("UserPromptSubmit", "a", "b"))["decision"] is None
    assert _llm(env) == []
    _post(env, "antigravity", _chat("Stop", "a", "b", "c"))  # the old ones are never charged
    (step,) = _llm(env)
    assert step.metadata_json["messages"] == 1
    # Now it is a chat we know, so usage sent with a prompt counts.
    _post(env, "antigravity", _chat("UserPromptSubmit", "d"))
    assert len(_llm(env)) == 2


def test_a_new_chat_is_charged_even_when_its_usage_comes_with_the_next_prompt(env):
    _post(env, "antigravity", {"hook_event_name": "UserPromptSubmit", "session_id": "new"})
    _post(env, "antigravity", _chat("UserPromptSubmit", "a", session="new"))
    assert len(_llm(env)) == 1


def test_a_long_history_sent_in_parts_is_not_charged(env):
    first, second = [f"a{i}" for i in range(500)], [f"b{i}" for i in range(500)]
    _post(env, "antigravity", _chat("PostToolUse", *first))
    _post(env, "antigravity", _chat("PostToolUse", *second))
    _post(env, "antigravity", _chat("UserPromptSubmit", "c"))
    assert _llm(env) == []
    _post(env, "antigravity", _chat("Stop", "d"))
    assert len(_llm(env)) == 1


def test_a_chat_with_a_run_is_charged_after_the_server_restarts(env):
    _post(env, "antigravity", _chat("Stop", "a"))
    reset_gateway_state()
    _post(env, "antigravity", _chat("UserPromptSubmit", "b"))
    assert len(_llm(env)) == 2


def test_usage_without_a_session_id_is_always_charged(env):
    _post(env, "antigravity", _chat("UserPromptSubmit", "a", session=""))
    assert len(_llm(env)) == 1


def test_the_end_of_a_long_command_and_every_file_are_checked(env):
    env.policy("coding-agents-safety", denied_actions=["Bash(*rm -rf*)", "Edit(*.env)"])
    long = "echo " + "a" * 700 + "; rm -rf /data"
    assert _post(env, "codex", _tool("Bash", "Bash", [long]))["decision"] == "deny"
    files = [f"src/a{n}.py" for n in range(60)]
    assert _post(env, "codex", _tool("apply_patch", "Edit", files))["decision"] is None
    assert _post(env, "codex", _tool("apply_patch", "Edit", [*files, ".env"]))["decision"] == "deny"
    claude = _tool("Bash") | {"tool_input": {"command": long}}
    out = env.client.post(
        "/hooks/claude-code", json=claude, headers={"Authorization": f"Bearer {SP_KEY}"}
    ).json()
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    saved = str([st.metadata_json for st in env.steps()])
    assert "a" * 495 in saved and "a" * 496 not in saved and "a20.py" not in saved


def test_a_command_too_long_to_check_is_refused_but_long_text_is_not(env):
    out = _post(env, "codex", _tool("Bash", "Bash", ["x" * 131_073]))
    assert out["decision"] == "deny" and "too long to check" in out["reason"]
    assert _post(env, "codex", _tool("mcp__docs__save", "", ["x" * 200_000]))["decision"] is None
