"""
SteerPlane hooks for coding agents other than Claude Code.

Each agent gets the same checks as ``steerplane claude-code``: every tool call
is sent to the SteerPlane server before it runs (policies, spend and token
limits, a stopped session), model token counts are added to the session's run,
and new work is refused once a limit is reached.

Command-hook agents (this module is the hook):

* ``codex``        OpenAI Codex CLI and app      ~/.codex/hooks.json or .codex/hooks.json
* ``antigravity``  Google Antigravity (CLI, IDE, app)  ~/.gemini/config/hooks.json or .agents/hooks.json
* ``gemini-cli``   Google Gemini CLI             ~/.gemini/settings.json or .gemini/settings.json
* ``copilot``      GitHub Copilot CLI            ~/.copilot/hooks/steerplane.json or .github/hooks/
* ``cursor``       Cursor                        ~/.cursor/hooks.json or .cursor/hooks.json

Plugin agents (``install`` writes a small plugin that calls the server itself):
``opencode`` and ``openclaw`` (JavaScript) and ``hermes`` (Python, Hermes Agent).

Any other tool with Claude-Code-style hooks (a ``PreToolUse`` event with
``tool_name`` and ``tool_input`` on stdin; Devin, Qwen Code and others read that
format) can use ``steerplane hook --name <tool>``: see ``generic_hook``.

Only tool names, what a tool acts on (a shell command, file path, URL or search
pattern), session ids, model names and token counts leave the machine: never
prompts, replies, file contents or tool output.

The key comes from ``STEERPLANE_API_KEY`` or, after ``install --save-key``, from
``~/.steerplane/credentials.json``. The server is the one ``install`` wrote into
the hook (``--url``), else ``STEERPLANE_API_URL`` + ``/hooks/<agent>``, else
SteerPlane Cloud.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import content_scan
from .utils import hook_python, resolve_localhost

DEFAULT_SERVER = "https://cloud-api.steerplane.com"
COMMAND_AGENTS = ("codex", "antigravity", "gemini-cli", "copilot", "cursor")
PLUGIN_AGENTS = ("opencode", "openclaw", "hermes")
AGENTS = COMMAND_AGENTS + PLUGIN_AGENTS
_TIMEOUT_SEC = 8
# Agents whose hooks can't ask the user tell the server so; SteerPlane Cloud then
# holds the call for an answer on its Approvals page, for up to this long.
APPROVAL_WAIT_SEC = 60
_TOOL_TIMEOUT_SEC = APPROVAL_WAIT_SEC + 15
# Cursor lets a hook run longer, so its calls can wait for a person for up to
# 5 minutes (as long as the key's own setting allows).
_CURSOR_WAIT_SEC = 300
_SHORT_TIMEOUT_SEC = 2.5  # Codex gives SessionEnd hooks 3 seconds at most
# The server checks commands and paths whole and saves only their start: a cut here
# would hide the end of a long command, or the ninth file of a patch, from the rules.
_ARG_CAP = 200_000
_MAX_ARGUMENTS = 500
_MAX_READ_BYTES = 64 * 1024 * 1024

# Fields whose string value says what a tool acts on, across agents.
ARGUMENT_FIELDS = (
    "command",
    "CommandLine",
    "cmd",
    "file_path",
    "filePath",
    "absolute_path",
    "notebook_path",
    "path",
    "Path",
    "AbsolutePath",
    "TargetFile",
    "url",
    "Url",
    "Uri",
    "uri",
    "query",
    "Query",
    "pattern",
)

# Claude Code names for each agent's built-in tools, so one "coding-agents"
# policy can cover every agent. Taken from each agent's documentation or from
# its hook payloads observed in real runs.
TOOL_ALIASES: dict[str, dict[str, str]] = {
    "codex": {"Bash": "Bash", "apply_patch": "Edit", "spawn_agent": "Agent"},
    "antigravity": {
        "run_command": "Bash",
        "read_file": "Read",
        "write_file": "Write",
        "edit_file": "Edit",
        "search_web": "WebSearch",
        "invoke_subagent": "Agent",
    },
    "gemini-cli": {
        "run_shell_command": "Bash",
        "read_file": "Read",
        "read_many_files": "Read",
        "write_file": "Write",
        "replace": "Edit",
        "glob": "Glob",
        "search_file_content": "Grep",
        "grep_search": "Grep",
        "web_fetch": "WebFetch",
        "google_web_search": "WebSearch",
        "list_directory": "LS",
    },
    # Copilot's "PreToolUse" (PascalCase) payload already uses Claude Code names.
    "copilot": {},
    "cursor": {
        "Shell": "Bash",
        "Read": "Read",
        "Write": "Write",
        "StrReplace": "Edit",
        "EditNotebook": "NotebookEdit",
        "Delete": "Delete",
        "Grep": "Grep",
        "Glob": "Glob",
        "Task": "Agent",
        "WebFetch": "WebFetch",
        "WebSearch": "WebSearch",
        "TodoWrite": "TodoWrite",
    },
    "opencode": {
        "bash": "Bash",
        "read": "Read",
        "write": "Write",
        "edit": "Edit",
        "multiedit": "Edit",
        "patch": "Edit",
        "apply_patch": "Edit",
        "glob": "Glob",
        "grep": "Grep",
        "list": "LS",
        "webfetch": "WebFetch",
        "websearch": "WebSearch",
        "task": "Agent",
        "todowrite": "TodoWrite",
    },
    "hermes": {
        "terminal": "Bash",
        "execute_code": "Bash",
        "process": "Bash",
        "read_file": "Read",
        "write_file": "Write",
        "patch": "Edit",
        "search_files": "Grep",
        "web_search": "WebSearch",
        "web_extract": "WebFetch",
        "delegate_task": "Agent",
    },
    "openclaw": {
        "exec": "Bash",
        "read": "Read",
        "write": "Write",
        "edit": "Edit",
        "apply_patch": "Edit",
        "web_fetch": "WebFetch",
        "web_search": "WebSearch",
        "spawn_agent": "Agent",
    },
}

_PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)


# ─── settings ────────────────────────────────────────────────────────────


def steerplane_dir() -> Path:
    base = os.getenv("STEERPLANE_HOME", "").strip()
    return Path(base) if base else Path.home() / ".steerplane"


def credentials_path() -> Path:
    return steerplane_dir() / "credentials.json"


def load_key() -> str:
    """The SteerPlane key: the environment first, then the saved credentials file."""
    key = os.getenv("STEERPLANE_API_KEY", "").strip()
    if key.startswith("sk_sp_"):
        return key
    try:
        data = json.loads(credentials_path().read_text(encoding="utf-8"))
        saved = str(data.get("api_key", "")).strip() if isinstance(data, dict) else ""
    except (OSError, ValueError):
        saved = ""
    return saved if saved.startswith("sk_sp_") else ""


def save_key(key: str) -> Path:
    if not key.startswith("sk_sp_"):
        raise ValueError("that isn't a SteerPlane key: it should start with sk_sp_")
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
        data = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        pass
    data["api_key"] = key
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def hook_url(agent: str) -> str:
    url = os.getenv("STEERPLANE_HOOK_URL", "").strip()
    if url:
        return url
    api = os.getenv("STEERPLANE_API_URL", "").strip().rstrip("/") or DEFAULT_SERVER
    return f"{api}/hooks/{agent}"


# ─── what a tool acts on ─────────────────────────────────────────────────


def extract_arguments(tool: str, tool_input: Any) -> list[str]:
    """Commands, file paths, URLs and search patterns of one tool call.

    Never file contents: only the fields listed in ``ARGUMENT_FIELDS``, plus the
    file names an ``apply_patch`` touches (not the patch itself).
    """
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            tool_input = {"command": tool_input}
    if not isinstance(tool_input, dict):
        return []
    found: list[str] = []
    if tool == "apply_patch" or (
        isinstance(tool_input.get("command"), str) and "*** Begin Patch" in tool_input["command"]
    ):
        patch = str(tool_input.get("command") or tool_input.get("input") or "")
        found.extend(m.strip() for m in _PATCH_FILE.findall(patch))
    else:
        for field in ARGUMENT_FIELDS:
            value = tool_input.get(field)
            if isinstance(value, str) and value.strip():
                found.append(value)
            elif isinstance(value, list):
                found.extend(v for v in value if isinstance(v, str) and v.strip())
    seen: list[str] = []
    for item in found:
        item = item[:_ARG_CAP]
        if item not in seen:
            seen.append(item)
    return seen[:_MAX_ARGUMENTS]


def _is_patch(tool_input: Any) -> bool:
    """A shell call that is really ``apply_patch`` (Codex often runs it that way)."""
    if isinstance(tool_input, dict):
        tool_input = tool_input.get("command")
    return isinstance(tool_input, str) and "*** Begin Patch" in tool_input


def tool_alias(agent: str, tool: str, tool_input: Any = None) -> str:
    if agent == "codex" and (tool == "apply_patch" or _is_patch(tool_input)):
        return "Edit"
    if agent == "antigravity" and tool == "call_mcp_tool" and isinstance(tool_input, dict):
        server, name = tool_input.get("ServerName"), tool_input.get("ToolName")
        if isinstance(server, str) and isinstance(name, str):
            return f"mcp__{server}__{name}"
    if agent == "cursor" and tool.startswith("MCP:"):
        return f"mcp__cursor__{tool[4:]}"
    return TOOL_ALIASES.get(agent, {}).get(tool, "")


# ─── sending ─────────────────────────────────────────────────────────────


def post(body: dict, key: str, url: str, timeout: float = _TIMEOUT_SEC) -> Any:
    """Send one event; returns the server's parsed answer. Raises on any failure,
    including an empty or non-JSON body."""
    request = urllib.request.Request(
        resolve_localhost(url)[0],
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": "steerplane-agent-hook",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read().decode("utf-8", errors="replace")
    return json.loads(text)


class Verdict:
    """The server's answer, or why there is none."""

    def __init__(
        self,
        decision: str | None,
        reason: str = "",
        *,
        reached: bool = True,
        unreachable: bool = False,
    ):
        self.decision = decision  # "deny", "ask" or None
        self.reason = reason
        self.reached = reached  # the server read the event (and any usage in it)
        self.unreachable = unreachable  # network failure or an error status


def ask_server(body: dict, url: str, timeout: float = _TIMEOUT_SEC) -> Verdict:
    """Ask the server about one event. Never raises.

    No key, an unreachable server or a broken answer comes back as a "deny":
    the caller decides whether that blocks (tool calls) or not (usage).
    """
    key = load_key()
    if not key:
        return Verdict(
            "deny",
            "SteerPlane: no SteerPlane key. Set STEERPLANE_API_KEY (it starts with sk_sp_) "
            "or run the install command again with --save-key.",
            reached=False,
        )
    try:
        answer = post(body, key, url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            answer = json.loads(exc.read().decode("utf-8", errors="replace") or "{}")
        except ValueError:
            answer = {}
        if not isinstance(answer, dict) or answer.get("decision") not in ("deny", "ask"):
            return Verdict(
                "deny",
                f"SteerPlane: the server answered {exc.code}, so this waits.",
                reached=False,
                unreachable=True,
            )
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return Verdict(
            "deny",
            f"SteerPlane: couldn't reach {url} ({exc}), so this waits.",
            reached=False,
            unreachable=True,
        )
    else:
        if not isinstance(answer, dict):
            return Verdict(
                "deny",
                "SteerPlane: the server sent an answer this hook can't read, so this waits.",
                reached=False,
                unreachable=True,
            )
        decision = answer.get("decision")
        if decision not in ("deny", "ask"):
            return Verdict(None)
        return Verdict(decision, str(answer.get("reason") or f"SteerPlane: {decision}"))
    # An error status whose body still says deny/ask (e.g. an unknown agent).
    decision = answer.get("decision")
    return Verdict(decision, str(answer.get("reason") or f"SteerPlane: {decision}"), reached=False)


# ─── state per session (read positions in transcripts) ───────────────────


def _state_path(agent: str, session_id: str) -> Path:
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")[:80] or "default"
    return steerplane_dir() / agent / f"{safe}.json"


def _load_state(agent: str, session_id: str) -> dict:
    try:
        data = json.loads(_state_path(agent, session_id).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(agent: str, session_id: str, state: dict) -> None:
    path = _state_path(agent, session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _cleanup_old_state(agent: str, max_age_sec: int = 14 * 24 * 3600) -> None:
    try:
        cutoff = time.time() - max_age_sec
        for path in (steerplane_dir() / agent).glob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
    except OSError:
        pass


def _count(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def read_jsonl_rows(path: Path, offset: int) -> tuple[list[dict], int]:
    """Whole JSON lines written after ``offset``, and the new offset."""
    try:
        size = path.stat().st_size
    except OSError:
        return [], offset
    if size < offset:  # replaced: start over, the server de-duplicates
        offset = 0
    if size == offset:
        return [], offset
    with path.open("rb") as handle:
        handle.seek(offset)
        chunk = handle.read(min(size - offset, _MAX_READ_BYTES))
    end = chunk.rfind(b"\n")
    if end < 0:
        return [], offset
    chunk = chunk[: end + 1]
    rows = []
    for raw in chunk.splitlines():
        try:
            row = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows, offset + len(chunk)


# ─── Codex ───────────────────────────────────────────────────────────────


def codex_usage(event: dict) -> list[dict]:
    """Token counts of one Codex model request (PostModelRequest).

    Codex's ``input_tokens`` includes both the cached part (``cached_input_tokens``)
    and the part written to the cache (``cache_write_input_tokens``): Codex's own
    test in codex-api/src/sse/responses.rs has input 100 = 40 cached + 60 written.
    Only the rest is counted as new input.
    """
    usage = event.get("token_usage")
    model = event.get("model")
    request_id = event.get("request_id")
    if not (isinstance(usage, dict) and isinstance(model, str) and isinstance(request_id, str)):
        return []
    cached = _count(usage.get("cached_input_tokens"))
    written = _count(usage.get("cache_write_input_tokens"))
    return [
        {
            "message_id": f"codex:{request_id}:{_count(event.get('attempt_number'))}",
            "model": model,
            "input_tokens": max(_count(usage.get("input_tokens")) - cached - written, 0),
            "output_tokens": _count(usage.get("output_tokens")),
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": written,
        }
    ]


def codex_handle(event: dict, url: str) -> tuple[dict | None, int]:
    name = event.get("hook_event_name")
    session = str(event.get("session_id") or "")
    if name == "PreToolUse":
        tool = str(event.get("tool_name") or "")
        body = {
            "hook_event_name": "PreToolUse",
            "session_id": session,
            "tool_name": tool,
            "steerplane_tool_alias": tool_alias("codex", tool, event.get("tool_input")),
            "steerplane_arguments": extract_arguments(tool, event.get("tool_input")),
            "steerplane_content_findings": content_scan.content_findings(event.get("tool_input")),
            "tool_use_id": event.get("tool_use_id"),
            "permission_mode": event.get("permission_mode"),
            "cwd": event.get("cwd"),
            "steerplane_can_ask": False,
            "steerplane_wait_sec": APPROVAL_WAIT_SEC,
        }
        verdict = ask_server(body, url, timeout=_TOOL_TIMEOUT_SEC)
        if verdict.decision is None:
            return None, 0
        reason = verdict.reason
        if verdict.decision == "ask":
            reason += " Codex hooks can't ask a person to approve a call, so it was refused."
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }, 0
    if name == "UserPromptSubmit":
        verdict = ask_server({"hook_event_name": "UserPromptSubmit", "session_id": session}, url)
        if verdict.decision and not verdict.unreachable:
            return {"decision": "block", "reason": verdict.reason}, 0
        return None, 0
    if name == "PostModelRequest":
        items = codex_usage(event)
        if items:
            ask_server(
                {
                    "hook_event_name": "PostModelRequest",
                    "session_id": session,
                    "steerplane_usage": items,
                },
                url,
            )
        return None, 0
    if name in ("Stop", "SubagentStop"):
        ask_server({"hook_event_name": "Stop", "session_id": session}, url)
        return {}, 0  # Codex expects JSON on stdout for Stop
    if name == "SessionEnd":
        ask_server(
            {"hook_event_name": "SessionEnd", "session_id": session},
            url,
            timeout=_SHORT_TIMEOUT_SEC,
        )
        return None, 0
    return None, 0


# ─── Antigravity ─────────────────────────────────────────────────────────


def antigravity_usage(event: dict, state: dict) -> list[dict]:
    """Token counts of model replies written to the conversation's transcript.

    Each reply is a line with ``model``, ``input_tokens``, ``cache_read_tokens``
    and ``output_tokens``. ``input_tokens`` does not include the cached part:
    measured on agy 1.0.14, a second turn logged 2,192 input + 30,404 cached
    after a first turn of 32,453 input.
    """
    value = event.get("transcriptPath")
    conversation = str(event.get("conversationId") or "")
    if not isinstance(value, str) or not value:
        return []
    from . import claude_code

    path = Path(os.path.expanduser(value))
    offsets = state.setdefault("offsets", {})
    if value not in offsets:
        # First look at this chat. If it starts with a prompt, what the chat holds
        # already was used before SteerPlane. Saved now, so the starting point stays
        # right even if the server can't be reached.
        prompt = event.get("hookEventName") == "PreInvocation"
        offsets[value] = claude_code.file_end(path) if prompt else 0
        _save_state("antigravity", conversation, state)
    rows, offsets[value] = read_jsonl_rows(path, int(offsets.get(value) or 0))
    items = []
    for row in rows:
        model = row.get("model")
        if not isinstance(model, str) or "input_tokens" not in row:
            continue
        cached = _count(row.get("cache_read_tokens"))
        items.append(
            {
                "message_id": f"agy:{conversation}:{row.get('step_index')}",
                "model": model,
                "input_tokens": _count(row.get("input_tokens")),
                "output_tokens": _count(row.get("output_tokens")),
                "cache_read_input_tokens": cached,
            }
        )
    return items


def antigravity_folder(event: dict) -> str:
    """The folder Antigravity is working in: ``cwd``, else its first workspace."""
    cwd = event.get("cwd")
    if isinstance(cwd, str) and cwd:
        return cwd
    paths = event.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str):
        return paths[0]
    return ""


def antigravity_handle(event: dict, url: str) -> tuple[dict | None, int]:
    name = event.get("hookEventName")
    session = str(event.get("conversationId") or "")
    if name == "PreToolUse":
        call = event.get("toolCall") if isinstance(event.get("toolCall"), dict) else {}
        tool = str(call.get("name") or "")
        args = call.get("args")
        body = {
            "hook_event_name": "PreToolUse",
            "session_id": session,
            "tool_name": tool,
            "steerplane_tool_alias": tool_alias("antigravity", tool, args),
            "steerplane_arguments": extract_arguments(tool, args),
            "steerplane_content_findings": content_scan.content_findings(args),
            "tool_use_id": call.get("id"),
            "cwd": antigravity_folder(event),
        }
        verdict = ask_server(body, url)
        if verdict.decision is None:
            return {"decision": "allow"}, 0
        decision = "force_ask" if verdict.decision == "ask" else "deny"
        return {"decision": decision, "reason": verdict.reason}, 0
    state = _load_state("antigravity", session)
    items = antigravity_usage(event, state)
    if name == "PreInvocation":
        body = {"hook_event_name": "UserPromptSubmit", "session_id": session}
        if items:
            body["steerplane_usage"] = items
        verdict = ask_server(body, url)
        if verdict.reached:
            _save_state("antigravity", session, state)
        if verdict.decision and not verdict.unreachable:
            return {
                "injectSteps": [{"errorMessage": {"userMessage": verdict.reason}}],
                "terminationBehavior": "terminate",
            }, 0
        return {}, 0
    if name in ("PostInvocation", "PostToolUse", "Stop"):
        body = {
            "hook_event_name": "Stop" if name == "Stop" else "PostToolUse",
            "session_id": session,
        }
        if items:
            body["steerplane_usage"] = items
        verdict = ask_server(body, url)
        if verdict.reached:
            _save_state("antigravity", session, state)
        if name == "Stop":
            _cleanup_old_state("antigravity")
            return {"decision": "allow"}, 0
        return {}, 0
    return {}, 0


# ─── Gemini CLI ──────────────────────────────────────────────────────────


def _gemini_replies(text: str) -> list[dict]:
    """Gemini replies in a session file, the latest copy of each.

    Gemini CLI 0.72 writes JSON Lines: a header, then one line per message and
    ``{"$set": ...}`` updates; a reply is written again (same ``id``) as its
    tool calls progress. Older versions wrote one JSON document with
    ``messages``. Both are read.
    """
    rows: list = []
    try:
        whole = json.loads(text)
        if isinstance(whole, dict) and isinstance(whole.get("messages"), list):
            rows = whole["messages"]
    except ValueError:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    latest: dict[str, dict] = {}
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("type") == "gemini"
            and isinstance(row.get("id"), str)
            and isinstance(row.get("tokens"), dict)
            and isinstance(row.get("model"), str)
        ):
            latest[row["id"]] = row
    return list(latest.values())


def gemini_usage(event: dict, state: dict) -> list[dict]:
    """Token counts of Gemini replies in the session file (``transcript_path``).

    Each reply has ``tokens`` with ``input``, ``output``, ``cached``,
    ``thoughts``, ``tool`` and ``total``, copied from the Gemini API's
    ``usageMetadata``: ``input`` (promptTokenCount) includes the ``cached``
    part, and ``thoughts`` and ``tool`` are counted apart from ``output``, so
    ``total = input + output + thoughts + tool``. Checked against Gemini CLI
    0.72.0 with fixed usage numbers. Replies already sent are remembered by id.
    """
    value = event.get("transcript_path")
    if not isinstance(value, str) or not value:
        return []
    try:
        text = Path(value).read_text(encoding="utf-8")
    except OSError:
        return []
    sent = set(state.get("sent") or [])
    items = []
    for reply in _gemini_replies(text):
        msg_id, tokens = reply["id"], reply["tokens"]
        if msg_id in sent or not (_count(tokens.get("input")) or _count(tokens.get("output"))):
            continue
        cached = _count(tokens.get("cached"))
        items.append(
            {
                "message_id": f"gemini:{msg_id}",
                "model": reply["model"],
                "input_tokens": max(_count(tokens.get("input")) - cached, 0)
                + _count(tokens.get("tool")),
                "output_tokens": _count(tokens.get("output")) + _count(tokens.get("thoughts")),
                "cache_read_input_tokens": cached,
            }
        )
        sent.add(msg_id)
    first_look = "sent" not in state
    state["sent"] = sorted(sent)[-5000:]
    if first_look:  # if it starts with a prompt, the chat's past calls came before SteerPlane
        prompt = event.get("hook_event_name") == "BeforeAgent"
        start = state if prompt else {**state, "sent": []}
        _save_state("gemini-cli", str(event.get("session_id") or ""), start)
        if prompt:
            return []
    return items


def gemini_handle(event: dict, url: str) -> tuple[dict | None, int]:
    name = event.get("hook_event_name")
    session = str(event.get("session_id") or "")
    state = _load_state("gemini-cli", session)
    # The reply that asked for a tool is already in the session file when
    # BeforeTool runs, so its tokens count before the tool call is checked.
    items = gemini_usage(event, state)

    def send(body: dict, timeout: float = _TIMEOUT_SEC) -> Verdict:
        if items:
            body["steerplane_usage"] = items
        verdict = ask_server(body, url, timeout=timeout)
        if verdict.reached:
            _save_state("gemini-cli", session, state)
        return verdict

    if name == "BeforeTool":
        tool = str(event.get("tool_name") or "")
        verdict = send(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "tool_name": tool,
                "steerplane_tool_alias": tool_alias("gemini-cli", tool),
                "steerplane_arguments": extract_arguments(tool, event.get("tool_input")),
                "steerplane_content_findings": content_scan.content_findings(
                    event.get("tool_input")
                ),
                "cwd": event.get("cwd"),
                "steerplane_can_ask": False,
                "steerplane_wait_sec": APPROVAL_WAIT_SEC,
            },
            timeout=_TOOL_TIMEOUT_SEC,
        )
        if verdict.decision is None:
            return {}, 0
        reason = verdict.reason
        if verdict.decision == "ask":
            reason += " Gemini CLI hooks can't ask a person to approve a call, so it was refused."
        return {"decision": "deny", "reason": reason}, 0
    if name == "BeforeAgent":
        verdict = send({"hook_event_name": "UserPromptSubmit", "session_id": session})
        if verdict.decision and not verdict.unreachable:
            return {"decision": "deny", "reason": verdict.reason}, 0
        return {}, 0
    if name in ("AfterAgent", "AfterTool", "SessionEnd"):
        event_name = {"AfterAgent": "Stop", "AfterTool": "PostToolUse"}.get(name, "SessionEnd")
        timeout = _SHORT_TIMEOUT_SEC if name == "SessionEnd" else _TIMEOUT_SEC
        send({"hook_event_name": event_name, "session_id": session}, timeout=timeout)
        if name == "SessionEnd":
            _cleanup_old_state("gemini-cli")
        return {}, 0
    return {}, 0


# ─── GitHub Copilot CLI ──────────────────────────────────────────────────


_SESSION_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def copilot_events_path(event: dict) -> Path | None:
    """Copilot CLI's session log: ``transcript_path``, or the default place for it."""
    value = event.get("transcript_path")
    if isinstance(value, str) and value:
        return Path(value)
    session = event.get("session_id")
    if not (isinstance(session, str) and _SESSION_ID.match(session)) or session in (".", ".."):
        return None
    base = Path(os.getenv("COPILOT_HOME") or Path.home() / ".copilot")
    return base / "session-state" / session / "events.jsonl"


def _is_user_message(line: str) -> bool:
    try:
        row = json.loads(line)
    except ValueError:
        return False
    return isinstance(row, dict) and row.get("type") == "user.message"


def copilot_usage(event: dict, state: dict) -> list[dict]:
    """Token counts from Copilot CLI's ``session.usage_record`` events.

    Each record is one model call. ``copilotUsage.tokenDetails`` splits it into
    ``input``, ``cache_read``, ``cache_write`` and ``output`` counts that don't
    overlap (checked on Copilot CLI 1.0.67: input 3 + cache_write 16,963 +
    output 110, with ``inputTokens`` 16,966). The record is written before the
    tool call it asked for reaches PreToolUse. Copilot bills in AI credits, so
    only tokens are sent; the server prices the model if it knows it.
    """
    path = copilot_events_path(event)
    if path is None:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    sent = set(state.get("sent") or [])
    first_look = "sent" not in state
    items = []
    for line in text.splitlines():
        if first_look and '"user.message"' in line and _is_user_message(line):
            # First time we see this chat, and Copilot has no prompt event: calls
            # before the latest prompt were made before SteerPlane.
            items = []
            continue
        if '"session.usage_record"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        usage = (row.get("data") or {}).get("usage") if isinstance(row, dict) else None
        record_id = row.get("id") if isinstance(row, dict) else None
        if not (isinstance(usage, dict) and isinstance(record_id, str)) or record_id in sent:
            continue
        model = usage.get("model")
        if not isinstance(model, str):
            continue
        counts = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
        details = (usage.get("copilotUsage") or {}).get("tokenDetails")
        if isinstance(details, list) and details:
            for d in details:
                if isinstance(d, dict) and d.get("tokenType") in counts:
                    counts[d["tokenType"]] += _count(d.get("tokenCount"))
        else:
            read, write = (
                _count(usage.get("cacheReadTokens")),
                _count(usage.get("cacheWriteTokens")),
            )
            counts = {
                "input": max(_count(usage.get("inputTokens")) - read - write, 0),
                "cache_read": read,
                "cache_write": write,
                "output": _count(usage.get("outputTokens")),
            }
        items.append(
            {
                "message_id": f"copilot:{record_id}",
                "model": model,
                "input_tokens": counts["input"],
                "output_tokens": counts["output"],
                "cache_read_input_tokens": counts["cache_read"],
                "cache_creation_input_tokens": counts["cache_write"],
            }
        )
        sent.add(record_id)
    state["sent"] = sorted(sent)[-5000:]
    if first_look:  # remember the old calls even if the server can't be reached now
        new = {item["message_id"].removeprefix("copilot:") for item in items}
        old = {"sent": sorted(sent - new)[-5000:]}
        _save_state("copilot", str(event.get("session_id") or ""), {**state, **old})
    return items


def copilot_handle(event: dict, url: str) -> tuple[dict | None, int]:
    """Copilot CLI events in its Claude-compatible (PascalCase) format."""
    name = event.get("hook_event_name")
    session = str(event.get("session_id") or "")
    state = _load_state("copilot", session)
    items = copilot_usage(event, state)

    def send(body: dict) -> Verdict:
        if items:
            body["steerplane_usage"] = items
        verdict = ask_server(body, url)
        if verdict.reached:
            _save_state("copilot", session, state)
        return verdict

    if name == "PreToolUse":
        tool = str(event.get("tool_name") or "")
        verdict = send(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "tool_name": tool,
                "steerplane_tool_alias": tool,
                "steerplane_arguments": extract_arguments(tool, event.get("tool_input")),
                "steerplane_content_findings": content_scan.content_findings(
                    event.get("tool_input")
                ),
                "cwd": event.get("cwd"),
            }
        )
        if verdict.decision is None:
            return None, 0
        return {
            "permissionDecision": verdict.decision,
            "permissionDecisionReason": verdict.reason,
        }, 0
    if name in ("Stop", "SessionEnd", "PostToolUse"):
        send({"hook_event_name": name, "session_id": session})
        if name == "SessionEnd":
            _cleanup_old_state("copilot")
        return None, 0
    return None, 0


# ─── Cursor ──────────────────────────────────────────────────────────────


def cursor_usage(event: dict) -> list[dict]:
    """Token counts of one Cursor turn, from its ``stop`` event.

    ``input_tokens`` includes what was read from and written to the cache, so
    only the rest is counted as new input.
    """
    model, turn = event.get("model"), event.get("generation_id")
    if not (isinstance(model, str) and model and isinstance(turn, str) and turn):
        return []
    read, written = _count(event.get("cache_read_tokens")), _count(event.get("cache_write_tokens"))
    total, output = _count(event.get("input_tokens")), _count(event.get("output_tokens"))
    if not (total or output):
        return []
    return [
        {
            "message_id": f"cursor:{turn}:{_count(event.get('loop_count'))}",
            "model": model,
            "input_tokens": max(total - read - written, 0),
            "output_tokens": output,
            "cache_read_input_tokens": read,
            "cache_creation_input_tokens": written,
        }
    ]


# What one Cursor model call looks like until this machine has seen a finished
# turn (measured on Cursor 3.35: about 20,000 tokens in, most of them cached).
_CURSOR_RATES = "_last-turn"
_CURSOR_FIRST_GUESS = {"input": 20_000, "cached": 0.8, "output": 150}
_CHARS_PER_TOKEN = 4


def cursor_transcript(event: dict) -> Path | None:
    """The conversation's transcript. Cursor doesn't always give the path."""
    given = event.get("transcript_path")
    if isinstance(given, str) and given:
        return Path(given)
    session = str(event.get("conversation_id") or "")
    if not _SESSION_ID.fullmatch(session) or session in (".", ".."):
        return None
    found = (Path.home() / ".cursor" / "projects").glob(
        f"*/agent-transcripts/{session}/{session}.jsonl"
    )
    return next(iter(found), None)


def _cursor_replies(event: dict, offset: int) -> tuple[int, int, int, int]:
    """(model replies, tool calls, characters written, new offset) this turn."""
    path = cursor_transcript(event)
    if path is None:
        return 0, 0, 0, offset
    rows, end = read_jsonl_rows(path, offset)
    replies = tools = chars = 0
    for row in rows:
        if row.get("role") == "user":
            replies = tools = chars = 0
        elif row.get("role") == "assistant":
            replies += 1
            content = (row.get("message") or {}).get("content")
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict):
                    tools += part.get("type") == "tool_use"
                    chars += len(str(part.get("text") or "")) + (
                        len(json.dumps(part["input"])) if part.get("input") else 0
                    )
    return replies, tools, chars, end


def _read_size(tool_input: Any) -> int:
    """Roughly how many characters a file read adds to the conversation."""
    path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    try:
        return min(os.path.getsize(path), 100_000) if isinstance(path, str) else 0
    except (OSError, ValueError):
        return 0


def cursor_turn_estimate(event: dict, state: dict, rates: dict) -> dict | None:
    """About what this turn has used so far. Updates ``state``.

    Cursor gives exact token counts only when a turn ends. Until then this
    counts the model replies already made and multiplies by what a reply cost
    in the last finished turn. The exact numbers replace it at ``stop``.
    """
    model, turn = event.get("model"), event.get("generation_id")
    if not (isinstance(model, str) and model and isinstance(turn, str) and turn):
        return None
    now = state.get("turn")
    if not isinstance(now, dict) or now.get("id") != turn:
        now = state["turn"] = {"id": turn, "seen": 0, "read": 0, "calls": 0, "grown": 0}
    now["seen"] = _count(now.get("seen")) + 1
    replies, tools, chars, _ = _cursor_replies(event, _count(state.get("offset")))
    if replies:
        # The reply that asked for this call may not be in the file yet.
        calls = replies + (1 if tools < now["seen"] else 0)
    else:
        calls = now["seen"]
    grown = (chars + _count(now.get("read"))) // _CHARS_PER_TOKEN
    more = max(calls - _count(now.get("calls")), 0)
    now["calls"] = _count(now.get("calls")) + more
    now["grown"] = _count(now.get("grown")) + more * grown
    if event.get("tool_name") == "Read":
        now["read"] = _count(now.get("read")) + _read_size(event.get("tool_input"))

    guess = {**_CURSOR_FIRST_GUESS, **(rates if isinstance(rates, dict) else {})}
    base = _count(state.get("base")) or _count(guess["input"])
    total = now["calls"] * base + now["grown"]
    cached = min(max(float(guess["cached"]), 0.0), 1.0)
    return {
        "message_id": f"cursor-estimate:{turn}",
        "model": model,
        "input_tokens": int(total * (1 - cached)),
        "output_tokens": max(now["calls"] * _count(guess["output"]), chars // _CHARS_PER_TOKEN),
        "cache_read_input_tokens": int(total * cached),
        "cache_creation_input_tokens": 0,
    }


def cursor_learn(event: dict, state: dict, rates: dict) -> dict:
    """At the end of a turn: what a model call really cost, for the next estimate."""
    total, output = _count(event.get("input_tokens")), _count(event.get("output_tokens"))
    replies, _, _, offset = _cursor_replies(event, _count(state.get("offset")))
    now = state.pop("turn", None) or {}
    first = "base" not in state
    state["offset"] = offset
    calls = max(replies, _count(now.get("calls")))
    # A cancelled turn may not count its last reply, which would make replies look cheap.
    if not (total and calls) or event.get("status", "completed") != "completed":
        return rates
    per_call = max(total - _count(now.get("grown")), calls) // calls
    # What this turn added stays in the conversation, so the next turn starts there.
    state["base"] = per_call + _count(now.get("grown")) // calls
    return {
        "input": per_call if first or "input" not in rates else rates["input"],
        "cached": round(min(_count(event.get("cache_read_tokens")) / total, 1.0), 3),
        "output": max(output // calls, 1),
    }


def _cursor_deny(reason: str) -> dict:
    return {"permission": "deny", "user_message": reason, "agent_message": reason}


def cursor_handle(event: dict, url: str) -> tuple[dict | None, int]:
    """Cursor events. "No objection" is ``{}``, never "allow": that way Cursor
    still asks its user wherever it normally would."""
    name = event.get("hook_event_name")
    session = str(event.get("conversation_id") or event.get("session_id") or "")
    roots = event.get("workspace_roots")
    folder = roots[0] if isinstance(roots, list) and roots and isinstance(roots[0], str) else ""
    if re.match(r"^/[A-Za-z]:", folder):  # Cursor writes Windows folders as "/C:/..."
        folder = folder[1:]
    if name == "preToolUse":
        tool = str(event.get("tool_name") or "")
        tool_input = event.get("tool_input")
        state = _load_state("cursor", session)
        estimate = cursor_turn_estimate(event, state, _load_state("cursor", _CURSOR_RATES))
        _save_state("cursor", session, state)
        verdict = ask_server(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "steerplane_turn_estimate": [estimate] if estimate else [],
                "tool_name": tool,
                "steerplane_tool_alias": tool_alias("cursor", tool),
                "steerplane_arguments": extract_arguments(tool, tool_input),
                "steerplane_content_findings": content_scan.content_findings(tool_input),
                "cwd": folder or event.get("cwd"),
                # Cursor accepts "ask" from this event but doesn't enforce it, so
                # the call waits here for a yes on the Approvals page.
                "steerplane_can_ask": False,
                "steerplane_wait_sec": _CURSOR_WAIT_SEC,
            },
            url,
            timeout=_CURSOR_WAIT_SEC + 15,
        )
        if verdict.decision is None:
            return {}, 0
        reason = verdict.reason
        if verdict.decision == "ask":
            reason += " Cursor hooks can't ask a person to approve a call, so it was refused."
        return _cursor_deny(reason), 0
    if name == "beforeSubmitPrompt":
        verdict = ask_server(
            {"hook_event_name": "UserPromptSubmit", "session_id": session, "cwd": folder}, url
        )
        if verdict.decision and not verdict.unreachable:
            return {"continue": False, "user_message": verdict.reason}, 0
        return {}, 0
    if name in ("stop", "sessionEnd"):
        body = {
            "hook_event_name": "Stop" if name == "stop" else "SessionEnd",
            "session_id": session,
        }
        items = cursor_usage(event) if name == "stop" else []
        if items:
            body["steerplane_usage"] = items
        if name == "stop":
            state, rates = _load_state("cursor", session), _load_state("cursor", _CURSOR_RATES)
            _save_state("cursor", _CURSOR_RATES, cursor_learn(event, state, rates))
            _save_state("cursor", session, state)
        else:
            _cleanup_old_state("cursor")
        ask_server(body, url)
    return {}, 0


HANDLERS: dict[str, Callable[[dict, str], tuple[dict | None, int]]] = {
    "codex": codex_handle,
    "antigravity": antigravity_handle,
    "gemini-cli": gemini_handle,
    "copilot": copilot_handle,
    "cursor": cursor_handle,
}


def _fail_safe_reply(agent: str, event: dict, reason: str) -> dict | None:
    """What to print when the hook itself fails: refuse tool calls, let the rest go."""
    if agent == "codex" and event.get("hook_event_name") == "PreToolUse":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    if agent == "codex" and event.get("hook_event_name") in ("Stop", "SubagentStop"):
        return {}
    if agent == "antigravity":
        if event.get("hookEventName") == "PreToolUse":
            return {"decision": "deny", "reason": reason}
        return {"decision": "allow"} if event.get("hookEventName") == "Stop" else {}
    if agent == "gemini-cli":
        return (
            {"decision": "deny", "reason": reason}
            if event.get("hook_event_name") == "BeforeTool"
            else {}
        )
    if agent == "copilot" and event.get("hook_event_name") == "PreToolUse":
        return {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if agent == "cursor":
        return _cursor_deny(reason) if event.get("hook_event_name") == "preToolUse" else {}
    return None


def run_hook(agent: str, stdin_text: str, url: str | None = None) -> dict | None:
    """Handle one hook event; returns the JSON to print, or None for no output."""
    try:
        # Windows PowerShell can put a byte order mark before the event it pipes in.
        event = json.loads((stdin_text or "{}").lstrip("\ufeff"))
    except ValueError:
        event = None
    if not isinstance(event, dict):
        tool_event = {"gemini-cli": "BeforeTool", "cursor": "preToolUse"}.get(agent, "PreToolUse")
        return _fail_safe_reply(
            agent,
            {"hook_event_name": tool_event, "hookEventName": "PreToolUse"},
            "SteerPlane: the hook got an event it couldn't read.",
        )
    try:
        out, _code = HANDLERS[agent](event, url or hook_url(agent))
        return out
    except Exception as exc:  # pragma: no cover - last line of defence
        print(f"SteerPlane hook error: {exc!r}", file=sys.stderr)
        return _fail_safe_reply(agent, event, f"SteerPlane: the hook failed ({exc!r}).")


# ─── install ─────────────────────────────────────────────────────────────


def python_exe() -> str:
    return hook_python()[0]


def _module() -> str:
    return " ".join([*hook_python()[1], "-m steerplane.agent_hooks"])


def posix_command(agent: str, url: str) -> str:
    return f'"{python_exe()}" {_module()} hook {agent} --url {url}'


def powershell_command(agent: str, url: str) -> str:
    exe = python_exe().replace("'", "''")
    return f"& '{exe}' {_module()} hook {agent} --url '{url}'"


def _is_ours(handler: Any) -> bool:
    return isinstance(handler, dict) and "steerplane" in json.dumps(handler).lower()


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    loaded = json.loads(text)  # a broken file is left alone: the error says why
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} doesn't hold a JSON object")
    return loaded


def _write_json(path: Path, data: dict) -> None:
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _strip_ours(groups: list) -> list:
    """Matcher groups with SteerPlane's handlers removed; empty groups dropped."""
    kept = []
    for group in groups if isinstance(groups, list) else []:
        if isinstance(group, dict) and isinstance(group.get("hooks"), list):
            others = [h for h in group["hooks"] if not _is_ours(h)]
            if others:
                kept.append({**group, "hooks": others})
        elif not _is_ours(group):
            kept.append(group)
    return kept


def config_path(agent: str, scope: str, project_dir: str | os.PathLike = ".") -> Path:
    project = Path(project_dir)
    home = Path.home()
    if agent == "codex":
        codex_home = Path(os.getenv("CODEX_HOME") or home / ".codex")
        return (codex_home if scope == "user" else project / ".codex") / "hooks.json"
    if agent == "antigravity":
        if scope == "user":
            return home / ".gemini" / "config" / "hooks.json"
        return project / ".agents" / "hooks.json"
    if agent == "gemini-cli":
        gemini_home = Path(os.getenv("GEMINI_CLI_HOME") or home)
        return (gemini_home if scope == "user" else project) / ".gemini" / "settings.json"
    if agent == "copilot":
        if scope == "user":
            copilot_home = Path(os.getenv("COPILOT_HOME") or home / ".copilot")
            return copilot_home / "hooks" / "steerplane.json"
        return project / ".github" / "hooks" / "steerplane.json"
    if agent == "cursor":
        return (home if scope == "user" else project) / ".cursor" / "hooks.json"
    raise ValueError(f"no config file for {agent}")


def codex_block(url: str) -> dict:
    events = {
        "PreToolUse": {"matcher": "*", "timeout": _TOOL_TIMEOUT_SEC + 15, "onFailure": "block"},
        "UserPromptSubmit": {"timeout": 15},
        "PostModelRequest": {"timeout": 15},
        "Stop": {"timeout": 15},
        "SessionEnd": {"timeout": 3},
    }
    block = {}
    for event, opts in events.items():
        handler = {
            "type": "command",
            "command": posix_command("codex", url),
            "commandWindows": powershell_command("codex", url),
            "timeout": opts["timeout"],
            "statusMessage": "SteerPlane",
        }
        if "onFailure" in opts:
            handler["onFailure"] = opts["onFailure"]
        group: dict[str, Any] = {"hooks": [handler]}
        if "matcher" in opts:
            group["matcher"] = opts["matcher"]
        block[event] = [group]
    return block


def antigravity_block(url: str, windows: bool) -> dict:
    # Antigravity runs hook commands with cmd.exe on Windows and sh elsewhere; a
    # double-quoted program path works in both (PowerShell's "&" does not).
    del windows
    command = posix_command("antigravity", url)
    handler = {"type": "command", "command": command, "timeout": 15}
    return {
        "PreToolUse": [{"matcher": "*", "hooks": [dict(handler)]}],
        "PreInvocation": [dict(handler)],
        "PostInvocation": [dict(handler)],
        "Stop": [dict(handler)],
    }


def gemini_block(url: str, windows: bool) -> dict:
    command = powershell_command("gemini-cli", url) if windows else posix_command("gemini-cli", url)

    def group(timeout_ms: int, matcher: str | None = None) -> list:
        g: dict[str, Any] = {
            "hooks": [
                {"type": "command", "command": command, "name": "steerplane", "timeout": timeout_ms}
            ]
        }
        if matcher:
            g["matcher"] = matcher
        return [g]

    return {
        "BeforeTool": group((_TOOL_TIMEOUT_SEC + 15) * 1000, ".*"),
        "BeforeAgent": group(15000),
        "AfterAgent": group(15000),
        "SessionEnd": group(10000),
    }


def copilot_file(url: str) -> dict:
    def handler(timeout: int) -> dict:
        return {
            "type": "command",
            "exec": python_exe(),
            "args": [*_module().split(), "hook", "copilot", "--url", url],
            "timeoutSec": timeout,
        }

    return {
        "version": 1,
        "hooks": {
            "PreToolUse": [handler(20)],
            "Stop": [handler(15)],
            "SessionEnd": [handler(15)],
        },
    }


def cursor_block(url: str, windows: bool) -> dict:
    # Cursor runs hook commands with PowerShell on Windows and a POSIX shell elsewhere.
    command = powershell_command("cursor", url) if windows else posix_command("cursor", url)
    return {
        # failClosed: a hook that crashes, times out or answers nothing blocks the call.
        "preToolUse": [{"command": command, "timeout": _CURSOR_WAIT_SEC + 30, "failClosed": True}],
        "beforeSubmitPrompt": [{"command": command, "timeout": 15}],
        "stop": [{"command": command, "timeout": 15}],
        "sessionEnd": [{"command": command, "timeout": 15}],
    }


def install_command_agent(
    agent: str,
    scope: str = "user",
    project_dir: str | os.PathLike = ".",
    url: str | None = None,
    windows: bool | None = None,
) -> Path:
    """Write SteerPlane's hooks into the agent's config, keeping a ``.bak`` copy."""
    url = url or hook_url(agent)
    windows = (os.name == "nt") if windows is None else windows
    path = config_path(agent, scope, project_dir)
    if agent == "copilot":
        _write_json(path, copilot_file(url))
        return path
    data = _read_json(path)
    if agent == "codex":
        hooks = dict(data.get("hooks") or {})
        for event, groups in codex_block(url).items():
            hooks[event] = _strip_ours(hooks.get(event)) + groups
        data["hooks"] = hooks
    elif agent == "antigravity":
        data["steerplane"] = antigravity_block(url, windows)
    elif agent == "gemini-cli":
        hooks = dict(data.get("hooks") or {})
        for event, groups in gemini_block(url, windows).items():
            hooks[event] = _strip_ours(hooks.get(event)) + groups
        data["hooks"] = hooks
    elif agent == "cursor":
        hooks = dict(data.get("hooks") or {})
        for event, handlers in cursor_block(url, windows).items():
            hooks[event] = _strip_ours(hooks.get(event)) + handlers
        data = {"version": 1, **data, "hooks": hooks}
    else:
        raise ValueError(f"{agent} isn't a command-hook agent")
    _write_json(path, data)
    return path


def uninstall_command_agent(
    agent: str, scope: str = "user", project_dir: str | os.PathLike = "."
) -> Path | None:
    path = config_path(agent, scope, project_dir)
    if not path.exists():
        return None
    if agent == "copilot":
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
        path.unlink()
        return path
    data = _read_json(path)
    if agent == "antigravity":
        data.pop("steerplane", None)
    else:
        hooks = dict(data.get("hooks") or {})
        for event in list(hooks):
            kept = _strip_ours(hooks[event])
            if kept:
                hooks[event] = kept
            else:
                hooks.pop(event)
        if hooks:
            data["hooks"] = hooks
        else:
            data.pop("hooks", None)
    _write_json(path, data)
    return path


# ─── plugin agents: OpenCode and OpenClaw ────────────────────────────────

_JS_KEY_FROM_ENV = r"""
function steerplaneKey() {
  const env = (process.env.STEERPLANE_API_KEY || "").trim();
  if (env.startsWith("sk_sp_")) return env;
  try {
    const base = (process.env.STEERPLANE_HOME || "").trim() || path.join(os.homedir(), ".steerplane");
    const saved = JSON.parse(fs.readFileSync(path.join(base, "credentials.json"), "utf8")).api_key || "";
    return String(saved).trim().startsWith("sk_sp_") ? String(saved).trim() : "";
  } catch { return ""; }
}
"""

_JS_KEY_FROM_CONFIG = r"""
// OpenClaw's plugin scanner refuses plugins that read environment variables and
// send data, so the key comes from this plugin's OpenClaw config
// (plugins.entries.steerplane.config.apiKey) or ~/.steerplane/credentials.json.
let CONFIG_KEY = "";
const CREDENTIALS = __CREDENTIALS__;
function steerplaneKey() {
  if (CONFIG_KEY.startsWith("sk_sp_")) return CONFIG_KEY;
  try {
    const file = CREDENTIALS || path.join(os.homedir(), ".steerplane", "credentials.json");
    const saved = String(JSON.parse(fs.readFileSync(file, "utf8")).api_key || "").trim();
    return saved.startsWith("sk_sp_") ? saved : "";
  } catch { return ""; }
}
"""

_JS_COMMON = r"""
const URL_ = __URL__;
const ALIASES = __ALIASES__;
const FIELDS = __FIELDS__;
const PATCH_FILE = /^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$/gm;

__KEY_FN__

function toolArguments(tool, args) {
  let input = args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch { input = { command: input }; } }
  if (!input || typeof input !== "object") return [];
  const found = [];
  const patch = typeof input.patchText === "string" ? input.patchText
    : typeof input.input === "string" && input.input.includes("*** Begin Patch") ? input.input
    : typeof input.command === "string" && input.command.includes("*** Begin Patch") ? input.command : "";
  if (tool === "apply_patch" || tool === "patch" || patch) {
    for (const m of String(patch).matchAll(PATCH_FILE)) found.push(m[1].trim());
  } else {
    for (const f of FIELDS) {
      const v = input[f];
      if (typeof v === "string" && v.trim()) found.push(v);
      else if (Array.isArray(v)) for (const x of v) if (typeof x === "string" && x.trim()) found.push(x);
    }
  }
  return [...new Set(found.map((s) => s.slice(0, 200000)))].slice(0, 500);
}

const SCAN_RULES = __SCAN_RULES__;
const SCAN_CHECKS = {
  card(v) {
    const d = v.replace(/[ -]/g, ""); const n = d.length;
    if (n < 13 || n > 19 || new Set(d).size === 1 || !/^\d+$/.test(d)) return false;
    const p2 = +d.slice(0, 2), p3 = +d.slice(0, 3), p4 = +d.slice(0, 4), p6 = +d.slice(0, 6);
    const ok = (d[0] === "4" && [13, 16, 19].includes(n))
      || (((p2 >= 51 && p2 <= 55) || (p4 >= 2221 && p4 <= 2720)) && n === 16)
      || ((p2 === 34 || p2 === 37) && n === 15)
      || (((p3 >= 300 && p3 <= 305) || [36, 38, 39].includes(p2)) && n >= 14)
      || (p4 >= 3528 && p4 <= 3589 && n >= 16)
      || ((p4 === 6011 || (p3 >= 644 && p3 <= 649) || p2 === 65 || (p6 >= 622126 && p6 <= 622925)) && n >= 16)
      || (p2 === 62 && n >= 16)
      || (([60, 81, 82].includes(p2) || p3 === 508) && n === 16)
      || [5018, 5020, 5038, 5893, 6304, 6759, 6761, 6762, 6763].includes(p4);
    if (!ok) return false;
    let t = 0;
    for (let i = 0; i < n; i++) { let x = d.charCodeAt(n - 1 - i) - 48; if (i % 2) { x *= 2; if (x > 9) x -= 9; } t += x; }
    return t % 10 === 0;
  },
  aadhaar(v) {
    const d = v.replace(/[ -]/g, "");
    if (d.length !== 12 || !"23456789".includes(d[0]) || d === [...d].reverse().join("")) return false;
    const D = __VERHOEFF_D__, P = __VERHOEFF_P__;
    let c = 0;
    for (let i = 0; i < 12; i++) c = D[c][P[i % 8][+d[11 - i]]];
    return c === 0;
  },
  iban(v) {
    const s = v.replace(/\s/g, "").toUpperCase();
    if (s.length < 15 || s.length > 34) return false;
    const moved = s.slice(4) + s.slice(0, 4);
    let r = 0;
    for (const ch of moved) { const x = parseInt(ch, 36); r = Number((BigInt(r) * (x > 9 ? 100n : 10n) + BigInt(x)) % 97n); }
    return r === 1;
  },
  random(v) {
    if (v.length < 16 || v.includes("/")) return false;
    const counts = {}; for (const ch of v) counts[ch] = (counts[ch] || 0) + 1;
    let e = 0; for (const k in counts) { const p = counts[k] / v.length; e -= p * Math.log2(p); }
    return e >= 3.5 && /\d/.test(v) && /[A-Za-z]/.test(v);
  },
  ssn(v) {
    const [a, g, s] = v.split("-");
    return a !== "000" && a !== "666" && a[0] !== "9" && g !== "00" && s !== "0000";
  },
};
const SCAN_COMPILED = SCAN_RULES.map(([name, src, flags, check, group, hints]) =>
  [name, new RegExp(src, flags + "g"), check, group, hints]);

// Names of secret and personal-data rules that match what a call writes. Only
// the names are sent; the text never leaves this machine.
function contentFindings(args) {
  let input = args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch {} }
  const texts = []; let budget = 2000000;
  (function walk(v) {
    if (budget <= 0 || texts.length >= 2000) return;
    if (typeof v === "string") { texts.push(v.slice(0, budget)); budget -= v.length; }
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === "object") Object.values(v).forEach(walk);
  })(input);
  const found = new Set();
  for (const text of texts) {
    const lower = text.toLowerCase();
    for (const [name, re, check, group, hints] of SCAN_COMPILED) {
      if (found.has(name) || (hints.length && !hints.some((h) => lower.includes(h)))) continue;
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(text)) !== null) {
        if (m[0] === "") { re.lastIndex++; continue; }
        if (!check || SCAN_CHECKS[check](m[group] || "")) { found.add(name); break; }
      }
    }
  }
  return [...found];
}

async function ask(body, timeoutMs = 8000) {
  const key = steerplaneKey();
  if (!key) return { decision: "deny", reason: "SteerPlane: no SteerPlane key. Set STEERPLANE_API_KEY (it starts with sk_sp_) or run the install command again with --save-key." };
  try {
    const res = await fetch(URL_, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}`, "User-Agent": "steerplane-agent-hook" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    let answer = null;
    try { answer = await res.json(); } catch { answer = null; }
    if (!res.ok) {
      if (answer && (answer.decision === "deny" || answer.decision === "ask")) return { ...answer, unreachable: true };
      return { decision: "deny", reason: `SteerPlane: the server answered ${res.status}, so this waits.`, unreachable: true };
    }
    if (!answer || typeof answer !== "object") {
      return { decision: "deny", reason: "SteerPlane: the server sent an answer this hook can't read, so this waits.", unreachable: true };
    }
    if (answer.decision === "deny" || answer.decision === "ask") return answer;
    return { decision: null, reason: "" };
  } catch (err) {
    return { decision: "deny", reason: `SteerPlane: couldn't reach ${URL_} (${err && err.message ? err.message : err}), so this waits.`, unreachable: true };
  }
}
"""

OPENCODE_PLUGIN = (
    """// SteerPlane for OpenCode. Written by `steerplane opencode install`; safe to delete.
// Checks every tool call with the SteerPlane server before it runs and adds each
// reply's token counts to the session's run. Only tool names, what a tool acts on
// (commands, paths, URLs), the names of secret or personal-data rules a call's
// content matches (never the content), session ids, model names and token counts
// are sent.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
"""
    + _JS_COMMON
    + r"""
export const SteerPlane = async ({ client, directory } = {}) => {
  const sent = new Set();
  const models = new Map();
  const roots = new Map();
  // A subagent runs in a child session; its calls count toward the session that
  // started it, so one run (and one spend limit) covers the whole task.
  async function rootSession(id) {
    id = String(id || "");
    if (!id || !client || !client.session || typeof client.session.get !== "function") return id;
    if (roots.has(id)) return roots.get(id);
    let current = id;
    try {
      for (let depth = 0; depth < 8; depth++) {
        const res = await client.session.get({ path: { id: current } });
        const parent = res && res.data && res.data.parentID;
        if (!parent) break;
        current = String(parent);
      }
    } catch {}
    roots.set(id, current);
    return current;
  }
  return {
    "tool.execute.before": async (input, output) => {
      const tool = String(input.tool || "");
      const answer = await ask({
        hook_event_name: "PreToolUse",
        session_id: await rootSession(input.sessionID),
        tool_name: tool,
        steerplane_tool_alias: ALIASES[tool] || "",
        steerplane_arguments: toolArguments(tool, output && output.args),
        steerplane_content_findings: contentFindings(output && output.args),
        tool_use_id: String(input.callID || ""),
        cwd: typeof directory === "string" ? directory : "",
        steerplane_can_ask: false,
        steerplane_wait_sec: __APPROVAL_WAIT__,
      }, __TOOL_TIMEOUT_MS__);
      if (answer.decision === "deny" || answer.decision === "ask") {
        const extra = answer.decision === "ask" ? " OpenCode plugins can't ask a person to approve a call, so it was refused." : "";
        throw new Error(String(answer.reason || "SteerPlane: blocked") + extra);
      }
    },
    "chat.params": async (input) => {
      const answer = await ask({ hook_event_name: "UserPromptSubmit", session_id: await rootSession(input.sessionID) });
      if (answer.decision && !answer.unreachable) throw new Error(String(answer.reason || "SteerPlane: blocked"));
    },
    event: async ({ event }) => {
      try {
        if (event.type === "message.updated") {
          // Remember each reply's model; its token counts come with its steps.
          const info = event.properties && event.properties.info;
          if (info && info.role === "assistant" && info.id && info.modelID) models.set(info.id, String(info.modelID));
        } else if (event.type === "message.part.updated") {
          // One "step-finish" part per model call, with that call's own token
          // counts (a reply's "tokens" field keeps only its last step's counts).
          const part = event.properties && event.properties.part;
          if (!part || part.type !== "step-finish" || !part.id || !part.tokens || sent.has(part.id)) return;
          sent.add(part.id);
          const t = part.tokens, cache = t.cache || {};
          await ask({
            hook_event_name: "PostToolUse",
            session_id: await rootSession(part.sessionID),
            steerplane_usage: [{
              message_id: `opencode:${part.id}`,
              model: models.get(part.messageID) || "",
              input_tokens: Number(t.input) || 0,
              output_tokens: (Number(t.output) || 0) + (Number(t.reasoning) || 0),
              cache_read_input_tokens: Number(cache.read) || 0,
              cache_creation_input_tokens: Number(cache.write) || 0,
            }],
          });
        } else if (event.type === "session.deleted") {
          const info = event.properties && event.properties.info;
          if (info && info.id && !info.parentID) await ask({ hook_event_name: "SessionEnd", session_id: String(info.id) });
        }
      } catch {}
    },
  };
};
"""
)

OPENCLAW_PLUGIN = (
    """// SteerPlane for OpenClaw. Written by `steerplane openclaw install`; safe to delete.
// Checks every tool call with the SteerPlane server before it runs (refuse, or ask
// you through OpenClaw's approvals) and adds each run's token counts to the session.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
"""
    + _JS_COMMON
    + r"""
export default {
  id: "steerplane",
  name: "SteerPlane",
  description: "Checks tool calls and counts tokens with SteerPlane.",
  register(api) {
    const cfg = (api && api.pluginConfig) || {};
    if (typeof cfg.apiKey === "string") CONFIG_KEY = cfg.apiKey.trim();
    const sent = new Set();
    const perCall = new Set();
    const ids = new Map();
    const folders = new Map();
    // Tool-call hooks get no working folder; agent-level hooks do. Remember it per
    // session so folder limits can resolve relative paths.
    function remember(ctx) {
      if (!ctx) return;
      if (ctx.sessionKey && ctx.sessionId) ids.set(String(ctx.sessionKey), String(ctx.sessionId));
      if (typeof ctx.workspaceDir === "string" && ctx.workspaceDir) {
        if (ctx.sessionId) folders.set(String(ctx.sessionId), ctx.workspaceDir);
        if (ctx.sessionKey) folders.set(String(ctx.sessionKey), ctx.workspaceDir);
      }
    }
    function folderOf(ctx) {
      if (!ctx) return "";
      if (typeof ctx.workspaceDir === "string" && ctx.workspaceDir) return ctx.workspaceDir;
      return folders.get(String(ctx.sessionId || "")) || folders.get(String(ctx.sessionKey || "")) || "";
    }
    function sessionOf(ctx) {
      if (!ctx) return "";
      if (ctx.sessionId) return String(ctx.sessionId);
      return ids.get(String(ctx.sessionKey || "")) || "";
    }
    function usageBody(session, messageId, model, u) {
      return {
        hook_event_name: "PostToolUse",
        session_id: session,
        steerplane_usage: [{
          message_id: messageId,
          model: String(model),
          input_tokens: Number(u.input) || 0,
          output_tokens: Number(u.output) || 0,
          cache_read_input_tokens: Number(u.cacheRead) || 0,
          cache_creation_input_tokens: Number(u.cacheWrite) || 0,
        }],
      };
    }
    api.on("before_tool_call", async (event, ctx) => {
      remember(ctx);
      const tool = String(event.toolName || "");
      const session = String((ctx && ctx.sessionId) || event.runId || "");
      const args = toolArguments(tool, event.params);
      for (const p of Array.isArray(event.derivedPaths) ? event.derivedPaths : []) {
        if (typeof p === "string" && p && !args.includes(p) && args.length < 500) args.push(p.slice(0, 200000));
      }
      const answer = await ask({
        hook_event_name: "PreToolUse",
        session_id: session,
        tool_name: tool,
        steerplane_tool_alias: ALIASES[tool] || "",
        steerplane_arguments: args,
        steerplane_content_findings: contentFindings(event.params),
        tool_use_id: String(event.toolCallId || ""),
        cwd: folderOf(ctx),
      });
      if (answer.decision === "ask") {
        return { requireApproval: {
          title: `SteerPlane: approve ${tool}?`,
          description: String(answer.reason || "A SteerPlane policy asks a person to approve this call."),
          severity: "warning",
          timeoutMs: 120000,
        } };
      }
      if (answer.decision === "deny") return { block: true, blockReason: String(answer.reason || "SteerPlane: blocked") };
    });
    // Each model reply is saved (with its token counts) before its tool calls
    // run, so counting it here lets a spend limit stop the very next call.
    // This hook's context has the session key but not the session id.
    api.on("model_call_started", (event, ctx) => {
      remember(ctx || event);
    });
    for (const hook of ["before_prompt_build", "llm_input"]) {
      api.on(hook, (event, ctx) => { remember(ctx); });
    }
    api.on("before_message_write", (event, ctx) => {
      try {
        const m = event && event.message;
        if (!m || m.role !== "assistant" || !m.usage || !m.model) return;
        const session = sessionOf(ctx);
        if (!session) return;
        const id = m.responseId ? String(m.responseId) : `${session}:${m.timestamp || Date.now()}`;
        if (sent.has(id)) return;
        sent.add(id);
        perCall.add(session);
        ask(usageBody(session, `openclaw:${id}`, m.model, m.usage)).catch(() => {});
      } catch {}
    });
    api.on("llm_output", async (event, ctx) => {
      // The run's total, used only where no per-reply counts were seen.
      remember(ctx);
      try {
        const u = event && event.usage;
        const session = String((ctx && ctx.sessionId) || event.sessionId || "");
        if (!u || !event.model || perCall.has(session)) return;
        await ask(usageBody(session, `openclaw:${event.runId}`, event.model, u));
      } catch {}
    });
    api.on("before_agent_run", async (event, ctx) => {
      remember(ctx);
      const session = String((ctx && ctx.sessionId) || "");
      if (!session) return;
      const answer = await ask({ hook_event_name: "UserPromptSubmit", session_id: session });
      if (answer.decision && !answer.unreachable) {
        return { outcome: "block", reason: String(answer.reason || "SteerPlane: blocked") };
      }
    });
    api.on("session_end", async (event, ctx) => {
      try {
        const session = String((ctx && ctx.sessionId) || (event && event.sessionId) || "");
        if (session) await ask({ hook_event_name: "SessionEnd", session_id: session }, 1500);
      } catch {}
    });
  },
};
"""
)


def render_plugin(agent: str, url: str) -> str:
    source = OPENCODE_PLUGIN if agent == "opencode" else OPENCLAW_PLUGIN
    key_fn = _JS_KEY_FROM_ENV if agent == "opencode" else _JS_KEY_FROM_CONFIG
    return (
        source.replace("__KEY_FN__", key_fn)
        .replace("__URL__", json.dumps(url))
        .replace("__ALIASES__", json.dumps(TOOL_ALIASES[agent]))
        .replace("__FIELDS__", json.dumps(list(ARGUMENT_FIELDS)))
        .replace("__CREDENTIALS__", json.dumps(str(credentials_path())))
        .replace("__APPROVAL_WAIT__", str(APPROVAL_WAIT_SEC))
        .replace("__TOOL_TIMEOUT_MS__", str(_TOOL_TIMEOUT_SEC * 1000))
        .replace("__SCAN_RULES__", json.dumps(content_scan.js_rules()))
        .replace("__VERHOEFF_D__", json.dumps(content_scan.VERHOEFF_D))
        .replace("__VERHOEFF_P__", json.dumps(content_scan.VERHOEFF_P))
    )


def opencode_plugin_path(scope: str, project_dir: str | os.PathLike = ".") -> Path:
    if scope == "user":
        base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    else:
        base = Path(project_dir) / ".opencode"
    return base / "plugin" / "steerplane.js"


def install_opencode(
    scope: str = "user", project_dir: str | os.PathLike = ".", url: str | None = None
) -> Path:
    path = opencode_plugin_path(scope, project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_plugin("opencode", url or hook_url("opencode")), encoding="utf-8")
    return path


def openclaw_plugin_dir() -> Path:
    return steerplane_dir() / "openclaw-plugin"


def write_openclaw_plugin(url: str | None = None) -> Path:
    folder = openclaw_plugin_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(
        json.dumps(
            {
                "name": "steerplane-openclaw",
                "version": "1.0.0",
                "type": "module",
                "openclaw": {"extensions": ["./index.js"]},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (folder / "openclaw.plugin.json").write_text(
        json.dumps(
            {
                "id": "steerplane",
                "name": "SteerPlane",
                "activation": {"onStartup": True},
                "configSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"apiKey": {"type": "string"}},
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (folder / "index.js").write_text(
        render_plugin("openclaw", url or hook_url("openclaw")), encoding="utf-8"
    )
    return folder


def openclaw_commands(folder: Path, accept_capabilities: bool = True) -> list[list[str]]:
    """The OpenClaw commands that load the plugin and let it read token counts.

    Newer OpenClaw (2026.12) asks you to accept a plugin's capabilities and
    gates conversation hooks behind ``allowConversationAccess``; 2026.4 has
    neither, and refuses ``--force`` together with ``--link``.
    """
    if not accept_capabilities:
        return [
            ["plugins", "install", "--link", folder.as_posix()],
            ["plugins", "enable", "steerplane"],
        ]
    return [
        ["plugins", "install", "--link", folder.as_posix(), "--force", "--accept-capabilities"],
        ["plugins", "enable", "steerplane"],
        ["config", "set", "plugins.entries.steerplane.hooks.allowConversationAccess", "true"],
    ]


def _openclaw_accepts_capabilities(exe: str) -> bool:
    try:
        out = subprocess.run(
            [exe, "plugins", "install", "--help"],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return "--accept-capabilities" in (out.stdout + out.stderr)


def install_openclaw(url: str | None = None, run: bool = True, openclaw: str | None = None):
    """Write the plugin and, when ``openclaw`` is on the PATH, register it.

    Returns the plugin folder, the commands (run or still to run) and whether
    they were run.
    """
    folder = write_openclaw_plugin(url)
    exe = openclaw or shutil.which("openclaw")
    if not (run and exe):
        return folder, openclaw_commands(folder), False
    commands = openclaw_commands(folder, _openclaw_accepts_capabilities(exe))
    for args in commands:
        # Old OpenClaw takes minutes per command; never wait on a prompt.
        subprocess.run([exe, *args], check=True, stdin=subprocess.DEVNULL)
    return folder, commands, True


# ─── python -m steerplane.agent_hooks ────────────────────────────────────


# ─── any tool with Claude-Code-style hooks ───────────────────────────────

_GENERIC_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
_PRE_TOOL_EVENTS = ("PreToolUse", "preToolUse", "pre_tool_use", "BeforeTool", "pre_tool_call")
_PROMPT_EVENTS = ("UserPromptSubmit", "userPromptSubmitted", "BeforeAgent", "user_prompt_submit")
_END_EVENTS = ("SessionEnd", "sessionEnd", "session_end", "on_session_end")
_STOP_EVENTS = ("Stop", "stop", "AfterAgent", "agentStop", "PostToolUse", "postToolUse")


def generic_name(name: str | None) -> str:
    """The name a tool's runs show under, made safe for a URL ('my-agent')."""
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", (name or "").strip().lower()).strip("-.")[:40]
    return cleaned if _GENERIC_NAME.fullmatch(cleaned or "") else "agent"


def _first(event: dict, *names: str) -> str:
    """The first of these fields holding text. Tools name the same thing differently."""
    return next((v for n in names if isinstance(v := event.get(n), str) and v), "")


def generic_hook(
    stdin_text: str, name: str, url: str | None = None
) -> tuple[dict | None, int, str]:
    """One hook event from any tool that speaks the Claude Code hook format.

    Returns (JSON to print, exit code, message for stderr). A refused tool call
    is answered three ways at once, so every tool understands it: Claude Code's
    ``hookSpecificOutput``, the older ``{"decision": "block"}`` and exit code 2
    with the reason on stderr (Devin, Qwen Code and most others block on 2).
    Token counts are read from a Claude-format ``transcript_path`` when the
    tool gives one.
    """
    name = generic_name(name)
    url = url or hook_url(name)
    try:
        event = json.loads(stdin_text or "{}")
    except ValueError:
        event = None
    if not isinstance(event, dict):
        reason = "SteerPlane: the hook got an event it couldn't read."
        return _generic_block(reason), 2, reason
    kind = _first(event, "hook_event_name", "hookEventName", "event_type", "event")
    session = _first(event, "session_id", "sessionId", "conversation_id")
    cwd = _first(event, "cwd", "working_dir", "workspaceRoot", "workspace")
    cwd = cwd or os.getenv("CLAUDE_PROJECT_DIR") or ""
    items: list[dict] = []
    state: dict = {}
    transcript = event.get("transcript_path") or event.get("transcriptPath")
    if isinstance(transcript, str) and transcript:
        from . import claude_code

        state = _load_state(name, session or "default")
        offsets = dict(state.get("offsets") or {})
        path = Path(transcript).expanduser()
        if transcript not in offsets:
            # If it starts with a prompt, what the chat holds came before SteerPlane.
            offsets[transcript] = claude_code.file_end(path) if kind in _PROMPT_EVENTS else 0
            _save_state(name, session or "default", {**state, "offsets": dict(offsets)})
        items, offsets[transcript] = claude_code.read_new_usage(path, int(offsets[transcript] or 0))
        state = {**state, "offsets": offsets}

    def send(body: dict, timeout: float = _TIMEOUT_SEC) -> Verdict:
        if items:
            body["steerplane_usage"] = items
        verdict = ask_server(body, url, timeout=timeout)
        if verdict.reached and state:
            _save_state(name, session or "default", state)
        return verdict

    if kind in _PRE_TOOL_EVENTS or (not kind and _first(event, "tool_name", "toolName")):
        tool = _first(event, "tool_name", "toolName")
        tool_input = event.get("tool_input")
        if tool_input is None:
            tool_input = event.get("toolInput") or event.get("toolArgs") or event.get("args")
        if isinstance(tool_input, str):
            try:
                tool_input = json.loads(tool_input)
            except ValueError:
                tool_input = {"command": tool_input}
        verdict = send(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "tool_name": tool,
                "steerplane_tool_alias": _generic_alias(tool),
                "steerplane_arguments": extract_arguments(tool, tool_input),
                "steerplane_content_findings": content_scan.content_findings(tool_input),
                "cwd": cwd,
                "steerplane_can_ask": True,
                "steerplane_wait_sec": APPROVAL_WAIT_SEC,
            },
            timeout=_TOOL_TIMEOUT_SEC,
        )
        if verdict.decision is None:
            return {}, 0, ""
        if verdict.decision == "ask":
            return (
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": verdict.reason,
                    }
                },
                0,
                "",
            )
        return _generic_block(verdict.reason), 2, verdict.reason
    if kind in _PROMPT_EVENTS:
        verdict = send({"hook_event_name": "UserPromptSubmit", "session_id": session})
        if verdict.decision and not verdict.unreachable:
            return {"decision": "block", "reason": verdict.reason}, 2, verdict.reason
        return {}, 0, ""
    if kind in _END_EVENTS:
        send({"hook_event_name": "SessionEnd", "session_id": session}, timeout=_SHORT_TIMEOUT_SEC)
        return {}, 0, ""
    if kind in _STOP_EVENTS or items:
        send(
            {
                "hook_event_name": "Stop" if kind in ("Stop", "stop") else "PostToolUse",
                "session_id": session,
            }
        )
    return {}, 0, ""


def _generic_block(reason: str) -> dict:
    return {
        "decision": "block",
        "reason": reason,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }


_GENERIC_ALIASES = {
    **{k.lower(): v for k, v in TOOL_ALIASES["gemini-cli"].items()},
    **{k.lower(): v for k, v in TOOL_ALIASES["opencode"].items()},
    **{k.lower(): v for k, v in TOOL_ALIASES["openclaw"].items()},
    **{k.lower(): v for k, v in TOOL_ALIASES["hermes"].items()},
    "shell": "Bash",
    "execute_command": "Bash",
    "run_command": "Bash",
    "write_to_file": "Write",
    "replace_in_file": "Edit",
    "str_replace_editor": "Edit",
    # Droid, Augment, Kiro, OpenHands, Kimi Code
    "execute": "Bash",
    "launch-process": "Bash",
    "execute_bash": "Bash",
    "terminal": "Bash",
    "run_terminal_cmd": "Bash",
    "run_terminal_command": "Bash",
    "create": "Write",
    "save-file": "Write",
    "fs_write": "Write",
    "writefile": "Write",
    "applypatch": "Edit",
    "str-replace-editor": "Edit",
    "strreplacefile": "Edit",
    "file_editor": "Edit",
    "readfile": "Read",
    "fs_read": "Read",
    "fetchurl": "WebFetch",
    "web-fetch": "WebFetch",
}
_CLAUDE_TOOLS = (
    "Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "WebFetch",
    "WebSearch", "Agent", "Task", "TodoWrite", "NotebookEdit",
)  # fmt: skip


def _generic_alias(tool: str) -> str:
    if tool in _CLAUDE_TOOLS or tool.startswith("mcp__"):
        return tool
    return _GENERIC_ALIASES.get(tool.lower(), "")


def generic_command(name: str, url: str | None = None) -> str:
    """The hook command to give a tool: works without the steerplane CLI's extras."""
    url = url or hook_url(generic_name(name))
    return f'"{python_exe()}" {_module()} hook any --name {generic_name(name)} --url {url}'


# ─── Hermes Agent (a Python plugin) ──────────────────────────────────────

HERMES_PLUGIN = r'''"""SteerPlane for Hermes Agent. Written by `steerplane hermes install`; safe to delete.

Checks every tool call with the SteerPlane server before it runs (refuse it, or
hand it to Hermes' own approval prompt) and adds each model call's token counts
to the session's run. Only tool names, what a tool acts on (a command, path,
URL or pattern), session ids, model names and token counts leave the machine.
"""
import importlib.util
import json
import os
import urllib.error
import urllib.request

URL = __URL__
CREDENTIALS = __CREDENTIALS__
ALIASES = __ALIASES__
FIELDS = __FIELDS__
WAIT_SEC = __WAIT__
_HERE = os.path.dirname(os.path.abspath(__file__))

try:
    _spec = importlib.util.spec_from_file_location(
        "steerplane_hermes_content_scan", os.path.join(_HERE, "content_scan.py")
    )
    _scan = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_scan)
except Exception:  # the scan is extra; checks still run without it
    _scan = None


def _key():
    key = os.environ.get("STEERPLANE_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(CREDENTIALS, encoding="utf-8") as f:
            return str(json.load(f).get("api_key") or "").strip()
    except Exception:
        return ""


def _ask(body, timeout=8.0):
    """The server's answer: {"decision": "deny"|"ask"|None, "reason": ...}."""
    key = _key()
    if not key:
        return {"decision": "deny", "reason": "SteerPlane: no SteerPlane key. Run "
                "`steerplane hermes install --save-key` or set STEERPLANE_API_KEY.",
                "unreachable": True}
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": "steerplane-hermes-plugin"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            answer = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            answer = json.loads(exc.read().decode("utf-8", "replace") or "{}")
        except ValueError:
            answer = {}
        if answer.get("decision") not in ("deny", "ask"):
            return {"decision": "deny", "unreachable": True,
                    "reason": "SteerPlane: the server answered %s, so this waits." % exc.code}
    except Exception as exc:
        return {"decision": "deny", "unreachable": True,
                "reason": "SteerPlane: couldn't reach %s (%s), so this waits." % (URL, exc)}
    return answer if isinstance(answer, dict) else {}


def _arguments(tool, args):
    out = []
    if isinstance(args, dict):
        for field in FIELDS:
            value = args.get(field)
            if isinstance(value, str) and value and value[:200000] not in out:
                out.append(value[:200000])
        if not out and tool.startswith("mcp_"):
            out.append(json.dumps(args, default=str)[:500])
    return out[:8]


def _session(kwargs):
    return str(kwargs.get("session_id") or kwargs.get("task_id") or "")


def on_pre_tool_call(tool_name="", args=None, **kwargs):
    tool = str(tool_name or "")
    body = {
        "hook_event_name": "PreToolUse",
        "session_id": _session(kwargs),
        "tool_name": tool,
        "steerplane_tool_alias": ALIASES.get(tool, ""),
        "steerplane_arguments": _arguments(tool, args),
        "cwd": os.getcwd(),
        "tool_use_id": str(kwargs.get("tool_call_id") or ""),
        "steerplane_can_ask": True,
    }
    if _scan is not None:
        try:
            body["steerplane_content_findings"] = _scan.content_findings(args)
        except Exception:
            pass
    answer = _ask(body, timeout=WAIT_SEC + 15)
    decision = answer.get("decision")
    reason = str(answer.get("reason") or "SteerPlane: blocked")
    if decision == "ask":
        return {"action": "approve", "message": reason}
    if decision == "deny":
        return {"action": "block", "message": reason}
    return None


def on_post_api_request(usage=None, model=None, session_id="", api_request_id="", **kwargs):
    if not isinstance(usage, dict) or not model:
        return None
    item = {
        "message_id": "hermes:%s" % (api_request_id or kwargs.get("api_call_count") or ""),
        "model": str(kwargs.get("response_model") or model),
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read_input_tokens": int(usage.get("cache_read_tokens") or 0),
        "cache_creation_input_tokens": int(usage.get("cache_write_tokens") or 0),
    }
    _ask({"hook_event_name": "PostToolUse", "session_id": str(session_id or ""),
          "cwd": os.getcwd(), "steerplane_usage": [item]})
    return None


def on_session_end(session_id="", **kwargs):
    if session_id:
        _ask({"hook_event_name": "SessionEnd", "session_id": str(session_id)}, timeout=2.5)
    return None


def register(ctx):
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("post_api_request", on_post_api_request)
    ctx.register_hook("on_session_finalize", on_session_end)
'''


def hermes_home() -> Path:
    base = os.getenv("HERMES_HOME", "").strip()
    return Path(base) if base else Path.home() / ".hermes"


def hermes_plugin_dir() -> Path:
    return hermes_home() / "plugins" / "steerplane"


def render_hermes_plugin(url: str) -> str:
    return (
        HERMES_PLUGIN.replace("__URL__", json.dumps(url))
        .replace("__CREDENTIALS__", json.dumps(str(credentials_path())))
        .replace("__ALIASES__", json.dumps(TOOL_ALIASES["hermes"]))
        .replace("__FIELDS__", json.dumps(list(ARGUMENT_FIELDS)))
        .replace("__WAIT__", str(APPROVAL_WAIT_SEC))
    )


def write_hermes_plugin(url: str | None = None) -> Path:
    folder = hermes_plugin_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.yaml").write_text(
        "name: steerplane\n"
        'version: "1.0.0"\n'
        'description: "SteerPlane: checks tool calls before they run and counts tokens."\n'
        "author: SteerPlane\n"
        "hooks:\n  - pre_tool_call\n  - post_api_request\n  - on_session_finalize\n",
        encoding="utf-8",
    )
    (folder / "__init__.py").write_text(
        render_hermes_plugin(url or hook_url("hermes")), encoding="utf-8"
    )
    shutil.copyfile(Path(content_scan.__file__), folder / "content_scan.py")
    return folder


def install_hermes(url: str | None = None, run: bool = True, hermes: str | None = None):
    """Write the plugin and, when ``hermes`` is on the PATH, enable it.

    Returns the plugin folder, the command (run or still to run) and whether it ran.
    """
    folder = write_hermes_plugin(url)
    command = ["plugins", "enable", "steerplane"]
    exe = hermes or shutil.which("hermes")
    if not (run and exe):
        return folder, command, False
    # Hermes asks whether the plugin may replace built-in tools; it doesn't need
    # to, and a closed stdin answers no instead of waiting for a person.
    subprocess.run(
        [exe, *command],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )
    return folder, command, True


def uninstall_hermes(hermes: str | None = None) -> Path | None:
    folder = hermes_plugin_dir()
    exe = hermes or shutil.which("hermes")
    if exe:
        subprocess.run(
            [exe, "plugins", "disable", "steerplane"],
            capture_output=True,
            timeout=180,
            stdin=subprocess.DEVNULL,
        )
    if not folder.exists():
        return None
    shutil.rmtree(folder)
    return folder


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "hook" and args[1] == "any":
        url = args[args.index("--url") + 1] if "--url" in args[:-1] else None
        name = args[args.index("--name") + 1] if "--name" in args[:-1] else "agent"
        out, code, message = generic_hook(sys.stdin.read(), name, url=url)
        if out:
            sys.stdout.write(json.dumps(out))
            sys.stdout.flush()
        if message and code:
            sys.stderr.write(message + "\n")
        return code
    if len(args) >= 2 and args[0] == "hook" and args[1] in COMMAND_AGENTS:
        url = args[args.index("--url") + 1] if "--url" in args[:-1] else None
        out = run_hook(args[1], sys.stdin.read(), url=url)
        if out is not None:
            sys.stdout.write(json.dumps(out))
            sys.stdout.flush()
        return 0  # exit codes mean "block" to some agents; the JSON decides instead
    print(
        "usage: python -m steerplane.agent_hooks hook <codex|antigravity|gemini-cli|copilot|cursor>"
        " [--url URL]\n       python -m steerplane.agent_hooks hook any --name <tool> [--url URL]"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
