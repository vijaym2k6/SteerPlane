"""steerplane claude-code: transcript usage, the hook command and the installer."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from steerplane import claude_code as cc

KEY = "sk_sp_test_key"


def _assistant(msg_id, model="claude-sonnet-5-5", block="text", **usage):
    base = {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 1000,
        "cache_creation_input_tokens": 200,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 200},
        "server_tool_use": {"web_search_requests": 0},
        "speed": "standard",
    }
    base.update(usage)
    return json.dumps(
        {
            "type": "assistant",
            "sessionId": "s1",
            "message": {
                "id": msg_id,
                "model": model,
                "content": [{"type": block, "text": "secret reply text"}],
                "usage": base,
            },
        }
    )


def _write(path, *lines, newline=True):
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + ("\n" if newline else ""))


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "sp"))
    monkeypatch.setenv("STEERPLANE_API_KEY", KEY)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("STEERPLANE_HOOK_URL", raising=False)
    monkeypatch.delenv("STEERPLANE_API_URL", raising=False)
    return tmp_path


class _Calls(list):
    answer: dict


@pytest.fixture()
def sent(monkeypatch):
    calls = _Calls()
    answer = {}

    def fake_post(body, key, url=None):
        calls.append((body, key))
        return dict(answer)

    monkeypatch.setattr(cc, "post_event", fake_post)
    calls.answer = answer
    return calls


def _event(name, transcript, session="s1", **extra):
    return json.dumps(
        {
            "session_id": session,
            "hook_event_name": name,
            "transcript_path": str(transcript),
            "cwd": "/p",
            **extra,
        }
    )


def test_usage_line_reads_counts_and_never_text():
    item = cc.usage_from_line(_assistant("msg_1"))
    assert item["message_id"] == "msg_1" and item["model"] == "claude-sonnet-5-5"
    assert item["cache_read_input_tokens"] == 1000
    assert item["cache_creation_1h_tokens"] == 200
    assert "secret" not in json.dumps(item)
    assert cc.usage_from_line(json.dumps({"type": "user", "message": {}})) is None
    assert cc.usage_from_line("not json") is None
    synthetic = json.loads(_assistant("m"))
    synthetic["message"]["model"] = "<synthetic>"
    assert cc.usage_from_line(json.dumps(synthetic)) is None


def test_repeated_message_lines_are_sent_once_and_partial_lines_wait(tmp_path):
    t = tmp_path / "t.jsonl"
    _write(t, _assistant("m1"), _assistant("m1", block="tool_use"), _assistant("m2"))
    _write(t, _assistant("m3"), newline=False)  # still being written
    items, offset = cc.read_new_usage(t, 0)
    assert [i["message_id"] for i in items] == ["m1", "m2"]
    _write(t, "")  # the line is finished
    items, offset2 = cc.read_new_usage(t, offset)
    assert [i["message_id"] for i in items] == ["m3"] and offset2 > offset
    assert cc.read_new_usage(t, offset2) == ([], offset2)


def test_hook_sends_only_new_usage_each_event(home, sent):
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))
    assert cc.run_hook(_event("PostToolUse", t)) == {}
    _write(t, _assistant("m2"))
    cc.run_hook(_event("Stop", t))
    first, second = sent
    assert [u["message_id"] for u in first[0]["steerplane_usage"]] == ["m1"]
    assert [u["message_id"] for u in second[0]["steerplane_usage"]] == ["m2"]
    assert first[1] == KEY and second[0]["hook_event_name"] == "Stop"
    assert "transcript_path" not in first[0]  # local paths stay local


def test_usage_is_kept_when_the_server_is_down(home, sent, monkeypatch):
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))

    def down(body, key, url=None):
        raise OSError("connection refused")

    monkeypatch.setattr(cc, "post_event", down)
    assert cc.run_hook(_event("PostToolUse", t)) == {}  # fails open by default
    blocked = cc.run_hook(_event("UserPromptSubmit", t), fail_closed=True)
    assert blocked["decision"] == "block"
    monkeypatch.undo()
    monkeypatch.setenv("STEERPLANE_HOME", str(home / "sp"))
    monkeypatch.setenv("STEERPLANE_API_KEY", KEY)
    calls = []
    monkeypatch.setattr(cc, "post_event", lambda body, key, url=None: calls.append(body) or {})
    cc.run_hook(_event("Stop", t))
    assert [u["message_id"] for u in calls[0]["steerplane_usage"]] == ["m1"]


def test_an_old_chat_is_charged_from_the_first_prompt_steerplane_sees(home, sent):
    t = home / "old.jsonl"
    _write(t, _assistant("m1"), _assistant("m2"))
    cc.run_hook(_event("UserPromptSubmit", t))
    assert "steerplane_usage" not in sent[-1][0]
    _write(t, _assistant("m3"))
    cc.run_hook(_event("Stop", t))
    assert [u["message_id"] for u in sent[-1][0]["steerplane_usage"]] == ["m3"]


def test_a_new_chat_is_charged_in_full_even_if_the_server_was_down_at_first(
    home, sent, monkeypatch
):
    t = home / "new.jsonl"

    def down(body, key, url=None):
        raise OSError("connection refused")

    working = cc.post_event
    monkeypatch.setattr(cc, "post_event", down)
    cc.run_hook(_event("UserPromptSubmit", t))
    _write(t, _assistant("m1"))
    cc.run_hook(_event("Stop", t))
    monkeypatch.setattr(cc, "post_event", working)
    cc.run_hook(_event("UserPromptSubmit", t))
    assert [u["message_id"] for u in sent[-1][0]["steerplane_usage"]] == ["m1"]


def test_server_block_on_a_prompt_is_passed_to_claude_code(home, sent):
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))
    sent.answer.update({"decision": "block", "reason": "SteerPlane: Token limit reached"})
    out = cc.run_hook(_event("UserPromptSubmit", t, prompt="hi"))
    assert out == {"decision": "block", "reason": "SteerPlane: Token limit reached"}
    assert "prompt" not in sent[0][0]  # the prompt text is never sent
    # Other events never block, whatever the server says.
    assert cc.run_hook(_event("Stop", t)) == {}


def test_missing_key_blocks_prompts_only(home, sent, monkeypatch):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    t = home / "t.jsonl"
    assert cc.run_hook(_event("UserPromptSubmit", t))["decision"] == "block"
    assert cc.run_hook(_event("Stop", t)) == {}
    assert sent == []


def test_gateway_users_are_not_counted_twice(home, sent, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://cloud-api.steerplane.com")
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))
    cc.run_hook(_event("Stop", t))
    assert "steerplane_usage" not in sent[0][0]


def test_subagent_transcripts_are_read_too(home, sent):
    t, sub = home / "t.jsonl", home / "agent-1.jsonl"
    _write(t, _assistant("m1"))
    _write(sub, _assistant("s1", model="claude-haiku-5-5"))
    cc.run_hook(_event("SubagentStop", t, agent_transcript_path=str(sub), agent_id="a1"))
    ids = sorted(u["message_id"] for u in sent[0][0]["steerplane_usage"])
    assert ids == ["m1", "s1"] and sent[0][0]["agent_id"] == "a1"


def test_session_end_keeps_the_read_position_for_a_resume(home, sent):
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))
    cc.run_hook(_event("Stop", t))
    assert cc._state_path("s1").exists()
    cc.run_hook(_event("SessionEnd", t, reason="exit"))
    assert cc._state_path("s1").exists()
    cc.run_hook(_event("UserPromptSubmit", t))  # resumed: nothing old is sent again
    assert "steerplane_usage" not in sent[-1][0]


def test_large_backlogs_are_sent_in_batches_with_the_event_last(home, sent):
    t = home / "t.jsonl"
    _write(t, *[_assistant(f"m{i}") for i in range(1200)])
    cc.run_hook(_event("SessionEnd", t))
    assert [len(b["steerplane_usage"]) for b, _ in sent] == [500, 500, 200]
    assert [b["hook_event_name"] for b, _ in sent] == ["PostToolUse", "PostToolUse", "SessionEnd"]


def test_post_event_sends_the_key_as_a_bearer_header(home):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"decision": "block", "reason": "x"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/hooks/claude-code"
    answer = cc.post_event({"hook_event_name": "Stop"}, KEY, url)
    thread.join(5)
    server.server_close()
    assert seen["auth"] == f"Bearer {KEY}" and seen["body"]["hook_event_name"] == "Stop"
    assert answer["decision"] == "block"


def test_install_merges_and_keeps_other_hooks(tmp_path):
    settings = tmp_path / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    mine = {"type": "command", "command": "echo mine"}
    settings.write_text(
        json.dumps(
            {
                "model": "sonnet",
                "hooks": {
                    "Stop": [{"hooks": [mine]}],
                    "PreToolUse": [{"matcher": "*", "hooks": []}],
                },
            }
        )
    )
    path = cc.install("local", tmp_path)
    data = json.loads(path.read_text())
    assert data["model"] == "sonnet"
    assert (tmp_path / ".claude" / "settings.local.json.bak").exists()
    assert mine in data["hooks"]["Stop"][0]["hooks"]
    pre = [h for e in data["hooks"]["PreToolUse"] for h in e["hooks"]]
    assert pre[0]["type"] == "http" and pre[0]["onFailure"] == "block"
    assert "$STEERPLANE_API_KEY" in pre[0]["headers"]["Authorization"]
    assert "check-script" in pre[1]["command"] and pre[1]["onFailure"] == "block"
    for event in cc.COMMAND_EVENTS:
        assert any(cc._is_ours(h) for e in data["hooks"][event] for h in e["hooks"])
    # Installing twice doesn't add a second copy; uninstall leaves the user's hook.
    data2 = json.loads(cc.install("local", tmp_path).read_text())
    assert data2["hooks"] == data["hooks"]
    cc.uninstall("local", tmp_path)
    left = json.loads(settings.read_text())
    assert left["hooks"] == {
        "Stop": [{"hooks": [mine]}],
        "PreToolUse": [{"matcher": "*", "hooks": []}],
    }
    assert "KEY" not in settings.read_text().replace("STEERPLANE_API_KEY", "")


def test_install_refuses_a_broken_settings_file(tmp_path):
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text("{ not json")
    with pytest.raises(ValueError):
        cc.install("project", tmp_path)
    assert settings.read_text() == "{ not json"


def test_hook_url_settings(monkeypatch):
    monkeypatch.delenv("STEERPLANE_HOOK_URL", raising=False)
    monkeypatch.delenv("STEERPLANE_API_URL", raising=False)
    assert cc.hook_url() == cc.DEFAULT_HOOK_URL
    monkeypatch.setenv("STEERPLANE_API_URL", "http://localhost:8000/")
    assert cc.hook_url() == "http://localhost:8000/hooks/claude-code"
    monkeypatch.setenv("STEERPLANE_HOOK_URL", "https://example.test/h")
    assert cc.hook_url() == "https://example.test/h"


def test_install_pins_the_server_in_both_hooks(tmp_path, monkeypatch):
    monkeypatch.delenv("STEERPLANE_HOOK_URL", raising=False)
    monkeypatch.setenv("STEERPLANE_API_URL", "http://localhost:8000")
    data = json.loads(cc.install("local", tmp_path).read_text())
    pre = data["hooks"]["PreToolUse"][0]["hooks"][0]
    stop = data["hooks"]["Stop"][0]["hooks"][0]
    assert pre["url"] == "http://localhost:8000/hooks/claude-code"
    assert stop["command"].endswith("--url http://localhost:8000/hooks/claude-code")


def test_install_pins_this_python_except_in_a_shared_project_file(tmp_path):
    import sys
    from pathlib import Path

    local = json.loads(cc.install("local", tmp_path).read_text())
    command = local["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert command.startswith(f'"{Path(sys.executable).as_posix()}" ')
    assert "steerplane.claude_code hook --url " in command
    shared = json.loads(cc.install("project", tmp_path).read_text())
    assert shared["hooks"]["Stop"][0]["hooks"][0]["command"].startswith(
        "steerplane claude-code hook"
    )


def test_save_key_writes_env_locally_but_never_into_the_shared_file(tmp_path):
    path = cc.install("local", tmp_path, key=KEY)
    data = json.loads(path.read_text())
    assert data["env"] == {"STEERPLANE_API_KEY": KEY}
    with pytest.raises(ValueError):
        cc.install("project", tmp_path, key=KEY)
    assert not (tmp_path / ".claude" / "settings.json").exists()
    with pytest.raises(ValueError):
        cc.install("local", tmp_path, key="sk-ant-not-ours")
    cc.uninstall("local", tmp_path)
    left = json.loads(path.read_text())
    assert "env" not in left and "hooks" not in left


def test_save_key_keeps_other_env_values(tmp_path):
    settings = tmp_path / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"env": {"FOO": "1"}}))
    cc.install("local", tmp_path, key=KEY)
    assert json.loads(settings.read_text())["env"] == {"FOO": "1", "STEERPLANE_API_KEY": KEY}
    cc.uninstall("local", tmp_path)
    assert json.loads(settings.read_text())["env"] == {"FOO": "1"}


def test_the_module_entry_point_never_exits_with_a_blocking_code(home, monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("not json at all"))
    assert cc.main(["hook"]) == 0
    monkeypatch.setattr(cc, "run_hook", lambda *a, **k: 1 / 0)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"hook_event_name": "Stop"}'))
    assert cc.main(["hook", "--url", "http://x"]) == 0
    assert "SteerPlane hook error" in capsys.readouterr().err


def test_hook_posts_to_the_pinned_url(home, monkeypatch):
    t = home / "t.jsonl"
    _write(t, _assistant("m1"))
    urls = []
    monkeypatch.setattr(cc, "post_event", lambda body, key, url=None: urls.append(url) or {})
    cc.run_hook(_event("Stop", t), url="http://self.host/hooks/claude-code")
    assert urls == ["http://self.host/hooks/claude-code"]


@pytest.mark.parametrize(
    "url",
    ["http://localhost:8000/hooks/claude-code", "https://guard.acme.com/hooks/claude-code", None],
)
def test_hooks_for_any_server_are_replaced_and_removed(tmp_path, url):
    """Before 1.6.3 a server without our name in its address got a second hook on
    every install, and uninstall left it there, blocking every tool call."""
    path = tmp_path / ".claude" / "settings.local.json"
    path.parent.mkdir()
    own = {
        "hooks": {"PreToolUse": [{"hooks": [{"type": "http", "url": "https://x.example/hook"}]}]}
    }
    path.write_text(json.dumps(own), encoding="utf-8-sig")
    cc.install("local", tmp_path, url)
    first = path.read_text()
    cc.install("local", tmp_path, url)
    assert path.read_text() == first
    cc.install("local", tmp_path, "https://another.example/hooks/claude-code")
    assert path.read_text().count('"http"') == 2  # theirs and one of ours
    cc.uninstall("local", tmp_path)
    assert json.loads(path.read_text()) == own
