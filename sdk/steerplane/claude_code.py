"""
Claude Code hooks for SteerPlane.

Two commands, both also available as ``python -m steerplane.claude_code``:

``steerplane claude-code install``
    Adds SteerPlane's hooks to a Claude Code settings file (a backup of the file
    is kept). PreToolUse goes to the SteerPlane server as an http hook, so every
    tool call is checked before it runs. The other events run the command below.

``steerplane claude-code hook``
    Run by Claude Code on UserPromptSubmit, PostToolUse, Stop, SubagentStop and
    SessionEnd. It reads the hook event from stdin, reads the token usage of the
    model calls written to the session transcript since the last event, and sends
    both to the server. The server prices the usage, adds it to the session's run,
    applies the key's spend and token limits and ends the run on SessionEnd.

Each model call is sent once (the server also de-duplicates by message id). Only
token counts, model names and message ids leave the machine: never prompts,
replies, file contents or tool output.

Settings: ``STEERPLANE_API_KEY`` (required, starts with ``sk_sp_``), and the
server: ``STEERPLANE_HOOK_URL`` (the full hook URL), or ``STEERPLANE_API_URL`` (your
own SteerPlane API, ``/hooks/claude-code`` is added), or neither for SteerPlane
Cloud. ``install`` writes the URL into the hooks it adds.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .utils import resolve_localhost

DEFAULT_HOOK_URL = "https://cloud-api.steerplane.com/hooks/claude-code"
HOOK_COMMAND = "steerplane claude-code hook"


def pinned_command() -> str:
    """The hook command for this machine: this exact Python and this SteerPlane.

    A plain ``steerplane`` can find an older copy first on the PATH Claude Code's
    hook shell uses. Forward slashes work in every shell Claude Code runs hooks in.
    """
    exe = Path(sys.executable).resolve().as_posix()
    return f'"{exe}" -m steerplane.claude_code hook'


COMMAND_EVENTS = ("UserPromptSubmit", "PostToolUse", "Stop", "SubagentStop", "SessionEnd")
_MAX_ITEMS_PER_CALL = 500
_MAX_READ_BYTES = 64 * 1024 * 1024
_TIMEOUT_SEC = 8


def hook_url() -> str:
    url = os.getenv("STEERPLANE_HOOK_URL", "").strip()
    if url:
        return url
    api = os.getenv("STEERPLANE_API_URL", "").strip().rstrip("/")
    return f"{api}/hooks/claude-code" if api else DEFAULT_HOOK_URL


def state_dir() -> Path:
    base = os.getenv("STEERPLANE_HOME", "").strip()
    return (Path(base) if base else Path.home() / ".steerplane") / "claude-code"


# ─── transcript reading ──────────────────────────────────────────────────


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def usage_from_line(line: str) -> dict | None:
    """The usage of one assistant message in a transcript line, or None."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict) or entry.get("type") != "assistant":
        return None
    message = entry.get("message")
    if not isinstance(message, dict):
        return None
    usage, message_id, model = message.get("usage"), message.get("id"), message.get("model")
    if not (isinstance(usage, dict) and isinstance(message_id, str) and isinstance(model, str)):
        return None
    if model.startswith("<"):  # "<synthetic>" messages are not model calls
        return None
    creation = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    server_tools = (
        usage.get("server_tool_use") if isinstance(usage.get("server_tool_use"), dict) else {}
    )
    item = {
        "message_id": message_id,
        "model": model,
        "input_tokens": _int(usage.get("input_tokens")),
        "output_tokens": _int(usage.get("output_tokens")),
        "cache_read_input_tokens": _int(usage.get("cache_read_input_tokens")),
        "cache_creation_input_tokens": _int(usage.get("cache_creation_input_tokens")),
        "cache_creation_5m_tokens": _int(creation.get("ephemeral_5m_input_tokens")),
        "cache_creation_1h_tokens": _int(creation.get("ephemeral_1h_input_tokens")),
        "web_search_requests": _int(server_tools.get("web_search_requests")),
    }
    speed = usage.get("speed")
    if speed in ("fast", "standard"):
        item["speed"] = speed
    return item


def read_new_usage(path: Path, offset: int) -> tuple[list[dict], int]:
    """Usage of messages written after ``offset``; returns the items and the new offset.

    Only whole lines are read, so a line Claude Code is still writing waits for
    the next event. A message written as several lines (one per content block)
    is sent once, with its largest counts.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return [], offset
    if size < offset:  # the file was replaced: start over, the server de-duplicates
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
    by_id: dict[str, dict] = {}
    for raw in chunk.splitlines():
        line = raw.decode("utf-8", errors="replace").strip()
        if not line or '"assistant"' not in line:
            continue
        item = usage_from_line(line)
        if item is None:
            continue
        seen = by_id.get(item["message_id"])
        if seen is None:
            by_id[item["message_id"]] = item
        else:
            for key, value in item.items():
                if isinstance(value, int) and value > seen.get(key, 0):
                    seen[key] = value
    return list(by_id.values()), offset + len(chunk)


# ─── state per session ───────────────────────────────────────────────────


def _safe_name(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum() or ch in "-_")[:80] or "default"


def _state_path(session_id: str) -> Path:
    return state_dir() / f"{_safe_name(session_id)}.json"


def _load_state(session_id: str) -> dict:
    try:
        data = json.loads(_state_path(session_id).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(session_id: str, state: dict) -> None:
    path = _state_path(session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _cleanup_old_state(max_age_sec: int = 14 * 24 * 3600) -> None:
    try:
        cutoff = time.time() - max_age_sec
        for path in state_dir().glob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
    except OSError:
        pass


def _gateway_counts_usage() -> bool:
    """Model calls already sent through the SteerPlane gateway are counted there."""
    return "steerplane" in os.getenv("ANTHROPIC_BASE_URL", "").lower()


def collect_usage(event: dict) -> tuple[list[dict], dict]:
    """Usage to send for this event and the state to save once the server has it."""
    session_id = str(event.get("session_id") or "default")
    state = _load_state(session_id)
    offsets = dict(state.get("offsets") or {})
    items: list[dict] = []
    if not _gateway_counts_usage():
        for field in ("transcript_path", "agent_transcript_path"):
            value = event.get(field)
            if not isinstance(value, str) or not value:
                continue
            path = Path(value).expanduser()
            found, offsets[value] = read_new_usage(path, int(offsets.get(value) or 0))
            items.extend(found)
    return items, {**state, "offsets": offsets}


# ─── sending ─────────────────────────────────────────────────────────────


def post_event(body: dict, key: str, url: str | None = None) -> dict:
    """Send one event; returns the server's answer. Raises on any failure."""
    request = urllib.request.Request(
        resolve_localhost(url or hook_url())[0],
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": "steerplane-claude-code-hook",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SEC) as response:
        text = response.read().decode("utf-8", errors="replace")
    answer = json.loads(text or "{}")
    return answer if isinstance(answer, dict) else {}


def _block(reason: str) -> dict:
    return {"decision": "block", "reason": f"SteerPlane: {reason}"}


def run_hook(stdin_text: str, fail_closed: bool = False, url: str | None = None) -> dict:
    """Handle one hook event and return what to print for Claude Code.

    If the server can't be reached, the event goes on and its usage is kept to
    be sent with the next one, unless ``fail_closed`` is set: then a new prompt
    is refused until the server answers. ``url`` is the hook URL ``install``
    wrote into the settings; without it the environment decides.
    """
    target = url or hook_url()
    try:
        event = json.loads(stdin_text or "{}")
    except ValueError:
        return {}
    if not isinstance(event, dict):
        return {}
    name = event.get("hook_event_name")
    key = os.getenv("STEERPLANE_API_KEY", "").strip()
    if not key.startswith("sk_sp_"):
        if name == "UserPromptSubmit":
            return _block(
                "STEERPLANE_API_KEY isn't set to a SteerPlane key (it starts with sk_sp_), "
                "so this session's limits can't be checked."
            )
        return {}

    items, state = collect_usage(event)
    body = {
        key_: event[key_]
        for key_ in ("session_id", "hook_event_name", "cwd", "reason", "agent_id", "agent_type")
        if isinstance(event.get(key_), str)
    }
    batches = [
        items[i : i + _MAX_ITEMS_PER_CALL] for i in range(0, len(items), _MAX_ITEMS_PER_CALL)
    ]
    answer: dict = {}
    try:
        for index, batch in enumerate(batches or [[]]):
            if batch:
                body["steerplane_usage"] = batch
            else:
                body.pop("steerplane_usage", None)
            last = index == len(batches or [[]]) - 1
            # Only the last batch carries the event, so SessionEnd ends the run after all usage.
            send = body if last else {**body, "hook_event_name": "PostToolUse"}
            answer = post_event(send, key, target)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"SteerPlane: couldn't reach {target}: {exc}", file=sys.stderr)
        if fail_closed and name == "UserPromptSubmit":
            return _block("the SteerPlane server couldn't be reached, so this prompt waits.")
        return {}
    _save_state(str(event.get("session_id") or "default"), state)
    if name == "SessionEnd":
        # The read position stays: a resumed session must not send old usage again.
        _cleanup_old_state()
    if name == "UserPromptSubmit" and answer.get("decision") == "block":
        return {"decision": "block", "reason": str(answer.get("reason") or "SteerPlane: blocked")}
    return {}


def safe_run_hook(stdin_text: str, fail_closed: bool = False, url: str | None = None) -> dict:
    """``run_hook`` that never raises: an unexpected error is reported, not a crash."""
    try:
        return run_hook(stdin_text, fail_closed=fail_closed, url=url)
    except Exception as exc:  # pragma: no cover - last line of defence
        print(f"SteerPlane hook error: {exc!r}", file=sys.stderr)
        if fail_closed:
            try:
                if json.loads(stdin_text or "{}").get("hook_event_name") == "UserPromptSubmit":
                    return _block("the SteerPlane hook failed, so this prompt waits.")
            except (ValueError, AttributeError):
                pass
        return {}


# ─── install ─────────────────────────────────────────────────────────────


def settings_path(scope: str, project_dir: str | os.PathLike = ".") -> Path:
    if scope == "user":
        return Path.home() / ".claude" / "settings.json"
    name = "settings.local.json" if scope == "local" else "settings.json"
    return Path(project_dir) / ".claude" / name


def _is_ours(hook: Any) -> bool:
    if not isinstance(hook, dict):
        return False
    text = f"{hook.get('url', '')} {hook.get('command', '')}".lower()
    return "steerplane" in text


def hooks_block(url: str | None = None, command: str | None = None) -> dict:
    """SteerPlane's hooks, in Claude Code's settings format.

    The URL is written into both the http hook and the command, so the hooks
    keep talking to the same server whatever environment Claude Code starts in.
    """
    url = url or hook_url()
    command = command or pinned_command()
    blocks: dict[str, list] = {
        "PreToolUse": [
            {
                "matcher": "*",
                "hooks": [
                    {
                        "type": "http",
                        "url": url,
                        "headers": {"Authorization": "Bearer $STEERPLANE_API_KEY"},
                        "allowedEnvVars": ["STEERPLANE_API_KEY"],
                        "timeout": 10,
                        "onFailure": "block",
                    }
                ],
            }
        ]
    }
    for event in COMMAND_EVENTS:
        full = f"{command} --url {url}"
        entry: dict[str, Any] = {"hooks": [{"type": "command", "command": full, "timeout": 15}]}
        if event == "PostToolUse":
            entry["matcher"] = "*"
        blocks[event] = [entry]
    return blocks


def merge_hooks(settings: dict, block: dict) -> dict:
    """``settings`` with SteerPlane's hooks replaced by ``block``; other hooks kept."""
    merged = dict(settings)
    hooks = dict(merged.get("hooks") or {})
    for event, entries in list(hooks.items()):
        if not isinstance(entries, list):
            continue
        kept = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                others = [h for h in entry["hooks"] if not _is_ours(h)]
                if others or len(others) == len(entry["hooks"]):
                    kept.append({**entry, "hooks": others})
            else:
                kept.append(entry)
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event)
    for event, entries in block.items():
        hooks[event] = list(hooks.get(event) or []) + entries
    merged["hooks"] = hooks
    return merged


def install(
    scope: str = "local",
    project_dir: str | os.PathLike = ".",
    url: str | None = None,
    command: str | None = None,
    key: str | None = None,
) -> Path:
    """Write SteerPlane's hooks into a settings file, keeping a ``.bak`` copy.

    ``key`` also stores the SteerPlane key in the file's ``env``, so Claude Code
    has it however it is started. Never in the shared project file, which goes
    into git.
    """
    if key is not None:
        if not key.startswith("sk_sp_"):
            raise ValueError("that isn't a SteerPlane key: it should start with sk_sp_")
        if scope == "project":
            raise ValueError(
                "a key is never written into the shared .claude/settings.json; "
                "use --scope local or --scope user"
            )
    path = settings_path(scope, project_dir)
    settings: dict = {}
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if text.strip():
            loaded = json.loads(text)  # a broken file is left alone: the error says why
            if not isinstance(loaded, dict):
                raise ValueError(f"{path} doesn't hold a JSON object")
            settings = loaded
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    path.parent.mkdir(parents=True, exist_ok=True)
    if command is None:
        # A shared project file can't name this machine's Python.
        command = HOOK_COMMAND if scope == "project" else pinned_command()
    merged = merge_hooks(settings, hooks_block(url, command))
    if key is not None:
        env = merged.get("env") if isinstance(merged.get("env"), dict) else {}
        merged["env"] = {**env, "STEERPLANE_API_KEY": key}
    path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    return path


def uninstall(scope: str = "local", project_dir: str | os.PathLike = ".") -> Path | None:
    path = settings_path(scope, project_dir)
    if not path.exists():
        return None
    settings = json.loads(path.read_text(encoding="utf-8") or "{}")
    shutil.copyfile(path, path.with_name(path.name + ".bak"))
    merged = merge_hooks(settings, {})
    if not merged.get("hooks"):
        merged.pop("hooks", None)
    env = merged.get("env")
    if isinstance(env, dict) and "STEERPLANE_API_KEY" in env:
        env = {k: v for k, v in env.items() if k != "STEERPLANE_API_KEY"}
        if env:
            merged["env"] = env
        else:
            merged.pop("env")
    path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    return path


# ─── python -m steerplane.claude_code ────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["hook"]:
        url = args[args.index("--url") + 1] if "--url" in args[:-1] else None
        fail_closed = "--fail-closed" in args
        out = safe_run_hook(sys.stdin.read(), fail_closed=fail_closed, url=url)
        if out:
            sys.stdout.write(json.dumps(out))
        return 0  # exit code 2 would make Claude Code block; the JSON decides instead
    if args[:1] == ["install"]:
        scope = args[args.index("--scope") + 1] if "--scope" in args else "local"
        print(f"SteerPlane hooks written to {install(scope)}")
        return 0
    print("usage: python -m steerplane.claude_code hook | install [--scope local|project|user]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
