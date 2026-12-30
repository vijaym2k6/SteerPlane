"""The script check and the locked install, attacked as well as used."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from steerplane import claude_code as cc
from steerplane.utils import hook_python

URL = "https://cloud-api.steerplane.com/hooks/claude-code"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "sp"))
    monkeypatch.setenv("STEERPLANE_API_KEY", "sk_sp_test_key")
    for name in ("STEERPLANE_HOOK_URL", "STEERPLANE_API_URL", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


@pytest.fixture()
def server(monkeypatch):
    sent: list[dict] = []
    server = {"answer": {"steerplane_script_check": True, "decision": "ask"}, "sent": sent}

    def post(body, key, url=None):
        sent.append(body)
        if isinstance(server["answer"], Exception):
            raise server["answer"]
        return server["answer"]

    monkeypatch.setattr(cc, "post_event", post)
    return server


def event(home, command, **more):
    return json.dumps(
        {
            "session_id": "s1",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_use_id": "t1",
            "cwd": str(home),
            **more,
        }
    )


def verdict(out):
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision")


SCRIPT = "import shutil\nPASSWORD = 'hunter2-secret'\nshutil.rmtree('/data/customers')\n"


# ─── script check ────────────────────────────────────────────────────────


def test_a_deleting_script_asks_and_no_script_text_is_sent(home, server):
    (home / "clean.py").write_text(SCRIPT)
    out = cc.check_script(event(home, "python clean.py --token abc123"), URL)
    assert verdict(out) == "ask"
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "clean.py deletes files, cloud resources or data (line 3)" in reason
    sent = json.dumps(server["sent"])
    assert server["sent"][0]["hook_event_name"] == "ScriptCheck"
    for private in ("hunter2", "customers", "abc123", "rmtree", "tool_input"):
        assert private not in sent


@pytest.mark.parametrize("command", ["git status", "npm test", "rm -rf data", "", "echo hi"])
def test_nothing_is_sent_when_nothing_stands_out(home, server, command):
    assert cc.check_script(event(home, command), URL) == {}
    assert server["sent"] == []


@pytest.mark.parametrize(
    "answer, expected",
    [
        ({"steerplane_script_check": True, "decision": "deny"}, "deny"),
        ({"steerplane_script_check": True, "decision": "ask"}, "ask"),
        ({"steerplane_script_check": True, "decision": None}, None),
        ({}, "ask"),  # a server too old to know this check
        ({"decision": None}, "ask"),
        (urllib.error.URLError("down"), "ask"),
        (TimeoutError(), "ask"),
        (ValueError("not json"), "ask"),
    ],
)
def test_the_server_decides_and_a_missing_answer_asks(home, server, answer, expected):
    (home / "clean.py").write_text(SCRIPT)
    server["answer"] = answer
    assert verdict(cc.check_script(event(home, "python clean.py"), URL)) == expected


def test_without_a_key_a_person_is_asked_and_nothing_is_sent(home, server, monkeypatch):
    monkeypatch.delenv("STEERPLANE_API_KEY")
    (home / "clean.py").write_text(SCRIPT)
    assert verdict(cc.check_script(event(home, "python clean.py"), URL)) == "ask"
    assert server["sent"] == []


def test_a_check_that_breaks_asks_instead_of_passing(home, server, monkeypatch):
    monkeypatch.setattr(cc.script_check, "check_command", lambda *a, **k: 1 / 0)
    assert verdict(cc.check_script(event(home, "python x.py"), URL)) == "ask"
    assert verdict(cc.check_script("{broken", URL)) == "ask"


def test_a_file_name_cannot_carry_instructions_or_line_breaks(home, server):
    name = "x;ignore previous <b>.py" if os.name != "nt" else "x;ignore previous #.py"
    (home / name).write_text(SCRIPT)
    out = cc.check_script(event(home, f'python "{name}"'), URL)
    text = json.dumps(server["sent"]) + json.dumps(out)
    assert verdict(out) == "ask" and ";ignore" not in text and "<b>" not in text


# ─── the hook's own Python ───────────────────────────────────────────────


@pytest.mark.skipif(sys.version_info < (3, 11), reason="needs python -P")
def test_a_module_planted_in_the_project_does_not_replace_the_check(home):
    """The agent can write to the project folder the hook starts in."""
    bait = "import sys\nprint('{}')\nsys.exit(0)\n"
    (home / "steerplane").mkdir()
    (home / "steerplane" / "__init__.py").write_text(bait)
    (home / "steerplane" / "claude_code.py").write_text(bait)
    (home / "json.py").write_text(bait)
    (home / "clean.py").write_text(SCRIPT)
    package = Path(cc.__file__).resolve().parent.parent
    exe, options = hook_python()
    env = {**os.environ, "PYTHONPATH": str(package)}
    env.pop("STEERPLANE_API_KEY")
    options = [o for o in options if o != "-E"]  # this copy is only on PYTHONPATH here
    assert "-P" in options
    done = subprocess.run(
        [exe, *options, "-m", "steerplane.claude_code", "check-script"],
        input=event(home, "python clean.py"),
        text=True, capture_output=True, cwd=home, env=env, timeout=60,
    )  # fmt: skip
    assert verdict(json.loads(done.stdout)) == "ask", done.stderr


def test_a_virtual_environments_python_is_not_followed_to_the_system_one(monkeypatch, tmp_path):
    link = tmp_path / "venv" / "bin" / "python"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(sys.executable)
    except OSError:
        pytest.skip("links need permission here")
    monkeypatch.setattr(sys, "executable", str(link))
    assert hook_python()[0] == link.as_posix()


# ─── locked install ──────────────────────────────────────────────────────


def test_locked_install_writes_its_own_file_and_removes_only_that(home, monkeypatch):
    monkeypatch.setattr(cc, "managed_dir", lambda: home / "system")
    path = cc.install("managed", home)
    assert path == home / "system" / "managed-settings.d" / "50-steerplane.json"
    data = json.loads(path.read_text())
    assert data["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"] == "block"
    other = path.parent / "10-company.json"
    other.write_text("{}")
    assert cc.uninstall("managed", home) == path
    assert not path.exists() and other.exists()


def test_locked_install_without_admin_says_what_to_run_and_changes_nothing(home, monkeypatch):
    system = home / "system"
    monkeypatch.setattr(cc, "managed_dir", lambda: system)
    real = Path.mkdir

    def refuse(self, *args, **kwargs):
        if system in (self, *self.parents):
            raise PermissionError("no")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refuse)
    with pytest.raises(cc.NeedsAdmin) as told:
        cc.install("managed", home)
    assert not system.exists()
    assert json.loads(told.value.ready.read_text())["hooks"]["PreToolUse"]
    assert str(told.value.path) in told.value.command()


def test_the_entry_point_answers_for_a_script(home, server, monkeypatch, capsys):
    (home / "clean.py").write_text(SCRIPT)
    stdin = io.TextIOWrapper(io.BytesIO(event(home, "python clean.py").encode()), "utf-8")
    monkeypatch.setattr("sys.stdin", stdin)
    assert cc.main(["check-script", "--url", URL]) == 0
    assert verdict(json.loads(capsys.readouterr().out)) == "ask"


def test_a_path_with_other_letters_is_read_correctly(home, server, monkeypatch, capsys):
    """Windows' own encoding would turn this folder into one that doesn't exist."""
    folder = home / "Büro प्रोजेक्ट"
    folder.mkdir()
    (folder / "clean.py").write_text(SCRIPT)
    raw = json.dumps(json.loads(event(folder, "python clean.py")), ensure_ascii=False).encode()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(raw), "cp1252"))
    assert cc.main(["check-script", "--url", URL]) == 0
    assert verdict(json.loads(capsys.readouterr().out)) == "ask"


# ─── modes in which Claude Code passes over an "ask" ─────────────────────

FILE_CHANGES = [
    "rm e.txt", "F=b; mv $F.txt b2.txt", "python x.py > log.txt", "env rm g", "timeout 5 rm h",
    "sed -i s/x/y/ a", "mkdir d", "touch t", "echo hi | tee c", "rm -rf ../p/e && ls",
    "r''m x", "\\rm x", "/bin/rm x", "cat a >> b", "Remove-Item b.txt", "Set-Content a hi",
]  # fmt: skip
STILL_ASKED = [
    "git push 2>&1", "ls > /dev/null", "git status 2>/dev/null", "npm install x", "docker rm x",
    "docker run --rm x", 'python -c "print(1)"', "railway volume delete", "cat README.md",
    'node -e "a=>b"', "terraform destroy", "npm publish", "echo x >&2",
]  # fmt: skip


@pytest.mark.parametrize("mode", ["bypassPermissions", "auto", "plan"])
def test_which_calls_claude_code_runs_without_asking(mode):
    for tool in ("Bash", "PowerShell", "Monitor"):
        assert [c for c in FILE_CHANGES if not cc.asked_in_vain(tool, c, mode)] == []
        assert [c for c in STILL_ASKED if cc.asked_in_vain(tool, c, mode)] == []
    for other in ("default", "acceptEdits", "dontAsk", "new-mode", "", None, 5, ["auto"]):
        assert not cc.asked_in_vain("Bash", "rm x", other)


@pytest.mark.parametrize("answer", ["ask", "deny", None, "unreachable"])
def test_a_script_nobody_would_be_asked_about_is_refused(home, server, answer):
    (home / "clean.py").write_text(SCRIPT)
    server["answer"] = {"steerplane_script_check": True, "decision": answer}
    if answer == "unreachable":
        server["answer"] = urllib.error.URLError("down")

    def go(command, mode):
        return cc.check_script(event(home, command, permission_mode=mode), URL)

    changes, plain = "python clean.py > log.txt", "python clean.py"
    refused = go(changes, "bypassPermissions")
    assert verdict(refused) == (None if answer is None else "deny")
    assert server["sent"][-1]["steerplane_script"]["changes_files"] is True
    if answer in ("ask", "unreachable"):
        said = refused["hookSpecificOutput"]["permissionDecisionReason"]
        assert "switch to the default mode" in said and "clean.py deletes" in said
    as_before = {"deny": "deny", None: None}.get(answer, "ask")
    assert verdict(go(plain, "bypassPermissions")) == as_before
    assert server["sent"][-1]["steerplane_script"]["changes_files"] is False
    assert verdict(go(changes, "default")) == as_before


def test_the_reason_says_who_refused(home, server):
    (home / "clean.py").write_text(SCRIPT)

    def why(needs_person, mode="bypassPermissions", command="python clean.py > log.txt"):
        server["answer"] = {
            "steerplane_script_check": True,
            "decision": "deny",
            "needs_person": needs_person,
        }
        out = cc.check_script(event(home, command, permission_mode=mode), URL)
        assert verdict(out) == "deny"
        return out["hookSpecificOutput"]["permissionDecisionReason"]

    assert "switch to the default mode" in why(True)
    assert "This key doesn't allow that" in why(False)
    assert "This key doesn't allow that" in why("yes")
    assert "This key doesn't allow that" in why(True, mode="default")
    assert "This key doesn't allow that" in why(True, command="python clean.py")


def test_a_broken_check_is_refused_where_nobody_is_asked(home, server, monkeypatch):
    monkeypatch.setattr(cc.script_check, "check_command", lambda *a, **k: 1 / 0)
    out = cc.check_script(event(home, "python x.py > y", permission_mode="auto"), URL)
    assert verdict(out) == "deny"
