"""
SteerPlane CLI — Command-line interface for SteerPlane.

Install:  pip install steerplane[cli]
Usage:    steerplane --help

Commands:
    status          Check if the API server is healthy
    runs list       List recent agent runs
    runs inspect    View full detail for a run
    runs kill       Force-terminate a live run
    keys create     Generate a new API key
    keys list       List all API keys
    logs            Stream live telemetry (polling)
    claude-code install    Add SteerPlane's hooks to Claude Code
    claude-code uninstall  Remove them again
    claude-code hook       Run by Claude Code itself on each event
    codex | antigravity | gemini-cli | copilot | cursor | opencode | openclaw | hermes install
                           Add SteerPlane's checks to another coding agent
    install         Find every coding agent on this machine and add SteerPlane to each
    hook --name X   Hook command for any tool with Claude-Code-style hooks
    run -- <cmd>    Start any program with its model calls going through SteerPlane
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

try:
    import click
except ImportError:
    if sys.argv[1:2] == ["claude-code"]:
        # Claude Code runs the hook on every event: it must work without click.
        from .claude_code import main as _claude_code_main

        sys.exit(_claude_code_main(sys.argv[2:]))
    if sys.argv[1:2] in (
        ["codex"],
        ["antigravity"],
        ["gemini-cli"],
        ["copilot"],
        ["cursor"],
    ) and sys.argv[2:3] == ["hook"]:
        from .agent_hooks import main as _agent_hooks_main

        sys.exit(_agent_hooks_main(["hook", sys.argv[1], *sys.argv[3:]]))
    if sys.argv[1:2] == ["hook"]:
        from .agent_hooks import main as _agent_hooks_main

        sys.exit(_agent_hooks_main(["hook", "any", *sys.argv[2:]]))
    if sys.argv[1:2] == ["run"]:
        from .everywhere import main as _everywhere_main

        sys.exit(_everywhere_main(sys.argv[1:]))
    print("SteerPlane CLI requires 'click'. Install with:\n  pip install steerplane[cli]")
    sys.exit(1)

import requests

from . import __version__
from .utils import resolve_localhost


def _api_url() -> str:
    return os.getenv("STEERPLANE_API_URL", "http://localhost:8000").rstrip("/")


def _admin_token() -> str:
    return os.getenv("STEERPLANE_ADMIN_TOKEN", "")


def _headers() -> dict:
    h = {"Content-Type": "application/json"}
    token = _admin_token()
    if token:
        h["X-SteerPlane-Admin-Token"] = token
    return h


def _get(path: str, params: dict | None = None) -> dict:
    url = f"{resolve_localhost(_api_url())[0]}{path}"
    try:
        resp = requests.get(url, headers=_headers(), params=params, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        click.echo(click.style(f"[X] Cannot connect to {_api_url()}", fg="red"))
        sys.exit(1)
    except requests.HTTPError as e:
        click.echo(click.style(f"[X] HTTP {e.response.status_code}: {e.response.text}", fg="red"))
        sys.exit(1)


def _post(path: str, data: dict | None = None) -> dict:
    url = f"{resolve_localhost(_api_url())[0]}{path}"
    try:
        resp = requests.post(url, headers=_headers(), json=data or {}, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        click.echo(click.style(f"[X] Cannot connect to {_api_url()}", fg="red"))
        sys.exit(1)
    except requests.HTTPError as e:
        click.echo(click.style(f"[X] HTTP {e.response.status_code}: {e.response.text}", fg="red"))
        sys.exit(1)


def _delete(path: str) -> dict:
    url = f"{resolve_localhost(_api_url())[0]}{path}"
    try:
        resp = requests.delete(url, headers=_headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        click.echo(click.style(f"[X] Cannot connect to {_api_url()}", fg="red"))
        sys.exit(1)
    except requests.HTTPError as e:
        click.echo(click.style(f"[X] HTTP {e.response.status_code}: {e.response.text}", fg="red"))
        sys.exit(1)


# ─── Root Group ──────────────────────────────────────────────────────────


@click.group()
@click.version_option(__version__, prog_name="steerplane")
def cli():
    """SteerPlane: The Safety Layer for the AGI Era."""
    pass


# ─── status ──────────────────────────────────────────────────────────────


@cli.command()
def status():
    """Check if the SteerPlane API server is healthy."""
    data = _get("/health")
    click.echo(click.style("[OK] SteerPlane API is healthy", fg="green"))
    click.echo(f"  Service:  {data.get('service', '?')}")
    click.echo(f"  Version:  {data.get('version', '?')}")
    click.echo(f"  API URL:  {_api_url()}")


# ─── runs ────────────────────────────────────────────────────────────────


@cli.group()
def runs():
    """Manage agent runs."""
    pass


@runs.command("list")
@click.option("--limit", "-n", default=20, help="Number of runs to show")
@click.option("--status", "-s", "run_status", default=None, help="Filter by status")
def runs_list(limit, run_status):
    """List recent agent runs."""
    params = {"limit": limit}
    if run_status:
        params["status"] = run_status

    data = _get("/runs", params)
    runs_data = data if isinstance(data, list) else data.get("runs", [])

    if not runs_data:
        click.echo(click.style("No runs found.", fg="yellow"))
        return

    # Header
    click.echo(
        f"{'ID':<36}  {'Agent':<20}  {'Status':<12}  {'Cost':>8}  {'Steps':>6}  {'Started':<20}"
    )
    click.echo("-" * 110)

    for run in runs_data[:limit]:
        run_id = str(run.get("id", run.get("run_id", "?")))[:36]
        agent = (run.get("agent_id", run.get("agent_name", "?")) or "?")[:20]
        status = run.get("status", "?")
        cost = run.get("total_cost_usd", run.get("cost_usd", 0)) or 0
        steps = run.get("step_count", run.get("steps", 0)) or 0
        started = run.get("started_at", run.get("created_at", "?"))

        status_color = {
            "running": "cyan",
            "completed": "green",
            "terminated": "red",
            "paused": "yellow",
        }.get(status, "white")

        click.echo(
            f"{run_id:<36}  {agent:<20}  "
            f"{click.style(status, fg=status_color):<21}  "
            f"${cost:>7.4f}  {steps:>5}   {str(started)[:20]}"
        )


@runs.command("inspect")
@click.argument("run_id")
def runs_inspect(run_id):
    """View full detail for a specific run."""
    data = _get(f"/runs/{run_id}")

    click.echo(click.style(f"\n=== Run: {run_id} ===", fg="cyan", bold=True))
    click.echo(f"  Agent:       {data.get('agent_id', '?')}")
    click.echo(f"  Status:      {data.get('status', '?')}")
    click.echo(f"  Cost:        ${data.get('total_cost_usd', 0):.6f}")
    click.echo(f"  Steps:       {data.get('step_count', 0)}")
    click.echo(f"  Started:     {data.get('started_at', '?')}")
    click.echo(f"  Ended:       {data.get('ended_at', 'still running')}")

    if data.get("termination_reason"):
        click.echo(click.style(f"  Terminated:  {data['termination_reason']}", fg="red"))

    steps = data.get("steps", [])
    if steps:
        click.echo(f"\n  {'#':<4}  {'Action':<30}  {'Cost':>8}  {'Tokens':>7}  {'Latency':>8}")
        click.echo("  " + "-" * 75)
        for i, step in enumerate(steps, 1):
            action = (step.get("action", step.get("action_name", "?")) or "?")[:30]
            cost = step.get("cost_usd", 0) or 0
            tokens = step.get("total_tokens", step.get("tokens", 0)) or 0
            latency = step.get("latency_ms", 0) or 0
            click.echo(f"  {i:<4}  {action:<30}  ${cost:>7.4f}  {tokens:>6}  {latency:>6.0f}ms")


@runs.command("kill")
@click.argument("run_id")
@click.option("--reason", "-r", default="Killed via CLI", help="Termination reason")
@click.confirmation_option(prompt="Are you sure you want to kill this run?")
def runs_kill(run_id, reason):
    """Terminate a live run. A connected SDK run stops at its next logged step."""
    _post("/runs/end", {"run_id": run_id, "status": "terminated", "error": reason})
    click.echo(click.style(f"[OK] Run {run_id} terminated", fg="green"))


# ─── keys ────────────────────────────────────────────────────────────────


@cli.group()
def keys():
    """Manage API keys."""
    pass


@keys.command("list")
def keys_list():
    """List all API keys."""
    data = _get("/api-keys/")
    keys_data = data if isinstance(data, list) else data.get("keys", [])

    if not keys_data:
        click.echo(click.style("No API keys found.", fg="yellow"))
        return

    click.echo(
        f"{'Name':<25}  {'Key Prefix':<20}  {'Active':<8}  {'Requests':>10}  {'Monthly Cost':>12}"
    )
    click.echo("-" * 85)

    for key in keys_data:
        name = (key.get("name", "?") or "?")[:25]
        prefix = (key.get("key_prefix", key.get("key", "?")) or "?")[:20]
        active = "[OK]" if key.get("is_active", True) else "[X]"
        requests_count = key.get("total_requests", 0) or 0
        monthly_cost = key.get("monthly_cost_usd", 0) or 0
        active_color = "green" if key.get("is_active", True) else "red"

        click.echo(
            f"{name:<25}  {prefix:<20}  "
            f"{click.style(active, fg=active_color):<17}  "
            f"{requests_count:>9}  ${monthly_cost:>10.4f}"
        )


@keys.command("create")
@click.option("--name", "-n", required=True, help="Key name/label")
@click.option("--max-cost", type=float, default=None, help="Monthly cost limit (USD)")
@click.option("--max-rpm", type=int, default=None, help="Max requests per minute")
def keys_create(name, max_cost, max_rpm):
    """Generate a new API key."""
    payload = {"name": name}
    if max_cost is not None:
        payload["max_cost_monthly"] = max_cost
    if max_rpm is not None:
        payload["rate_limit_rpm"] = max_rpm

    data = _post("/api-keys/", payload)

    click.echo(click.style("\n[OK] API Key Created", fg="green", bold=True))
    click.echo(f"  Name:    {name}")
    if "key" in data:
        click.echo(click.style(f"  Key:     {data['key']}", fg="yellow", bold=True))
        click.echo(
            click.style(
                "  [!] Save this key now — it cannot be retrieved again.",
                fg="red",
            )
        )
    click.echo(f"  ID:      {data.get('id', '?')}")


@keys.command("revoke")
@click.argument("key_id")
@click.confirmation_option(prompt="Are you sure you want to revoke this key?")
def keys_revoke(key_id):
    """Revoke (deactivate) an API key."""
    _delete(f"/api-keys/{key_id}")
    click.echo(click.style(f"[OK] API key {key_id} revoked", fg="green"))


# ─── logs ────────────────────────────────────────────────────────────────


@cli.command()
@click.option("--tail", "-f", is_flag=True, help="Continuously poll for new events")
@click.option("--interval", default=2, help="Poll interval in seconds (with --tail)")
def logs(tail, interval):
    """Stream live telemetry events."""
    seen_ids = set()

    def fetch_and_display():
        data = _get("/runs", {"limit": 5, "status": "running"})
        runs_data = data if isinstance(data, list) else data.get("runs", [])

        for run in runs_data:
            run_id = run.get("id", run.get("run_id"))
            if not run_id:
                continue

            agent = run.get("agent_id", run.get("agent_name", "?"))
            cost = run.get("total_cost_usd", 0) or 0
            steps = run.get("step_count", 0) or 0
            status = run.get("status", "?")

            event_key = f"{run_id}:{steps}"
            if event_key not in seen_ids:
                seen_ids.add(event_key)
                ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
                status_color = {"running": "cyan", "terminated": "red"}.get(status, "white")
                click.echo(
                    f"[{ts}] "
                    f"{click.style(agent, fg='white', bold=True)} "
                    f"steps={steps} cost=${cost:.4f} "
                    f"{click.style(status, fg=status_color)}"
                )

    try:
        fetch_and_display()
        if tail:
            click.echo(click.style(f"Polling every {interval}s... (Ctrl+C to stop)", fg="yellow"))
            while True:
                time.sleep(interval)
                fetch_and_display()
    except KeyboardInterrupt:
        click.echo("\nStopped.")


# ─── claude-code ─────────────────────────────────────────────────────────


@cli.group("claude-code")
def claude_code_group():
    """Check Claude Code sessions with SteerPlane: rules, spend and token limits."""


@claude_code_group.command("install")
@click.option(
    "--scope",
    type=click.Choice(["local", "project", "user", "managed"]),
    default="local",
    show_default=True,
    help="local = .claude/settings.local.json (just you, this project); "
    "project = .claude/settings.json (shared); user = ~/.claude/settings.json (every project); "
    "managed = a system folder only an administrator can change, so an agent running as you can't "
    "remove the hooks (every project, every user of this computer).",
)
@click.option("--url", default=None, help="Hook URL, if you run your own SteerPlane server.")
@click.option(
    "--save-key",
    is_flag=True,
    help="Also store STEERPLANE_API_KEY (from this shell) in the settings file's env, "
    "so Claude Code has it however it starts. Not allowed with --scope project.",
)
def claude_code_install(scope, url, save_key):
    """Add SteerPlane's hooks to a Claude Code settings file (a .bak copy is kept)."""
    from . import claude_code

    shell_key = os.getenv("STEERPLANE_API_KEY", "").strip()
    if save_key and not shell_key:
        click.echo(
            click.style("[X] --save-key needs STEERPLANE_API_KEY set in this shell.", fg="red")
        )
        sys.exit(1)
    try:
        path = claude_code.install(scope, url=url, key=shell_key if save_key else None)
    except claude_code.NeedsAdmin as exc:
        shell = "PowerShell opened as administrator" if sys.platform == "win32" else "your terminal"
        click.echo(f"This folder needs an administrator. To finish, run this in {shell}:")
        click.echo(f"\n{exc.command()}\n")
        click.echo("Then restart Claude Code.")
        sys.exit(1)
    except (ValueError, OSError) as exc:
        click.echo(click.style(f"[X] {exc}", fg="red"))
        sys.exit(1)
    click.echo(click.style(f"[OK] SteerPlane hooks written to {path}", fg="green"))
    click.echo(f"     Server: {url or claude_code.hook_url()}")
    if save_key:
        if scope == "managed":
            click.echo(
                "     Your key is stored in that file, which every user of this computer can read."
            )
            click.echo(
                "     The script check runs from this Python folder. To keep an agent from editing it "
                "there, install SteerPlane with an administrator's Python."
            )
        else:
            click.echo("     Your key is stored in that file's env. Keep the file out of git.")
    elif not shell_key.startswith("sk_sp_"):
        click.echo(
            "Next: set STEERPLANE_API_KEY to your SteerPlane key (it starts with sk_sp_) "
            "where Claude Code starts, or run this again with --save-key."
        )
    click.echo("Then restart Claude Code. Tool calls, prompts and token use are now checked.")


@claude_code_group.command("uninstall")
@click.option(
    "--scope", type=click.Choice(["local", "project", "user", "managed"]), default="local"
)
def claude_code_uninstall(scope):
    """Remove SteerPlane's hooks from a Claude Code settings file."""
    from . import claude_code

    try:
        path = claude_code.uninstall(scope)
    except PermissionError:
        click.echo(click.style("[X] Only an administrator can remove these hooks.", fg="red"))
        sys.exit(1)
    click.echo(f"SteerPlane hooks removed from {path}" if path else "No settings file found.")


@claude_code_group.command("hook")
@click.option(
    "--fail-closed",
    is_flag=True,
    help="Refuse new prompts while the SteerPlane server can't be reached.",
)
@click.option("--url", default=None, help="Hook URL (written by install).")
def claude_code_hook(fail_closed, url):
    """Run by Claude Code on each hook event (reads the event from stdin)."""
    from . import claude_code

    out = claude_code.safe_run_hook(claude_code.read_stdin(), fail_closed=fail_closed, url=url)
    if out:
        click.echo(json.dumps(out))


@claude_code_group.command("check-script")
@click.option("--url", default=None, help="Hook URL (written by install).")
def claude_code_check_script(url):
    """Run by Claude Code before a shell command: reads the scripts it would start."""
    from . import claude_code

    out = claude_code.check_script(claude_code.read_stdin(), url=url)
    if out:
        click.echo(json.dumps(out))


# ─── other coding agents ─────────────────────────────────────────────────

_AGENT_TITLES = {
    "codex": "OpenAI Codex (CLI and app)",
    "antigravity": "Google Antigravity (CLI, IDE and app)",
    "gemini-cli": "Google Gemini CLI",
    "copilot": "GitHub Copilot CLI",
    "cursor": "Cursor",
    "opencode": "OpenCode",
    "openclaw": "OpenClaw",
    "hermes": "Hermes Agent",
}
_AGENT_SCOPES = {
    "codex": "user = ~/.codex/hooks.json; project = .codex/hooks.json (Codex asks you to "
    "trust new hooks in /hooks before they run).",
    "antigravity": "user = ~/.gemini/config/hooks.json; project = .agents/hooks.json.",
    "gemini-cli": "user = ~/.gemini/settings.json; project = .gemini/settings.json.",
    "copilot": "user = ~/.copilot/hooks/steerplane.json; project = .github/hooks/steerplane.json.",
    "cursor": "user = ~/.cursor/hooks.json; project = .cursor/hooks.json.",
    "opencode": "user = ~/.config/opencode/plugin/steerplane.js; "
    "project = .opencode/plugin/steerplane.js.",
    "openclaw": "OpenClaw plugins are always per user.",
    "hermes": "Hermes plugins are per user (~/.hermes/plugins/steerplane, or $HERMES_HOME).",
}


def _save_key_or_exit(save_key: bool) -> None:
    from . import agent_hooks

    if not save_key:
        return
    key = os.getenv("STEERPLANE_API_KEY", "").strip()
    if not key:
        click.echo(
            click.style("[X] --save-key needs STEERPLANE_API_KEY set in this shell.", fg="red")
        )
        sys.exit(1)
    try:
        path = agent_hooks.save_key(key)
    except (ValueError, OSError) as exc:
        click.echo(click.style(f"[X] {exc}", fg="red"))
        sys.exit(1)
    click.echo(f"     Key saved to {path} (readable by your user only). Keep it out of git.")


def _make_agent_group(agent: str):
    @cli.group(
        agent, help=f"Check {_AGENT_TITLES[agent]} with SteerPlane: rules, spend and token limits."
    )
    def group():
        pass

    @group.command(
        "install", help=f"Add SteerPlane to {_AGENT_TITLES[agent]}. " + _AGENT_SCOPES[agent]
    )
    @click.option(
        "--scope", type=click.Choice(["user", "project"]), default="user", show_default=True
    )
    @click.option("--url", default=None, help="Hook URL, if you run your own SteerPlane server.")
    @click.option(
        "--save-key",
        is_flag=True,
        help="Store STEERPLANE_API_KEY from this shell in ~/.steerplane/credentials.json,"
        " so the agent has it however it starts.",
    )
    def install(scope, url, save_key):
        from . import agent_hooks

        url = url or agent_hooks.hook_url(agent)
        try:
            if agent == "opencode":
                path = agent_hooks.install_opencode(scope, url=url)
            elif agent == "openclaw":
                path, commands, ran = agent_hooks.install_openclaw(url=url)
            elif agent == "hermes":
                path, command, ran = agent_hooks.install_hermes(url=url)
            else:
                path = agent_hooks.install_command_agent(agent, scope, url=url)
        except (ValueError, OSError) as exc:
            click.echo(click.style(f"[X] {exc}", fg="red"))
            sys.exit(1)
        except Exception as exc:  # e.g. an openclaw command failed
            click.echo(click.style(f"[X] {exc}", fg="red"))
            sys.exit(1)
        click.echo(click.style(f"[OK] SteerPlane written to {path}", fg="green"))
        click.echo(f"     Server: {url}")
        _save_key_or_exit(save_key)
        if agent == "hermes" and not ran:
            click.echo("hermes isn't on your PATH. Run this to turn the plugin on:")
            click.echo("  hermes " + " ".join(command))
        if agent == "openclaw" and not ran:
            click.echo("openclaw isn't on your PATH. Run these to load the plugin:")
            for args in commands:
                click.echo("  openclaw " + " ".join(args))
        if agent == "openclaw" and not save_key and not agent_hooks.credentials_path().exists():
            click.echo(
                "Next: run this again with --save-key (STEERPLANE_API_KEY set in this shell), or "
                "set plugins.entries.steerplane.config.apiKey in OpenClaw. The OpenClaw plugin "
                "doesn't read environment variables (OpenClaw's scanner blocks plugins that do)."
            )
        elif agent not in ("openclaw",) and not save_key and not agent_hooks.load_key():
            click.echo(
                "Next: set STEERPLANE_API_KEY to your SteerPlane key (it starts with "
                "sk_sp_) where the agent starts, or run this again with --save-key."
            )
        if agent == "codex":
            click.echo(
                "Then open Codex and trust the new hooks in /hooks (Codex skips "
                "hooks it hasn't been told to trust)."
            )
        else:
            click.echo("Then restart the agent.")

    @group.command("uninstall", help=f"Remove SteerPlane from {_AGENT_TITLES[agent]}.")
    @click.option("--scope", type=click.Choice(["user", "project"]), default="user")
    def uninstall(scope):
        from . import agent_hooks

        if agent == "opencode":
            path = agent_hooks.opencode_plugin_path(scope)
            if path.exists():
                path.unlink()
                click.echo(f"Removed {path}")
            else:
                click.echo("No SteerPlane plugin found.")
            return
        if agent == "openclaw":
            click.echo("Run: openclaw plugins disable steerplane")
            return
        if agent == "hermes":
            path = agent_hooks.uninstall_hermes()
            click.echo(f"Removed {path}" if path else "No SteerPlane plugin found.")
            return
        path = agent_hooks.uninstall_command_agent(agent, scope)
        click.echo(f"SteerPlane removed from {path}" if path else "No config file found.")

    if agent in ("codex", "antigravity", "gemini-cli", "copilot", "cursor"):

        @group.command("hook", help=f"Run by {_AGENT_TITLES[agent]} on each hook event.")
        @click.option("--url", default=None, help="Hook URL (written by install).")
        def hook(url):
            from . import agent_hooks

            out = agent_hooks.run_hook(agent, sys.stdin.read(), url=url)
            if out is not None:
                click.echo(json.dumps(out))

    return group


for _agent in _AGENT_TITLES:
    _make_agent_group(_agent)


# ─── every agent at once, any tool, any program ──────────────────────────


@cli.command("install")
@click.option(
    "--only",
    multiple=True,
    type=click.Choice(
        [
            "claude-code",
            "codex",
            "antigravity",
            "gemini-cli",
            "copilot",
            "cursor",
            "opencode",
            "openclaw",
            "hermes",
        ]
    ),
    help="Only these agents (repeat the option). Default: every agent found on this machine.",
)
@click.option("--url", default=None, help="Your own SteerPlane server, e.g. https://sp.example.com")
@click.option(
    "--save-key",
    is_flag=True,
    help="Store STEERPLANE_API_KEY from this shell in ~/.steerplane/credentials.json.",
)
@click.option("--dry-run", is_flag=True, help="Only show which agents were found.")
def install_everywhere(only, url, save_key, dry_run):
    """Find every coding agent on this machine and add SteerPlane to each one."""
    from . import agent_hooks, everywhere

    if save_key and not dry_run:
        _save_key_or_exit(True)
    key = agent_hooks.load_key() if save_key else None
    results = everywhere.install_all(list(only) or None, url_base=url, dry_run=dry_run, key=key)
    for r in results:
        if r.done:
            click.echo(click.style(f"[OK] {r.agent:<12}", fg="green") + f" {r.where}  ({r.note})")
        elif r.note == "not installed":
            click.echo(click.style(f"[ -] {r.agent:<12}", fg="bright_black") + " not installed")
        elif r.note == "would install":
            click.echo(f"[..] {r.agent:<12} found at {r.found}")
        else:
            click.echo(click.style(f"[X] {r.agent:<12}", fg="red") + f" {r.note}")
    if not dry_run and not agent_hooks.load_key():
        click.echo(
            "Next: set STEERPLANE_API_KEY to your SteerPlane key (it starts with sk_sp_) and "
            "run this again with --save-key, so every agent has it."
        )
    click.echo(
        "Another tool with Claude-Code-style hooks? Point its PreToolUse hook at: "
        "steerplane hook --name <tool>.  A tool with no hooks? steerplane run -- <command>"
    )


@cli.command("hook", context_settings={"ignore_unknown_options": True})
@click.option("--name", default="agent", show_default=True, help="Name its runs show under.")
@click.option("--url", default=None, help="Hook URL, if you run your own SteerPlane server.")
def generic_hook_command(name, url):
    """Hook command for any tool with Claude-Code-style hooks (reads the event on stdin)."""
    from . import agent_hooks

    out, code, message = agent_hooks.generic_hook(sys.stdin.read(), name, url=url)
    if out:
        click.echo(json.dumps(out))
    if message and code:
        click.echo(message, err=True)
    sys.exit(code)


@cli.command(
    "run", context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False}
)
@click.option("--name", default=None, help="Name its runs show under (default: the program).")
@click.argument("command", nargs=-1, type=click.UNPROCESSED, required=True)
def run_through_gateway(name, command):
    """Start any program with its model calls going through SteerPlane.

    Sets OPENAI_BASE_URL, ANTHROPIC_BASE_URL and their keys for that program only.
    Example: steerplane run -- aider --model openai/gpt-4o-mini
    """
    from . import everywhere

    args = list(command)
    if args[:1] == ["--"]:
        args = args[1:]
    try:
        sys.exit(everywhere.run(args, name=name))
    except ValueError as exc:
        click.echo(click.style(f"[X] {exc}", fg="red"))
        sys.exit(1)


# ─── Entry point ─────────────────────────────────────────────────────────


def main():
    cli()


if __name__ == "__main__":
    main()
