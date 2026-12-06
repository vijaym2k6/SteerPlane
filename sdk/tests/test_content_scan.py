"""The local secret and personal-data scan used by the coding-agent hooks."""

import json
import shutil
import subprocess

import pytest

from steerplane import agent_hooks as ah
from steerplane import content_scan as cs

# Fake values, built at run time so no secret-shaped literal sits in the repo.
AWS = "AKIA" + "QX7RT2PL5MZK4WNV"
GITHUB = "ghp" + "_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
OPENROUTER = "sk-or-v1-" + "0123456789abcdef" * 4
PEM = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIE...\n"
CARD = "4111 1111 1111 1111"
PAN = "ABCPE" + "1234F"
GENERIC = "api_key = " + '"' + "Zx9Qw2Lm7Pv4Tn8Rk3Hs6Jd1" + '"'


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("STEERPLANE_HOME", str(tmp_path / "sphome"))


CASES = [
    (AWS, "aws_access_key"),
    (GITHUB, "github_token"),
    (OPENROUTER, "openrouter_api_key"),
    (PEM, "private_key"),
    (CARD, "payment_card"),
    (PAN, "india_pan"),
    (GENERIC, "generic_secret"),
    ("contact me at someone@example.com", "email"),
    ("DROP TABLE users;", "destructive_sql"),
]


@pytest.mark.parametrize("text,rule", CASES)
def test_finds_each_kind(text, rule):
    assert rule in cs.scan_text(f"x = 1\n{text}\nprint(x)\n")


@pytest.mark.parametrize(
    "text",
    [
        "def add(a, b):\n    return a + b\n",
        "order id 1234567890123456",  # fails Luhn and brand checks
        "AKIA" + "1234",  # too short
        "api_key = os.environ['API_KEY']",
        "token: ${{ secrets.NPM_TOKEN }}",
    ],
)
def test_ordinary_code_is_clean(text):
    assert cs.scan_text(text) == []


def test_content_findings_walks_nested_input_and_returns_names_only():
    tool_input = {"file_path": "a.py", "edits": [{"new_string": f"KEY = '{AWS}'"}]}
    found = cs.content_findings(tool_input)
    assert found == ["aws_access_key"]
    assert AWS not in json.dumps(found)


def test_content_findings_reads_a_codex_patch_string():
    patch = f"*** Begin Patch\n*** Add File: cfg.py\n+KEY = '{AWS}'\n*** End Patch"
    assert cs.content_findings(patch) == ["aws_access_key"]
    assert cs.content_findings({"command": patch}) == ["aws_access_key"]


def test_every_command_agent_sends_findings_not_content(monkeypatch):
    sent = []

    def fake_ask(body, url, timeout=0):
        sent.append(body)
        return ah.Verdict(None, "", reached=True)

    monkeypatch.setattr(ah, "ask_server", fake_ask)
    content = f"KEY = '{AWS}'\n"
    ah.codex_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "apply_patch",
            "tool_input": {
                "command": f"*** Begin Patch\n*** Add File: a.py\n+{content}*** End Patch"
            },
        },
        "http://h",
    )
    ah.antigravity_handle(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "s",
            "cwd": "/p",
            "toolCall": {
                "name": "write_file",
                "args": {"TargetFile": "/p/a.py", "CodeContent": content},
            },
        },
        "http://h",
    )
    ah.gemini_handle(
        {
            "hook_event_name": "BeforeTool",
            "session_id": "s",
            "tool_name": "write_file",
            "tool_input": {"file_path": "a.py", "content": content},
        },
        "http://h",
    )
    ah.copilot_handle(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "tool_name": "Write",
            "tool_input": {"file_path": "a.py", "content": content},
        },
        "http://h",
    )
    tool_bodies = [b for b in sent if b.get("hook_event_name") == "PreToolUse"]
    assert len(tool_bodies) == 4
    for body in tool_bodies:
        assert body["steerplane_content_findings"] == ["aws_access_key"]
        assert AWS not in json.dumps(body)


def test_js_rules_compile_and_match_python(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    plugin = tmp_path / "steerplane.mjs"
    plugin.write_text(ah.render_plugin("opencode", "http://h/hooks/opencode"), encoding="utf-8")
    samples = [text for text, _ in CASES] + [
        "def add(a, b):\n    return a + b\n",
        "order id 1234567890123456",
        "aadhaar 2341 2341 2346",
        "IBAN GB82 WEST 1234 5698 7654 32",
        "ssn 123-45-6789",
    ]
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
                f"const samples = {json.dumps(samples)};",
                "for (const s of samples) {",
                "  await hooks['tool.execute.before']({ tool: 'write', sessionID: 's1', callID: 'c' },"
                " { args: { filePath: 'C:/proj/a.txt', content: s } });",
                "}",
                "console.log(JSON.stringify(bodies.filter(b => b.hook_event_name === 'PreToolUse')"
                ".map(b => b.steerplane_content_findings)));",
            ]
        ),
        encoding="utf-8",
    )
    out = subprocess.run(["node", str(runner)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    js = json.loads(out.stdout.strip().splitlines()[-1])
    py = [cs.content_findings({"filePath": "C:/proj/a.txt", "content": s}) for s in samples]
    assert [sorted(x) for x in js] == [sorted(x) for x in py]
    assert "iban" in py[-2] and "us_ssn" in py[-1]


def test_openclaw_plugin_sends_findings():
    source = ah.render_plugin("openclaw", "http://h")
    assert "steerplane_content_findings: contentFindings(event.params)" in source
    assert "process.env" not in source
