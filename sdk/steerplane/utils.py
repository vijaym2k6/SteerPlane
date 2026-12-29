"""
SteerPlane SDK — Utilities

Helper functions for ID generation, timestamps, and formatting.
"""

import socket
import time
import uuid
from urllib.parse import urlsplit, urlunsplit
from datetime import datetime, timezone


def generate_run_id() -> str:
    """Generate a unique run ID."""
    short_id = uuid.uuid4().hex[:12]
    return f"run_{short_id}"


def generate_step_id() -> str:
    """Generate a unique step ID."""
    short_id = uuid.uuid4().hex[:8]
    return f"step_{short_id}"


def now_iso() -> str:
    """Get current UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def now_epoch_ms() -> int:
    """Get current time as epoch milliseconds."""
    return int(time.time() * 1000)


def format_cost(cost: float) -> str:
    """Format a cost value for display."""
    if cost < 0.01:
        return f"${cost:.6f}"
    elif cost < 1.0:
        return f"${cost:.4f}"
    else:
        return f"${cost:.2f}"


def format_limit(limit: float) -> str:
    """Format a dollar limit so a small one stays readable.

    Limits of $1 or more keep two decimals ("$5.00"). A smaller limit gets more, so a
    $0.001 ceiling reads "$0.0010" instead of rounding to "$0.00".
    """
    if limit >= 1.0 or limit <= 0:
        return f"${limit:.2f}"
    if limit >= 0.0001:
        return f"${limit:.4f}"
    if limit >= 0.000001:
        return f"${limit:.6f}"
    return f"${limit:.1e}"


def format_duration(seconds: float) -> str:
    """Format a duration in seconds for display."""
    if seconds < 1:
        return f"{seconds * 1000:.0f}ms"
    elif seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        minutes = int(seconds // 60)
        secs = seconds % 60
        return f"{minutes}m {secs:.0f}s"
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f"{hours}h {minutes}m"


# ─── localhost on Windows ────────────────────────────────────────────────

_LOOPBACK_PROBE_SEC = 0.5
_loopback_choice: dict[tuple[str, int], str] = {}


def _loopback_open(host: str, port: int) -> bool:
    try:
        socket.create_connection((host, port), timeout=_LOOPBACK_PROBE_SEC).close()
        return True
    except OSError:
        return False


def resolve_localhost(url: str) -> tuple[str, bool]:
    """Point an ``http://localhost`` URL at the loopback address that answers.

    ``localhost`` resolves to ``::1`` first, and on Windows each refused address
    costs about 2 seconds, so a server on 127.0.0.1 (uvicorn's default) took 2 s
    per new connection and an absent one 4 s. Returns ``(url, reachable)``;
    ``reachable`` is False only when nothing listens on either address. Other
    hosts, and https (the certificate names the host), are returned unchanged.
    """
    parts = urlsplit(url)
    if parts.scheme != "http" or (parts.hostname or "").lower() != "localhost":
        return url, True
    try:
        port = parts.port or 80
    except ValueError:
        return url, True
    key = (parts.hostname.lower(), port)
    host = _loopback_choice.get(key)
    if host is None or not _loopback_open(host, port):
        host = next((h for h in ("127.0.0.1", "::1") if _loopback_open(h, port)), None)
        if host is None:
            _loopback_choice.pop(key, None)
            return url, False
        _loopback_choice[key] = host
    netloc = f"{host}:{port}" if host == "127.0.0.1" else f"[{host}]:{port}"
    return urlunsplit(parts._replace(netloc=netloc)), True


def hook_python() -> tuple[str, tuple[str, ...]]:
    """This Python and the options hooks start it with, for a coding agent's settings.

    ``python -m`` looks in the current folder first, which for a hook is the project
    the agent can write to: a planted ``steerplane`` or ``json.py`` there would replace
    the check. These options keep that folder and ``PYTHONPATH`` out. The path is not
    resolved through links: a virtual environment's Python is one, and the program it
    points to doesn't have SteerPlane.
    """
    import os
    import site
    import sys
    from pathlib import Path

    exe = Path(os.path.abspath(sys.executable)).as_posix()
    home = os.path.normcase(str(Path(__file__).resolve().parent.parent))
    extra = [p for p in os.getenv("PYTHONPATH", "").split(os.pathsep) if p]
    if home in (os.path.normcase(str(Path(p).resolve())) for p in extra):
        return exe, ("-P",) if sys.version_info >= (3, 11) else ()
    if sys.version_info >= (3, 11):
        return exe, ("-E", "-P")
    user = os.path.normcase(str(Path(site.getusersitepackages() or ".").resolve()))
    return exe, ("-E",) if home == user else ("-I",)
