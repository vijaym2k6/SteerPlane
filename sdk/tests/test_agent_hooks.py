"""Hook commands and plugins for Codex, Antigravity, Gemini CLI, Copilot CLI,
OpenCode and OpenClaw (steerplane.agent_hooks).

The payload shapes used here were captured from real runs of each agent
(Codex 0.174.0, agy 1.0.14, Gemini CLI 0.72.0, Copilot CLI 1.0.67,
OpenCode 1.19.5, OpenClaw 2026.12.3).
"""

from __future__ import annotations

import json
import subprocess
import sys
import shutil
import urllib.error

import pytest

from steerplane import agent_hooks as ah


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "sphome"))
    monkeypatch.setenv("STEERPLANE_API_KEY", "sk_sp_test_key")
    monkeypatch.delenv("STEERPLANE_API_URL", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    monkeypatch.delenv("GEMINI_CLI_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)


class FakeServer:
    """Stands in for ``ah.post``: records bodies, answers with ``answer``."""

    def __init__(self, answer=None, error=None):
        self.answer = {"decision": None, "reason": ""} if answer is None else answer
        self.error = error
        self.bodies: list[dict] = []

    def __call__(self, body, key, url, timeout=ah._TIMEOUT_SEC):
        self.bodies.append(body)
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture()
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setattr(ah, "post", fake)
    return fake


URL = "http://localhost:9/hooks/x"


# ─── what a tool acts on ─────────────────────────────────────────────────


def test_arguments_take_commands_paths_and_urls_only():
    args = ah.extract_arguments(
        "write_file", {"file_path": "a/.env", "content": "SECRET=1", "url": "https://x"}
    )
    assert args == ["a/.env", "https://x"]  # never the content


def test_patch_gives_file_names_not_contents():
    patch = (
        "*** Begin Patch\n*** Add File: .env\n+TOKEN=abc\n"
        "*** Update File: src/app.py\n@@\n-a\n+b\n*** End Patch"
    )
    assert ah.extract_arguments("apply_patch", {"input": patch}) == [".env", "src/app.py"]
    # Codex often runs apply_patch through its shell tool.
    shell = {"command": f"apply_patch << 'PATCH'\n{patch}\nPATCH"}
    assert ah.extract_arguments("Bash", shell) == [".env", "src/app.py"]


def test_long_commands_and_big_patches_are_sent_whole():
    long = "echo " + "y" * 100_000 + "; rm -rf /"
    assert ah.extract_arguments("Bash", {"command": long}) == [long]
    patch = "*** Begin Patch\n" + "".join(f"*** Update File: f{n}.py\n" for n in range(60))
    assert len(ah.extract_arguments("apply_patch", {"command": patch})) == 60


def test_arguments_are_capped():
    args = ah.extract_arguments("x", {"command": "y" * 500_000, "path": ["p"] * 3})
    assert len(args[0]) == ah._ARG_CAP
    assert args[1:] == ["p"]  # duplicates dropped


def test_tool_aliases():
    assert ah.tool_alias("codex", "Bash") == "Bash"
    assert ah.tool_alias("codex", "apply_patch") == "Edit"
    assert (
        ah.tool_alias("codex", "Bash", {"command": "apply_patch <<X\n*** Begin Patch\n"}) == "Edit"
    )
    assert ah.tool_alias("antigravity", "run_command") == "Bash"
    assert (
        ah.tool_alias("antigravity", "call_mcp_tool", {"ServerName": "gh", "ToolName": "push"})
        == "mcp__gh__push"
    )
    assert ah.tool_alias("gemini-cli", "write_file") == "Write"
    assert ah.tool_alias("openclaw", "exec") == "Bash"
    assert ah.tool_alias("opencode", "bash") == "Bash"


# ─── talking to the server ───────────────────────────────────────────────


def test_no_key_refuses_without_calling(monkeypatch, server):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    verdict = ah.ask_server({}, URL)
    assert verdict.decision == "deny" and not verdict.reached and not verdict.unreachable
    assert server.bodies == []


def test_unreachable_server_refuses(monkeypatch):
    def boom(*a, **k):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(ah, "post", boom)
    verdict = ah.ask_server({}, URL)
    assert verdict.decision == "deny" and verdict.unreachable and not verdict.reached


def test_unreadable_answer_refuses(monkeypatch):
    def bad(*a, **k):
        raise ValueError("not json")

    monkeypatch.setattr(ah, "post", bad)
    assert ah.ask_server({}, URL).decision == "deny"
    monkeypatch.setattr(ah, "post", lambda *a, **k: ["not", "a", "dict"])
    verdict = ah.ask_server({}, URL)
    assert verdict.decision == "deny" and verdict.unreachable


def test_server_decisions_pass_through(server):
    assert ah.ask_server({}, URL).decision is None
    server.answer = {"decision": "ask", "reason": "SteerPlane: approve?"}
    verdict = ah.ask_server({}, URL)
    assert (verdict.decision, verdict.reason, verdict.reached) == (
        "ask",
        "SteerPlane: approve?",
        True,
    )


# ─── Codex ───────────────────────────────────────────────────────────────


def test_codex_usage_subtracts_cache_reads_and_writes():
    # Codex's own test (codex-api/src/sse/responses.rs): input 100 = 40 cached + 60 written.
    items = ah.codex_usage(
        {
            "model": "gpt-5-mini",
            "request_id": "r1",
            "attempt_number": 1,
            "token_usage": {
                "input_tokens": 100,
                "cached_input_tokens": 40,
                "cache_write_input_tokens": 60,
                "output_tokens": 10,
                "reasoning_output_tokens": 5,
                "total_tokens": 110,
            },
        }
    )
    assert items == [
        {
            "message_id": "codex:r1:1",
            "model": "gpt-5-mini",
            "input_tokens": 0,
            "output_tokens": 10,  # reasoning is already inside output
            "cache_read_input_tokens": 40,
            "cache_creation_input_tokens": 60,
        }
    ]


def test_codex_deny_and_ask_become_a_refusal(server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: no"}
    out, _ = ah.codex_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "Bash",
            "tool_input": {"command": "rm -rf /"},
        },
        URL,
    )
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert server.bodies[0]["steerplane_arguments"] == ["rm -rf /"]
    server.answer = {"decision": "ask", "reason": "SteerPlane: approve"}
    out, _ = ah.codex_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "Bash",
            "tool_input": {"command": "git push"},
        },
        URL,
    )
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "can't ask" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_codex_allow_prints_nothing_and_stop_prints_json(server):
    out, _ = ah.codex_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        },
        URL,
    )
    assert out is None
    assert ah.codex_handle({"hook_event_name": "Stop", "session_id": "s"}, URL)[0] == {}


# ─── Antigravity ─────────────────────────────────────────────────────────


def _agy_tool(name="run_command", args=None):
    return {
        "hookEventName": "PreToolUse",
        "conversationId": "c1",
        "toolCall": {"id": "t1", "name": name, "args": args or {"CommandLine": "ls"}},
    }


def test_antigravity_decisions(server):
    assert ah.antigravity_handle(_agy_tool(), URL)[0] == {"decision": "allow"}
    server.answer = {"decision": "ask", "reason": "SteerPlane: approve"}
    assert ah.antigravity_handle(_agy_tool(), URL)[0]["decision"] == "force_ask"
    server.answer = {"decision": "deny", "reason": "SteerPlane: no"}
    out = ah.antigravity_handle(_agy_tool("write_file", {"TargetFile": "a/.env"}), URL)[0]
    assert out == {"decision": "deny", "reason": "SteerPlane: no"}
    assert server.bodies[-1]["steerplane_tool_alias"] == "Write"
    assert server.bodies[-1]["steerplane_arguments"] == ["a/.env"]


def test_antigravity_sends_its_folder(server):
    # Payload shape from a real Antigravity run: the folder is in cwd and workspacePaths.
    event = _agy_tool("write_file", {"Path": r"C:\ws\out\note.txt", "Content": "x"})
    event["cwd"] = r"C:\ws"
    ah.antigravity_handle(event, URL)
    assert server.bodies[-1]["cwd"] == r"C:\ws"
    assert server.bodies[-1]["steerplane_arguments"] == [r"C:\ws\out\note.txt"]
    del event["cwd"]
    event["workspacePaths"] = [r"D:\proj", r"E:\other"]
    ah.antigravity_handle(event, URL)
    assert server.bodies[-1]["cwd"] == r"D:\proj"
    ah.antigravity_handle(_agy_tool(), URL)
    assert server.bodies[-1]["cwd"] == ""


def test_antigravity_usage_reads_new_lines_once(tmp_path, server):
    transcript = tmp_path / "transcript.jsonl"
    rows = [
        {
            "step_index": 1,
            "model": "gemini-x",
            "input_tokens": 32453,
            "cache_read_tokens": 0,
            "output_tokens": 109,
        },
        {"step_index": 2, "type": "TOOL"},
        {
            "step_index": 3,
            "model": "gemini-x",
            "input_tokens": 2192,
            "cache_read_tokens": 30404,
            "output_tokens": 17,
        },
    ]
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    event = {
        "hookEventName": "PreInvocation",
        "conversationId": "c1",
        "transcriptPath": str(transcript),
    }
    ah.antigravity_handle({**event, "hookEventName": "PostInvocation"}, URL)
    usage = server.bodies[-1]["steerplane_usage"]
    assert [u["input_tokens"] for u in usage] == [32453, 2192]  # cache is not inside input
    assert [u["cache_read_input_tokens"] for u in usage] == [0, 30404]
    ah.antigravity_handle(event, URL)
    assert "steerplane_usage" not in server.bodies[-1]  # nothing new


def test_antigravity_old_chat_is_not_charged_when_steerplane_first_sees_it(tmp_path, server):
    transcript = tmp_path / "old.jsonl"

    def reply(step):
        row = {"step_index": step, "model": "gemini-x", "input_tokens": step, "output_tokens": 1}
        with transcript.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    reply(1)
    reply(2)
    event = {"conversationId": "old", "transcriptPath": str(transcript)}
    server.error = urllib.error.URLError("refused")  # even if the server is down at first
    ah.antigravity_handle({**event, "hookEventName": "PreInvocation"}, URL)
    server.error = None
    reply(3)
    ah.antigravity_handle({**event, "hookEventName": "PostInvocation"}, URL)
    assert [u["input_tokens"] for u in server.bodies[-1]["steerplane_usage"]] == [3]


def test_antigravity_over_limit_terminates_the_turn(server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: limit"}
    out = ah.antigravity_handle({"hookEventName": "PreInvocation", "conversationId": "c"}, URL)[0]
    assert out["terminationBehavior"] == "terminate"


def test_antigravity_unreachable_does_not_terminate_but_blocks_tools(monkeypatch):
    def boom(*a, **k):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(ah, "post", boom)
    assert (
        ah.antigravity_handle({"hookEventName": "PreInvocation", "conversationId": "c"}, URL)[0]
        == {}
    )
    assert ah.antigravity_handle(_agy_tool(), URL)[0]["decision"] == "deny"


# ─── Gemini CLI ──────────────────────────────────────────────────────────


def _gemini_file(tmp_path):
    path = tmp_path / "session.jsonl"
    reply = {
        "id": "m1",
        "type": "gemini",
        "model": "gemini-2.5-flash",
        "content": "",
        "tokens": {
            "input": 1000,
            "output": 20,
            "cached": 400,
            "thoughts": 5,
            "tool": 0,
            "total": 1025,
        },
    }
    lines = [
        {"sessionId": "s", "kind": "main"},
        {"id": "u1", "type": "user", "content": [{"text": "go"}]},
        reply,
        {"$set": {"lastUpdated": "x"}},
        {**reply, "toolCalls": [{"name": "run_shell_command"}]},  # same reply, rewritten
        {
            "id": "m2",
            "type": "gemini",
            "model": "gemini-2.5-flash",
            "content": "done",
            "tokens": {
                "input": 1100,
                "output": 3,
                "cached": 800,
                "thoughts": 0,
                "tool": 7,
                "total": 1110,
            },
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    return path


def test_gemini_usage_from_jsonl(tmp_path):
    state: dict = {}
    items = ah.gemini_usage({"transcript_path": str(_gemini_file(tmp_path))}, state)
    assert items == [
        {
            "message_id": "gemini:m1",
            "model": "gemini-2.5-flash",
            "input_tokens": 600,
            "output_tokens": 25,
            "cache_read_input_tokens": 400,
        },
        {
            "message_id": "gemini:m2",
            "model": "gemini-2.5-flash",
            "input_tokens": 307,
            "output_tokens": 3,
            "cache_read_input_tokens": 800,
        },
    ]
    assert ah.gemini_usage({"transcript_path": str(_gemini_file(tmp_path))}, state) == []


def test_gemini_usage_from_one_json_document(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps(
            {
                "messages": [
                    {
                        "id": "a",
                        "type": "gemini",
                        "model": "gemini-2.5-pro",
                        "tokens": {"input": 10, "output": 2, "cached": 0, "thoughts": 1, "tool": 0},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    items = ah.gemini_usage({"transcript_path": str(path)}, {})
    assert [(i["input_tokens"], i["output_tokens"]) for i in items] == [(10, 3)]


def test_gemini_before_tool_sends_usage_then_decides(tmp_path, server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: limit"}
    out, _ = ah.gemini_handle(
        {
            "hook_event_name": "BeforeTool",
            "session_id": "g1",
            "tool_name": "run_shell_command",
            "tool_input": {"command": "ls"},
            "transcript_path": str(_gemini_file(tmp_path)),
        },
        URL,
    )
    assert out == {"decision": "deny", "reason": "SteerPlane: limit"}
    body = server.bodies[-1]
    assert body["steerplane_tool_alias"] == "Bash" and len(body["steerplane_usage"]) == 2


# ─── Copilot CLI ─────────────────────────────────────────────────────────


def _copilot_events(tmp_path, session="abc-123"):
    folder = tmp_path / ".copilot" / "session-state" / session
    folder.mkdir(parents=True)
    record = {
        "type": "session.usage_record",
        "id": "rec-1",
        "data": {
            "usage": {
                "model": "gpt-6-luna",
                "inputTokens": 16966,
                "outputTokens": 110,
                "cacheReadTokens": 0,
                "cacheWriteTokens": 16963,
                "copilotUsage": {
                    "tokenDetails": [
                        {"tokenType": "input", "tokenCount": 3},
                        {"tokenType": "cache_read", "tokenCount": 0},
                        {"tokenType": "cache_write", "tokenCount": 16963},
                        {"tokenType": "output", "tokenCount": 110},
                    ]
                },
            }
        },
    }
    (folder / "events.jsonl").write_text(
        json.dumps({"type": "session.start"}) + "\n" + json.dumps(record) + "\n", encoding="utf-8"
    )
    return folder


def test_copilot_usage_from_session_events(tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / ".copilot"))
    _copilot_events(tmp_path)
    state: dict = {}
    items = ah.copilot_usage({"session_id": "abc-123"}, state)
    assert items == [
        {
            "message_id": "copilot:rec-1",
            "model": "gpt-6-luna",
            "input_tokens": 3,
            "output_tokens": 110,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 16963,
        }
    ]
    assert ah.copilot_usage({"session_id": "abc-123"}, state) == []


def test_copilot_old_chat_is_charged_from_the_latest_prompt(tmp_path, server):
    log = tmp_path / "events.jsonl"

    def write(*rows):
        with log.open("a", encoding="utf-8") as handle:
            handle.writelines(json.dumps(r) + "\n" for r in rows)

    def call(i):
        usage = {"model": "m", "inputTokens": i, "outputTokens": 1}
        return {"type": "session.usage_record", "id": f"r{i}", "data": {"usage": usage}}

    prompt = {"type": "user.message", "data": {"content": "hi"}}
    write(prompt, call(1), call(2), prompt, call(3))
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "old",
        "tool_name": "Bash",
        "tool_input": {},
        "transcript_path": str(log),
    }
    server.error = urllib.error.URLError("refused")
    ah.copilot_handle(event, URL)
    server.error = None
    write(prompt, call(4))
    ah.copilot_handle(event, URL)
    assert [u["message_id"] for u in server.bodies[-1]["steerplane_usage"]] == [
        "copilot:r3",
        "copilot:r4",
    ]


def test_gemini_old_chat_is_not_charged_when_steerplane_first_sees_it(tmp_path, server):
    chat = tmp_path / "chat.jsonl"
    chat.write_text(json.dumps({"sessionId": "old", "kind": "main"}) + "\n")

    def reply(i):
        row = {"id": f"g{i}", "type": "gemini", "model": "m", "tokens": {"input": i, "output": 1}}
        with chat.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    reply(1)
    event = {"session_id": "old", "transcript_path": str(chat)}
    ah.gemini_handle({**event, "hook_event_name": "BeforeAgent"}, URL)
    assert "steerplane_usage" not in server.bodies[-1]
    reply(2)
    ah.gemini_handle({**event, "hook_event_name": "AfterAgent"}, URL)
    assert [u["message_id"] for u in server.bodies[-1]["steerplane_usage"]] == ["gemini:g2"]


def test_copilot_session_id_cannot_leave_the_folder():
    assert ah.copilot_events_path({"session_id": "../../etc"}) is None
    assert ah.copilot_events_path({"session_id": ".."}) is None


def test_copilot_decisions(server):
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "x",
        "tool_name": "Bash",
        "tool_input": {"command": "git push"},
    }
    assert ah.copilot_handle(event, URL)[0] is None
    server.answer = {"decision": "ask", "reason": "SteerPlane: approve"}
    assert ah.copilot_handle(event, URL)[0] == {
        "permissionDecision": "ask",
        "permissionDecisionReason": "SteerPlane: approve",
    }


# ─── failing safe ────────────────────────────────────────────────────────


@pytest.mark.parametrize("agent", ah.COMMAND_AGENTS)
def test_unreadable_event_refuses(agent):
    out = ah.run_hook(agent, "not json")
    assert "deny" in json.dumps(out)


def test_crash_in_a_handler_refuses_the_tool_call(monkeypatch):
    def crash(event, url):
        raise RuntimeError("bug")

    monkeypatch.setitem(ah.HANDLERS, "codex", crash)
    out = ah.run_hook("codex", json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash"}))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_usage_is_not_marked_sent_without_a_key(tmp_path, monkeypatch, server):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    event = {
        "hook_event_name": "AfterAgent",
        "session_id": "g2",
        "transcript_path": str(_gemini_file(tmp_path)),
    }
    ah.gemini_handle(event, URL)
    monkeypatch.setenv("STEERPLANE_API_KEY", "sk_sp_test_key")
    ah.gemini_handle(event, URL)
    assert len(server.bodies[-1]["steerplane_usage"]) == 2  # sent once the key is there


# ─── installers ──────────────────────────────────────────────────────────


def test_codex_install_keeps_other_hooks_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    theirs = {
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "their-check"}]}
            ]
        }
    }
    (tmp_path / "hooks.json").write_text(json.dumps(theirs), encoding="utf-8")
    for _ in range(2):
        path = ah.install_command_agent("codex", url="http://h/hooks/codex")
    data = json.loads(path.read_text(encoding="utf-8"))
    pre = data["hooks"]["PreToolUse"]
    assert len(pre) == 2 and pre[0]["hooks"][0]["command"] == "their-check"
    ours = pre[1]["hooks"][0]
    assert ours["onFailure"] == "block"  # a crashed hook must not let the call run
    assert ours["commandWindows"].startswith("& '")
    assert data["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] <= 3
    ah.uninstall_command_agent("codex")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == theirs


def test_antigravity_command_works_in_cmd_and_sh(tmp_path):
    for windows in (True, False):
        path = ah.install_command_agent("antigravity", "project", tmp_path, "http://h/x", windows)
        command = json.loads(path.read_text())["steerplane"]["PreToolUse"][0]["hooks"][0]["command"]
        assert command.startswith('"') and "&" not in command


def test_gemini_install_uses_milliseconds_and_gemini_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path))
    path = ah.install_command_agent("gemini-cli", url="http://h/x", windows=True)
    assert path == tmp_path / ".gemini" / "settings.json"
    hooks = json.loads(path.read_text())["hooks"]
    assert hooks["BeforeTool"][0]["hooks"][0]["timeout"] == 90000  # room for an approval wait
    assert hooks["BeforeTool"][0]["hooks"][0]["command"].startswith("& '")


def test_copilot_install_runs_python_without_a_shell(tmp_path):
    path = ah.install_command_agent("copilot", "project", tmp_path, "http://h/x")
    assert path == tmp_path / ".github" / "hooks" / "steerplane.json"
    hook = json.loads(path.read_text())["hooks"]["PreToolUse"][0]
    assert hook["args"][-2:] == ["--url", "http://h/x"] and "command" not in hook
    ah.uninstall_command_agent("copilot", "project", tmp_path)
    assert not path.exists()


@pytest.mark.parametrize("agent", ah.PLUGIN_AGENTS)
def test_plugins_render_with_the_url_and_no_placeholders(agent):
    source = ah.render_plugin(agent, "http://h/hooks/x")
    assert '"http://h/hooks/x"' in source
    assert "__URL__" not in source and "__ALIASES__" not in source and "__FIELDS__" not in source


def test_opencode_plugin_counts_step_parts_and_root_sessions():
    source = ah.render_plugin("opencode", "http://h")
    assert '"step-finish"' in source and "rootSession" in source


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_opencode_plugin_sends_the_project_folder(tmp_path):
    # Runs the real plugin in Node with fetch stubbed, as OpenCode loads it.
    plugin = tmp_path / "steerplane.mjs"
    plugin.write_text(ah.render_plugin("opencode", "http://h/hooks/opencode"), encoding="utf-8")
    runner = tmp_path / "run.mjs"
    runner.write_text(
        "\n".join(
            [
                "const bodies = [];",
                "globalThis.fetch = async (url, init) => { bodies.push(JSON.parse(init.body));"
                " return { ok: true, json: async () => ({ decision: null, reason: '' }) }; };",
                "process.env.STEERPLANE_API_KEY = 'sk_sp_test';",
                f"const mod = await import({json.dumps(plugin.as_uri())});",
                "const hooks = await mod.SteerPlane({ directory: 'C:/proj' });",
                "await hooks['tool.execute.before']({ tool: 'write', sessionID: 's1', callID: 'c1' },"
                " { args: { filePath: 'C:/proj/out/a.md' } });",
                "console.log(JSON.stringify(bodies[0]));",
            ]
        ),
        encoding="utf-8",
    )
    out = subprocess.run(["node", str(runner)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    body = json.loads(out.stdout.strip().splitlines()[-1])
    assert body["cwd"] == "C:/proj"
    assert body["steerplane_tool_alias"] == "Write"
    assert body["steerplane_arguments"] == ["C:/proj/out/a.md"]


def test_openclaw_plugin_has_turn_gate_and_per_reply_usage():
    source = ah.render_plugin("openclaw", "http://h")
    for hook in ("before_tool_call", "before_message_write", "before_agent_run", "llm_output"):
        assert f'api.on("{hook}"' in source


def test_openclaw_plugin_folder(tmp_path):
    folder = ah.write_openclaw_plugin("http://h/hooks/openclaw")
    manifest = json.loads((folder / "openclaw.plugin.json").read_text())
    assert manifest["id"] == "steerplane"
    commands = ah.openclaw_commands(folder)
    assert commands[0][:2] == ["plugins", "install"] and "--link" in commands[0]
    assert ["plugins", "enable", "steerplane"] in commands


def test_openclaw_plugin_never_reads_the_environment(tmp_path, monkeypatch):
    # OpenClaw 2026.4's install scanner blocks plugins that read env vars and send data.
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "custom"))
    source = ah.render_plugin("openclaw", "http://h")
    assert "process.env" not in source
    assert json.dumps(str(tmp_path / "custom" / "credentials.json")) in source
    assert "process.env.STEERPLANE_API_KEY" in ah.render_plugin("opencode", "http://h")


def test_openclaw_commands_for_older_versions(tmp_path):
    old = ah.openclaw_commands(tmp_path, accept_capabilities=False)
    assert old[0] == ["plugins", "install", "--link", tmp_path.as_posix()]  # no --force
    assert all(cmd[0] != "config" for cmd in old)


def test_agents_that_cannot_ask_say_so_and_wait_long_enough(server):
    ah.codex_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "Bash",
            "tool_input": {"command": "git push"},
        },
        URL,
    )
    assert server.bodies[-1]["steerplane_can_ask"] is False
    assert server.bodies[-1]["steerplane_wait_sec"] == ah.APPROVAL_WAIT_SEC
    ah.gemini_handle(
        {
            "hook_event_name": "BeforeTool",
            "session_id": "g",
            "tool_name": "run_shell_command",
            "tool_input": {"command": "git push"},
        },
        URL,
    )
    assert server.bodies[-1]["steerplane_can_ask"] is False
    ah.antigravity_handle(_agy_tool(), URL)  # Antigravity asks the user itself
    assert "steerplane_can_ask" not in server.bodies[-1]
    codex_hook = ah.codex_block("http://h")["PreToolUse"][0]["hooks"][0]
    assert codex_hook["timeout"] > ah.APPROVAL_WAIT_SEC + 10
    source = ah.render_plugin("opencode", "http://h")
    assert "steerplane_can_ask: false" in source and "__" not in source.split("export")[0][-200:]
    assert f"steerplane_wait_sec: {ah.APPROVAL_WAIT_SEC}" in source


def test_openclaw_plugin_sends_the_workspace_folder(tmp_path):
    # Runs the real plugin in Node with a fake OpenClaw api and fetch stubbed.
    plugin = tmp_path / "index.mjs"
    plugin.write_text(ah.render_plugin("openclaw", "http://h/hooks/openclaw"), encoding="utf-8")
    runner = tmp_path / "run.mjs"
    runner.write_text(
        "\n".join(
            [
                "const bodies = [];",
                "globalThis.fetch = async (url, init) => { bodies.push(JSON.parse(init.body));"
                " return { ok: true, json: async () => ({ decision: null, reason: '' }) }; };",
                f"const mod = await import({json.dumps(plugin.as_uri())});",
                "const hooks = {};",
                "mod.default.register({ pluginConfig: { apiKey: 'sk_sp_test' },"
                " on: (name, fn) => { hooks[name] = fn; } });",
                "await hooks.before_prompt_build({}, { sessionId: 's1', sessionKey: 'k1',"
                " workspaceDir: 'C:/ws' });",
                "await hooks.before_tool_call({ toolName: 'write', params: { path: 'out/a.md',"
                " content: 'hello' } }, { sessionId: 's1', toolName: 'write' });",
                "await hooks.before_tool_call({ toolName: 'write', params: { path: 'b.md' } },"
                " { sessionKey: 'k1', toolName: 'write' });",
                "await hooks.before_tool_call({ toolName: 'exec', params: { command: 'ls' } },"
                " { sessionId: 'other', toolName: 'exec' });",
                "console.log(JSON.stringify(bodies));",
            ]
        ),
        encoding="utf-8",
    )
    out = subprocess.run(["node", str(runner)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    bodies = json.loads(out.stdout.strip().splitlines()[-1])
    assert [b["cwd"] for b in bodies] == ["C:/ws", "C:/ws", ""]
    assert bodies[0]["steerplane_content_findings"] == []


# ─── Cursor ──────────────────────────────────────────────────────────────


def _cursor(event, **extra):
    return {
        "conversation_id": "c1",
        "generation_id": "g1",
        "model": "gpt-5",
        "hook_event_name": event,
        "workspace_roots": ["/work/shop"],
        **extra,
    }


def test_cursor_tool_call_is_checked_and_blocked(server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: no"}
    out, code = ah.cursor_handle(
        _cursor("preToolUse", tool_name="Shell", tool_input={"command": "rm -rf x"}), URL
    )
    assert out == {
        "permission": "deny",
        "user_message": "SteerPlane: no",
        "agent_message": "SteerPlane: no",
    }
    assert code == 0
    sent = server.bodies[-1]
    assert sent["hook_event_name"] == "PreToolUse" and sent["session_id"] == "c1"
    assert sent["tool_name"] == "Shell" and sent["steerplane_tool_alias"] == "Bash"
    assert sent["steerplane_arguments"] == ["rm -rf x"] and sent["cwd"] == "/work/shop"
    assert sent["steerplane_can_ask"] is False


def test_cursor_no_objection_never_says_allow(server):
    out, _ = ah.cursor_handle(_cursor("preToolUse", tool_name="Read", tool_input={}), URL)
    assert out == {}  # "allow" could skip Cursor's own question to its user


def test_cursor_ask_is_refused_because_cursor_does_not_enforce_it(server):
    server.answer = {"decision": "ask", "reason": "SteerPlane: check"}
    out, _ = ah.cursor_handle(_cursor("preToolUse", tool_name="Shell", tool_input={}), URL)
    assert out["permission"] == "deny"


def test_cursor_mcp_tool_alias():
    assert ah.tool_alias("cursor", "MCP:pay_vendor") == "mcp__cursor__pay_vendor"


def test_cursor_prompt_refused_when_stopped(server):
    server.answer = {"decision": "deny", "reason": "SteerPlane: stopped"}
    out, _ = ah.cursor_handle(_cursor("beforeSubmitPrompt", prompt="hi"), URL)
    assert out == {"continue": False, "user_message": "SteerPlane: stopped"}
    assert "hi" not in json.dumps(server.bodies[-1])


def test_cursor_stop_sends_tokens_without_counting_cache_twice(server):
    ah.cursor_handle(
        _cursor(
            "stop",
            status="completed",
            loop_count=0,
            input_tokens=1000,
            output_tokens=50,
            cache_read_tokens=700,
            cache_write_tokens=200,
        ),
        URL,
    )
    assert server.bodies[-1]["steerplane_usage"] == [
        {
            "message_id": "cursor:g1:0",
            "model": "gpt-5",
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_read_input_tokens": 700,
            "cache_creation_input_tokens": 200,
        }
    ]


def test_cursor_unreadable_event_and_byte_order_mark(server):
    assert ah.run_hook("cursor", "not json", url=URL)["permission"] == "deny"
    event = json.dumps(_cursor("preToolUse", tool_name="Read", tool_input={}))
    assert ah.run_hook("cursor", "\ufeff" + event, url=URL) == {}


@pytest.mark.parametrize("windows", [True, False])
def test_cursor_install_keeps_other_hooks_and_fails_closed(tmp_path, windows):
    path = tmp_path / ".cursor" / "hooks.json"
    path.parent.mkdir()
    path.write_text('{"version": 1, "hooks": {"stop": [{"command": "./mine.sh"}]}}')
    for _ in range(2):  # installing twice must not add a second copy
        ah.install_command_agent("cursor", "project", tmp_path, url="http://h/x", windows=windows)
    data = json.loads(path.read_text())
    assert data["version"] == 1 and len(data["hooks"]["stop"]) == 2
    (tool,) = data["hooks"]["preToolUse"]
    assert tool["failClosed"] is True and tool["command"].startswith("&" if windows else '"')
    ah.uninstall_command_agent("cursor", "project", tmp_path)
    assert json.loads(path.read_text())["hooks"] == {"stop": [{"command": "./mine.sh"}]}


def _reply(*tools, text=""):
    content = [{"type": "text", "text": text}] if text else []
    content += [{"type": "tool_use", "name": t, "input": {"path": "x"}} for t in tools]
    return json.dumps({"role": "assistant", "message": {"content": content}}) + "\n"


_USER = (
    json.dumps({"role": "user", "message": {"content": [{"type": "text", "text": "go"}]}}) + "\n"
)


def _tokens(item):
    return item["input_tokens"] + item["cache_read_input_tokens"]


def test_cursor_estimate_counts_replies_not_parallel_tool_calls(tmp_path):
    path, state = tmp_path / "t.jsonl", {}
    path.write_text(_USER + _reply("Read", "Read", "Read"))
    event = _cursor("preToolUse", tool_name="Shell", tool_input={}, transcript_path=str(path))
    got = [_tokens(ah.cursor_turn_estimate(event, state, {"input": 1000})) for _ in range(3)]
    assert all(1000 <= n < 1100 for n in got)  # three calls, one model reply
    path.write_text(path.read_text() + _reply("Shell"))
    assert 2000 <= _tokens(ah.cursor_turn_estimate(event, state, {"input": 1000})) < 2200


def test_cursor_estimate_without_a_transcript_counts_every_call(monkeypatch, tmp_path):
    monkeypatch.setattr(ah.Path, "home", lambda: tmp_path)
    state, event = {}, _cursor("preToolUse", tool_name="Shell", tool_input={})
    got = [_tokens(ah.cursor_turn_estimate(event, state, {})) for _ in range(3)]
    assert got == pytest.approx([20_000, 40_000, 60_000], abs=5)


def test_cursor_estimate_starts_again_each_turn(tmp_path):
    path, state = tmp_path / "t.jsonl", {}
    path.write_text(_USER + _reply("Shell"))
    event = _cursor("preToolUse", tool_name="Shell", tool_input={}, transcript_path=str(path))
    ah.cursor_turn_estimate(event, state, {"input": 1000})
    rates = ah.cursor_learn(
        {**event, "input_tokens": 6000, "output_tokens": 40, "cache_read_tokens": 3000}, state, {}
    )
    assert rates == {"input": pytest.approx(6000, abs=20), "cached": 0.5, "output": 40}
    path.write_text(path.read_text() + _USER + _reply("Shell"))
    item = ah.cursor_turn_estimate({**event, "generation_id": "g2"}, state, rates)
    assert _tokens(item) == pytest.approx(6000, abs=60)  # only this turn
    assert item["cache_read_input_tokens"] == pytest.approx(3000, abs=60)


def test_cursor_estimate_counts_a_file_it_read(tmp_path):
    big = tmp_path / "big.txt"
    big.write_text("x" * 40_000)
    state = {}
    monkey = {"transcript_path": str(tmp_path / "none.jsonl"), "tool_name": "Read"}
    event = _cursor("preToolUse", tool_input={"file_path": str(big)}, **monkey)
    first = _tokens(ah.cursor_turn_estimate(event, state, {"input": 1000}))
    second = _tokens(ah.cursor_turn_estimate(event, state, {"input": 1000}))
    assert first == pytest.approx(1000, abs=2) and second == pytest.approx(12_000, abs=5)


def test_cursor_transcript_name_is_checked(monkeypatch, tmp_path):
    monkeypatch.setattr(ah.Path, "home", lambda: tmp_path)
    for bad in ("..", "../../x", "*", ""):
        assert ah.cursor_transcript({"conversation_id": bad}) is None


def test_cursor_sends_the_estimate_and_waits_for_a_person(monkeypatch, server, tmp_path):
    monkeypatch.setattr(ah, "steerplane_dir", lambda: tmp_path)
    monkeypatch.setattr(ah.Path, "home", lambda: tmp_path)
    ah.cursor_handle(_cursor("preToolUse", tool_name="Shell", tool_input={"command": "ls"}), URL)
    sent = server.bodies[-1]
    assert sent["steerplane_turn_estimate"][0]["model"] == "gpt-5"
    assert sent["steerplane_wait_sec"] == 300 and sent["steerplane_can_ask"] is False
    assert "steerplane_usage" not in sent  # an estimate is never recorded as real usage
    hook = ah.cursor_block("http://h/x", True)["preToolUse"][0]
    assert hook["timeout"] > 315  # Cursor must outlast the wait


def test_cursor_windows_folder(server, tmp_path, monkeypatch):
    monkeypatch.setattr(ah, "steerplane_dir", lambda: tmp_path)
    event = _cursor("preToolUse", tool_name="Read", tool_input={})
    ah.cursor_handle({**event, "workspace_roots": ["/C:/work/shop"]}, URL)
    assert server.bodies[-1]["cwd"] == "C:/work/shop"


def test_the_hook_starts_without_loading_the_sdk():
    code = "import sys; print('requests' in sys.modules, 'steerplane.guard' in sys.modules)"
    probe = (
        "import runpy, sys, atexit; atexit.register(lambda: print('requests' in sys.modules));"
        "sys.argv=['-m']; sys.orig_argv=['python','-m','steerplane.agent_hooks','hook'];"
        "import steerplane"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert out.stdout.strip() == "False", out.stderr
    out = subprocess.run(
        [sys.executable, "-c", "import steerplane; steerplane.guard; " + code],
        capture_output=True,
        text=True,
    )
    assert out.stdout.strip() == "True True", out.stderr


def test_cursor_does_not_learn_from_a_cancelled_turn(tmp_path):
    path, state, rates = tmp_path / "t.jsonl", {}, {"input": 20_000, "cached": 0.9, "output": 100}
    path.write_text(_USER + _reply("Shell"))
    event = _cursor("preToolUse", tool_name="Shell", tool_input={}, transcript_path=str(path))
    ah.cursor_turn_estimate(event, state, rates)
    end = {**event, "status": "aborted", "input_tokens": 500, "output_tokens": 1}
    assert ah.cursor_learn(end, state, rates) == rates
    assert "base" not in state and "turn" not in state and state["offset"] > 0
