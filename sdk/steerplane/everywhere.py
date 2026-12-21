"""
One step for every agent on this machine.

``steerplane install`` finds the coding agents installed here (Claude Code,
Codex, Antigravity, Gemini CLI, Copilot CLI, OpenCode, OpenClaw, Hermes) and
adds SteerPlane to each one, the same way each agent's own ``install`` does.

``steerplane run -- <command>`` starts any program with its model address
pointed at the SteerPlane gateway: the standard OpenAI and Anthropic variables
are set for that program only, so a tool with no hooks at all (Aider, a Python
script, a LangChain or CrewAI app, n8n started from a shell) is checked too.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import agent_hooks

ALL_AGENTS = (
    "claude-code",
    "codex",
    "antigravity",
    "gemini-cli",
    "copilot",
    "cursor",
    "opencode",
    "openclaw",
    "hermes",
)


def _home() -> Path:
    return Path.home()


def _found_any(commands: tuple[str, ...], folders: tuple[Path, ...]) -> str:
    """Where the agent was found ('' when it wasn't)."""
    for command in commands:
        path = shutil.which(command)
        if path:
            return path
    for folder in folders:
        if folder.exists():
            return str(folder)
    return ""


DETECT: dict[str, Callable[[], str]] = {
    "claude-code": lambda: _found_any(("claude",), (_home() / ".claude",)),
    "codex": lambda: _found_any(("codex",), (Path(os.getenv("CODEX_HOME") or _home() / ".codex"),)),
    "antigravity": lambda: _found_any(("agy", "antigravity"), (_home() / ".gemini" / "config",)),
    "gemini-cli": lambda: _found_any(("gemini",), ()),
    "copilot": lambda: _found_any(("copilot",), ()),
    "cursor": lambda: _found_any(("cursor",), (_home() / ".cursor",)),
    "opencode": lambda: _found_any(("opencode",), (_home() / ".config" / "opencode",)),
    "openclaw": lambda: _found_any(("openclaw",), (_home() / ".openclaw",)),
    "hermes": lambda: _found_any(("hermes",), (agent_hooks.hermes_home(),)),
}


@dataclass
class Result:
    agent: str
    found: str
    done: bool
    where: str = ""
    note: str = ""


def detect() -> dict[str, str]:
    """Each known agent and where it was found ('' when not installed)."""
    out = {}
    for agent in ALL_AGENTS:
        try:
            out[agent] = DETECT[agent]()
        except Exception:  # pragma: no cover - a broken PATH entry must not stop the rest
            out[agent] = ""
    return out


def install_one(agent: str, url: str | None = None, key: str | None = None) -> tuple[str, str]:
    """Add SteerPlane to one agent (user scope). Returns (where, note).

    ``key`` is stored in Claude Code's user settings (it reads no other place);
    the other agents read ~/.steerplane/credentials.json.
    """
    if agent == "claude-code":
        from . import claude_code

        path = claude_code.install("user", url=url, key=key)
        return str(path), "restart Claude Code"
    hook = url or agent_hooks.hook_url(agent)
    if agent == "opencode":
        return str(agent_hooks.install_opencode("user", url=hook)), "restart OpenCode"
    if agent == "openclaw":
        folder, commands, ran = agent_hooks.install_openclaw(url=hook)
        if ran:
            return str(folder), "restart OpenClaw"
        return str(folder), "run: " + " && ".join("openclaw " + " ".join(c) for c in commands)
    if agent == "hermes":
        folder, command, ran = agent_hooks.install_hermes(url=hook)
        if ran:
            return str(folder), "restart Hermes (and its gateway, if it runs)"
        return str(folder), "run: hermes " + " ".join(command)
    path = agent_hooks.install_command_agent(agent, "user", url=hook)
    note = "open Codex and trust the new hooks in /hooks" if agent == "codex" else "restart it"
    return str(path), note


def install_all(
    only: list[str] | None = None,
    url_base: str | None = None,
    dry_run: bool = False,
    key: str | None = None,
) -> list[Result]:
    """Add SteerPlane to every agent found (or to ``only``)."""
    found = detect()
    wanted = [a for a in ALL_AGENTS if not only or a in only]
    results = []
    for agent in wanted:
        where_found = found.get(agent, "")
        if not where_found and not only:
            results.append(Result(agent, "", False, note="not installed"))
            continue
        if dry_run:
            results.append(Result(agent, where_found, False, note="would install"))
            continue
        url = f"{url_base.rstrip('/')}/hooks/{agent}" if url_base else None
        try:
            where, note = install_one(agent, url=url, key=key)
            results.append(Result(agent, where_found, True, where, note))
        except Exception as exc:  # one agent's broken config must not stop the rest
            results.append(Result(agent, where_found, False, note=f"failed: {exc}"))
    return results


# ─── any program, through the gateway ────────────────────────────────────


def api_base() -> str:
    return (os.getenv("STEERPLANE_API_URL", "").strip().rstrip("/")) or agent_hooks.DEFAULT_SERVER


def gateway_env(name: str, key: str, base: str | None = None) -> dict[str, str]:
    """The variables that point OpenAI- and Anthropic-style clients at SteerPlane.

    The agent's name goes in the address, so its runs show under that name.
    The provider key stays on the SteerPlane server (added once in the
    dashboard); the program only ever holds the SteerPlane key.
    """
    base = (base or api_base()).rstrip("/")
    agent = agent_hooks.generic_name(name)
    openai = f"{base}/gateway/agents/{agent}/v1"
    anthropic = f"{base}/gateway/agents/{agent}"
    return {
        # OpenAI SDKs (Python, Node), LangChain, CrewAI, LiteLLM, Aider, Goose ...
        "OPENAI_BASE_URL": openai,
        "OPENAI_API_BASE": openai,
        "OPENAI_API_KEY": key,
        # Anthropic SDKs and Claude Code with an API key
        "ANTHROPIC_BASE_URL": anthropic,
        "ANTHROPIC_API_KEY": key,
        # tools that read the OpenRouter-style names
        "OPENROUTER_BASE_URL": openai,
        "OPENROUTER_API_KEY": key,
        "STEERPLANE_AGENT_NAME": agent,
    }


def run(command: list[str], name: str | None = None, base: str | None = None) -> int:
    """Start ``command`` with its model calls going through SteerPlane."""
    if not command:
        raise ValueError("give the program to start after --, e.g. steerplane run -- aider")
    key = agent_hooks.load_key()
    if not key:
        raise ValueError(
            "no SteerPlane key. Set STEERPLANE_API_KEY, or save it once with "
            "`steerplane install --save-key`."
        )
    agent = name or Path(command[0]).stem
    env = {**os.environ, **gateway_env(agent, key, base)}
    exe = shutil.which(command[0]) or command[0]
    try:
        return subprocess.call([exe, *command[1:]], env=env)
    except KeyboardInterrupt:
        return 130


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - thin wrapper
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["run"]:
        rest = args[1:]
        name = None
        if "--name" in rest[:-1]:
            i = rest.index("--name")
            name = rest[i + 1]
            rest = rest[:i] + rest[i + 2 :]
        if rest[:1] == ["--"]:
            rest = rest[1:]
        return run(rest, name=name)
    print("usage: python -m steerplane.everywhere run [--name NAME] -- <command> [args...]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
