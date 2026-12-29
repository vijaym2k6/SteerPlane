"""One step for every agent: the generic Claude-style hook, the Hermes plugin,
``steerplane install`` (all agents found) and ``steerplane run`` (any program).
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error

import pytest

from steerplane import agent_hooks as ah
from steerplane import everywhere


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "sphome"))
    monkeypatch.setenv("STEERPLANE_API_KEY", "sk_sp_test_key")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.delenv("STEERPLANE_API_URL", raising=False)


class FakeServer:
    def __init__(self, answer=None):
        self.answer = {"decision": None, "reason": ""} if answer is None else answer
        self.calls: list[tuple[dict, str]] = []

    def __call__(self, body, key, url, timeout=ah._TIMEOUT_SEC):
        self.calls.append((body, url))
        return self.answer


@pytest.fixture()
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setattr(ah, "post", fake)
    return fake


def _event(**extra):
    return json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "cwd": "/work/app",
            "tool_name": "Bash",
            "tool_input": {"command": "rm -rf build"},
            **extra,
        }
    )


# ─── generic hook ────────────────────────────────────────────────────────


def test_generic_hook_posts_under_the_tools_own_name(server):
    out, code, message = ah.generic_hook(_event(), "Devin CLI")
    assert (out, code, message) == ({}, 0, "")
    body, url = server.calls[0]
    assert url.endswith("/hooks/devin-cli")
    assert body["tool_name"] == "Bash" and body["steerplane_tool_alias"] == "Bash"
    assert body["steerplane_arguments"] == ["rm -rf build"]
    assert body["cwd"] == "/work/app"


def test_generic_hook_refuses_in_every_format_at_once(server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: Bash is blocked"}
    out, code, message = ah.generic_hook(_event(), "devin")
    assert code == 2 and "blocked" in message
    assert out["decision"] == "block"
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_generic_hook_asks_where_the_tool_can(server):
    server.answer = {"decision": "ask", "reason": "SteerPlane: needs a person"}
    out, code, _ = ah.generic_hook(_event(), "qwen")
    assert code == 0 and out["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_generic_hook_maps_other_tool_names(server):
    ah.generic_hook(_event(tool_name="run_shell_command", tool_input={"command": "ls"}), "x")
    ah.generic_hook(_event(tool_name="write_to_file", tool_input={"path": "a.py"}), "x")
    aliases = [b["steerplane_tool_alias"] for b, _ in server.calls]
    assert aliases == ["Bash", "Write"]


def test_generic_hook_fails_closed_when_the_server_is_down(monkeypatch):
    def down(*a, **k):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(ah, "post", down)
    out, code, message = ah.generic_hook(_event(), "x")
    assert code == 2 and "couldn't reach" in message


def test_generic_hook_reads_tokens_from_a_claude_format_transcript(server, tmp_path):
    transcript = tmp_path / "t.jsonl"
    line = {
        "type": "assistant",
        "message": {
            "id": "msg_1",
            "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 100, "output_tokens": 20},
        },
    }
    transcript.write_text(json.dumps(line) + "\n", encoding="utf-8")
    ah.generic_hook(_event(transcript_path=str(transcript)), "x")
    ah.generic_hook(_event(transcript_path=str(transcript)), "x")
    first, second = server.calls[0][0], server.calls[1][0]
    assert first["steerplane_usage"][0]["input_tokens"] == 100
    assert "steerplane_usage" not in second  # counted once


def test_generic_hook_unreadable_event_is_refused():
    out, code, _ = ah.generic_hook("not json", "x")
    assert code == 2 and out["decision"] == "block"


def test_generic_name_is_url_safe():
    assert ah.generic_name("My Agent!") == "my-agent"
    assert ah.generic_name("") == "agent"
    assert ah.generic_name("???") == "agent"


# ─── Hermes plugin ───────────────────────────────────────────────────────


def _load_plugin(folder):
    spec = importlib.util.spec_from_file_location("sp_hermes_test", folder / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _plugin_with(monkeypatch, answer):
    folder = ah.write_hermes_plugin("http://localhost:9/hooks/hermes")
    plugin = _load_plugin(folder)
    sent = []

    def fake_urlopen(req, timeout=0):
        sent.append(json.loads(req.data.decode()))
        if isinstance(answer, Exception):
            raise answer
        return _Answer(json.dumps(answer).encode())

    monkeypatch.setattr(plugin.urllib.request, "urlopen", fake_urlopen)
    return plugin, sent, folder


def test_hermes_plugin_files(tmp_path):
    folder = ah.write_hermes_plugin()
    assert folder == tmp_path / "hermes" / "plugins" / "steerplane"
    assert {p.name for p in folder.iterdir()} >= {"plugin.yaml", "__init__.py", "content_scan.py"}
    assert "pre_tool_call" in (folder / "plugin.yaml").read_text()


def test_hermes_plugin_blocks_asks_and_allows(monkeypatch):
    plugin, sent, _ = _plugin_with(monkeypatch, {"decision": "deny", "reason": "SteerPlane: no"})
    out = plugin.on_pre_tool_call(
        tool_name="terminal", args={"command": "rm -rf /"}, session_id="h1"
    )
    assert out == {"action": "block", "message": "SteerPlane: no"}
    assert sent[0]["steerplane_tool_alias"] == "Bash"
    assert sent[0]["steerplane_arguments"] == ["rm -rf /"]
    assert sent[0]["session_id"] == "h1"

    plugin, _, _ = _plugin_with(monkeypatch, {"decision": "ask", "reason": "SteerPlane: ok?"})
    assert (
        plugin.on_pre_tool_call(tool_name="write_file", args={"path": "a"})["action"] == "approve"
    )

    plugin, _, _ = _plugin_with(monkeypatch, {"decision": None, "reason": ""})
    assert plugin.on_pre_tool_call(tool_name="read_file", args={"path": "a"}) is None


def test_hermes_plugin_fails_closed(monkeypatch):
    plugin, _, _ = _plugin_with(monkeypatch, urllib.error.URLError("down"))
    out = plugin.on_pre_tool_call(tool_name="terminal", args={"command": "ls"})
    assert out["action"] == "block" and "couldn't reach" in out["message"]


def test_hermes_plugin_counts_tokens(monkeypatch):
    plugin, sent, _ = _plugin_with(monkeypatch, {"decision": None})
    plugin.on_post_api_request(
        usage={"input_tokens": 50, "output_tokens": 7, "cache_read_tokens": 400},
        model="openai/gpt-4o-mini",
        session_id="h1",
        api_request_id="r1",
    )
    item = sent[0]["steerplane_usage"][0]
    assert item["input_tokens"] == 50 and item["cache_read_input_tokens"] == 400
    assert item["message_id"] == "hermes:r1"


def test_hermes_plugin_reads_the_saved_key(monkeypatch):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    ah.save_key("sk_sp_saved_key")
    plugin, _, _ = _plugin_with(monkeypatch, {"decision": None})
    assert plugin._key() == "sk_sp_saved_key"


def test_install_hermes_enables_the_plugin(monkeypatch):
    ran = []
    monkeypatch.setattr(ah.subprocess, "run", lambda args, **k: ran.append(args))
    folder, command, did = ah.install_hermes(hermes="hermes-exe")
    assert did and ran == [["hermes-exe", "plugins", "enable", "steerplane"]]
    assert (folder / "__init__.py").exists()


# ─── install everywhere ──────────────────────────────────────────────────


def test_install_all_only_touches_agents_that_are_installed(monkeypatch):
    monkeypatch.setattr(
        everywhere,
        "detect",
        lambda: (
            {a: "" for a in everywhere.ALL_AGENTS}
            | {"hermes": "/bin/hermes", "copilot": "/bin/copilot"}
        ),
    )
    done = []
    monkeypatch.setattr(
        everywhere,
        "install_one",
        lambda agent, url=None, key=None: (done.append(agent) or "p", "n"),
    )
    results = {r.agent: r for r in everywhere.install_all()}
    assert sorted(done) == ["copilot", "hermes"]
    assert results["codex"].note == "not installed" and results["hermes"].done


def test_install_all_keeps_going_when_one_agent_fails(monkeypatch):
    monkeypatch.setattr(everywhere, "detect", lambda: {a: "x" for a in everywhere.ALL_AGENTS})

    def install_one(agent, url=None, key=None):
        if agent == "codex":
            raise ValueError("broken hooks.json")
        return "p", "n"

    monkeypatch.setattr(everywhere, "install_one", install_one)
    results = {r.agent: r for r in everywhere.install_all()}
    assert "broken" in results["codex"].note
    assert all(r.done for a, r in results.items() if a != "codex")


def test_install_all_dry_run_changes_nothing(monkeypatch):
    monkeypatch.setattr(everywhere, "detect", lambda: {a: "x" for a in everywhere.ALL_AGENTS})
    monkeypatch.setattr(everywhere, "install_one", lambda *a, **k: pytest.fail("installed"))
    assert {r.note for r in everywhere.install_all(dry_run=True)} == {"would install"}


def test_install_all_with_own_server_uses_its_hook_urls(monkeypatch):
    monkeypatch.setattr(everywhere, "detect", lambda: {"hermes": "x"})
    seen = {}
    monkeypatch.setattr(
        everywhere,
        "install_one",
        lambda agent, url=None, key=None: (seen.setdefault(agent, url), "n"),
    )
    everywhere.install_all(only=["hermes"], url_base="https://sp.example.com/")
    assert seen == {"hermes": "https://sp.example.com/hooks/hermes"}


# ─── run any program through the gateway ─────────────────────────────────


def test_gateway_env_points_openai_and_anthropic_clients_at_steerplane():
    env = everywhere.gateway_env("Aider", "sk_sp_k", "https://api.example.com/")
    assert env["OPENAI_BASE_URL"] == "https://api.example.com/gateway/agents/aider/v1"
    assert env["ANTHROPIC_BASE_URL"] == "https://api.example.com/gateway/agents/aider"
    assert env["OPENAI_API_KEY"] == env["ANTHROPIC_API_KEY"] == "sk_sp_k"


def test_run_starts_the_program_with_those_variables(monkeypatch):
    got = {}

    def call(args, env):
        got["args"], got["env"] = args, env
        return 0

    monkeypatch.setattr(everywhere.subprocess, "call", call)
    assert everywhere.run([sys.executable, "-c", "pass"], name="my-bot") == 0
    assert got["env"]["OPENAI_BASE_URL"].endswith("/gateway/agents/my-bot/v1")
    assert got["env"]["OPENAI_API_KEY"] == "sk_sp_test_key"


def test_run_needs_a_key(monkeypatch):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    with pytest.raises(ValueError, match="no SteerPlane key"):
        everywhere.run(["aider"])


# What each tool's own documentation says it sends.
_THEIR_EVENTS = {
    "droid": {
        "hook_event_name": "PreToolUse",
        "tool_name": "Execute",
        "tool_input": {"command": "ls"},
    },
    "augment": {
        "hook_event_name": "PreToolUse",
        "tool_name": "launch-process",
        "tool_input": {"command": "ls"},
    },
    "goose": {
        "event": "PreToolUse",
        "tool_name": "shell",
        "tool_input": {"command": "ls"},
        "working_dir": "/work/shop",
    },
    "openhands": {
        "event_type": "PreToolUse",
        "tool_name": "terminal",
        "tool_input": {"command": "ls"},
        "working_dir": "/work/shop",
    },
    "grok": {
        "hookEventName": "pre_tool_use",
        "sessionId": "s1",
        "toolName": "run_terminal_command",
        "toolInput": {"command": "ls"},
        "workspaceRoot": "/work/shop",
    },
}


@pytest.mark.parametrize("tool", _THEIR_EVENTS)
def test_field_names_each_tool_uses(server, tool):
    out, code, _ = ah.generic_hook(json.dumps({"session_id": "s1", **_THEIR_EVENTS[tool]}), tool)
    assert (out, code) == ({}, 0)
    sent = server.calls[-1][0]
    assert sent["session_id"] == "s1" and sent["steerplane_arguments"] == ["ls"]
    assert sent["steerplane_tool_alias"] == "Bash"
    if "working_dir" in _THEIR_EVENTS[tool] or "workspaceRoot" in _THEIR_EVENTS[tool]:
        assert sent["cwd"] == "/work/shop"


def test_a_prompt_event_named_the_goose_way_is_checked(server):
    ah.generic_hook(json.dumps({"event": "UserPromptSubmit", "session_id": "s1"}), "goose")
    assert server.calls[-1][0]["hook_event_name"] == "UserPromptSubmit"
