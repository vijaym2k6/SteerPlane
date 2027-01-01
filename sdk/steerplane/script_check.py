"""
Look inside a script a coding agent is about to run, on the user's own machine.

A hook that sees only ``python cleanup.py`` cannot tell what the file does. This
module finds the scripts a shell command would start, reads them here, and
reports the ones that delete files, cloud resources or database content, and
code that cannot be read beforehand. Only the kind of finding, the file's name
and the line number leave the machine, never the script's text.

What it reads: script files (Python, shell, JavaScript/TypeScript, PowerShell,
batch, Ruby, Perl, PHP, SQL, and plain forms in Go, Rust, Java, C#, Lua, R and
others), code given inline (``python -c``, ``bash -c``, here-documents), the tasks of
npm, make, just, Task, Composer, Deno and Python projects, and local files those import
or start. A program this file doesn't know is judged by its words (``script_rules``),
and a script it is given is read too.

What it is not: a proof that a script is safe. It reads text and runs nothing.
A target worked out while the script runs, an installed package that deletes
things, or a compiled program is not seen. Removing a project's own build output
by its plain name (``dist``, ``node_modules``, ``__pycache__``) is not reported.
"""

from __future__ import annotations

import ast
import fnmatch
import itertools
import json
import os
import re
import shlex
import tempfile
import time
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from steerplane import script_rules as rules

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]

__all__ = ["KINDS", "Finding", "Report", "check_command"]

KINDS = ("deletes", "hidden_code", "unread")

MAX_FILES = 200
MAX_BYTES = 2_000_000
MAX_DEPTH = 8
MAX_FINDINGS = 20
MAX_SECONDS = 5.0

_BUILD_NAMES = frozenset(
    "dist build out .next .nuxt .turbo .cache .parcel-cache .svelte-kit .vite node_modules "
    "__pycache__ .pytest_cache .mypy_cache .ruff_cache htmlcov coverage .coverage target "
    ".ds_store *.pyc *.pyo *.egg-info *.tsbuildinfo".split()
)

_PY = re.compile(r"^(?:python|pypy|pythonw)[\d.]*$|^py$")
# eval "$(ssh-agent -s)" and the like: how these tools say to set up a shell.
_SHELL_SETUP = re.compile(
    r"\beval[ \t]+(\"?)\$\([ \t]*(?:/(?:usr|opt|bin|home/linuxbrew)/(?:[\w.-]+/)*)?(?:ssh-agent(?: -[sc])?|direnv (?:hook|export) \w+|brew shellenv(?: \w+)?|"
    r"(?:pyenv|rbenv|nodenv|goenv|jenv) (?:virtualenv-)?init(?: -)?(?: --?\w+)*(?: \w+)?|"
    r"fnm env(?: --[\w=-]+)*|(?:zoxide|starship) init \w+|mise (?:activate|env)(?: -s)?(?: \w+)?|"
    r"conda shell\.\w+ hook|opam env|dircolors(?: -b)?|"
    r"minikube docker-env|docker-machine env [\w-]+)[ \t]*\)\1"
)
_SHELLS = frozenset(("bash", "sh", "zsh", "dash", "ksh", "ash", "fish"))
_JS = frozenset(("node", "nodejs", "bun", "deno", "tsx", "ts-node", "ts-node-esm"))
_PWSH = frozenset(("pwsh", "powershell"))
_PACKAGE_RUNNERS = frozenset(("npm", "pnpm", "yarn", "bun"))
# What pnpm, yarn and bun do themselves; any other word is a script in package.json.
_PACKAGE_COMMANDS = frozenset(
    "install i add remove rm un uninstall ci init create up update upgrade outdated audit why list ls "
    "info view login logout whoami config cache set get link unlink pack publish version import dedupe "
    "patch store env fetch prune rebuild root bin help licenses self-update workspaces workspace plugin "
    "node global policies test-ct pm approve-builds deploy".split()
)
_FETCHERS = frozenset(("curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod"))
_WRAPPERS = frozenset(
    "sudo doas env time nohup nice ionice command exec builtin winpty caffeinate setsid stdbuf "
    "timeout gtimeout xargs watch npx bunx uvx dotenv cross-env then do else if while until ! {".split()
)
_RUN_WRAPPERS = frozenset(
    "uv poetry pipenv pdm hatch conda mamba micromamba pixi devbox rye mise railway doppler infisical "
    "op dotenvx".split()
)
# Programs given a whole command as one quoted word.
_TEXT_RUNNERS = frozenset(
    "su script nix-shell nix tmux screen watch hyperfine parallel entr sg flock runuser time-cmd "
    "wsl".split()
)
_COMMAND_FLAGS = frozenset("-c --command --exec --run -x --eval-command -e".split())
_SEVERAL_SCRIPTS = frozenset(
    "npm-run-all npm-run-all2 run-s run-p concurrently conc turbo nx lerna wsrun ultra".split()
)
# "python -m coverage run a.py": modules that start the script they are given.
_PY_LAUNCHERS = frozenset(
    "coverage cProfile profile trace pdb ipdb runpy line_profiler kernprof memory_profiler scalene "
    "viztracer debugpy torch.distributed.run torch.distributed.launch accelerate.commands.launch streamlit "
    "IPython papermill".split()
)
# The command a package from the npm registry installs, where the names differ.
_PACKAGES = {
    "@railway/cli": "railway", "firebase-tools": "firebase", "netlify-cli": "netlify",
    "sequelize-cli": "sequelize", "aws-cdk": "cdk", "@aws-amplify/cli": "amplify",
    "@upstash/cli": "upstash", "@sentry/cli": "sentry-cli", "dotenv-cli": "dotenv",
}  # fmt: skip
_VALUE_OPTIONS = {
    "python": frozenset(("-W", "-X", "--check-hash-based-pycs")),
    "js": frozenset(
        "-r --require --import --loader --experimental-loader --env-file -C --conditions "
        "--test-reporter --test-reporter-destination --test-name-pattern --input-type "
        "--watch-path --tsconfig --title -P --project".split()
    ),
    "php": frozenset(("-d", "-c", "-S", "-t")),
    "ruby": frozenset(("-I", "-r", "-C")),
    "perl": frozenset(("-I", "-M")),
    "shell": frozenset(("-o", "+o", "-O", "+O", "--rcfile", "--init-file")),
    "conda": frozenset(("-n", "-p", "--name", "--prefix", "--cwd")),
    "mamba": frozenset(("-n", "-p", "--name", "--prefix", "--cwd")),
    "micromamba": frozenset(("-n", "-p", "--name", "--prefix", "--cwd")),
    "pixi": frozenset(("-e", "--environment", "--manifest-path")),
    "env": frozenset(("-u", "--unset", "-C", "--chdir")),
    "timeout": frozenset(("-s", "--signal", "-k", "--kill-after")),
    "sudo": frozenset(("-u", "--user", "-g", "--group")),
    "nice": frozenset(("-n",)),
    "xargs": frozenset(("-n", "-I", "-P", "-L", "-d", "-s", "-a")),
    "uv": frozenset(
        (
            "--with",
            "--python",
            "-p",
            "--extra",
            "--group",
            "--project",
            "--env-file",
            "--directory",
            "--with-requirements",
            "--with-editable",
            "--index",
        )
    ),
    "railway": frozenset(("-s", "--service", "-e", "--environment", "-p", "--project")),
    "doppler": frozenset(("-p", "--project", "-c", "--config", "-t", "--token")),
    "infisical": frozenset(("--env", "-e", "--projectId", "--path", "--token", "--domain")),
    "op": frozenset(("--env-file", "--account", "--session")),
    "dotenvx": frozenset(("-f", "--env-file", "-e", "--env")),
    "dotenv": frozenset(("-e", "-f", "-v")),
}
_JS_ENDINGS = (".js", ".mjs", ".cjs", ".ts", ".tsx")
# Words after these programs that aren't a file to run.
_JS_COMMANDS = {
    "deno": frozenset("task fmt lint check install add cache info types upgrade compile doc "
                      "test bench repl init publish jupyter lsp outdated remove uninstall clean".split()),
    "bun": frozenset("build init create x pm link unlink update upgrade outdated publish remove "
                     "repl exec patch".split()),
}  # fmt: skip
_START = frozenset("-nonewwindow -wait -passthru -windowstyle -verb -workingdirectory".split())
_ONLY_CHECKS = {
    "node": ("--check", "-c"), "bash": ("-n",), "sh": ("-n",), "zsh": ("-n",), "php": ("-l",),
}  # fmt: skip
_MOVES = frozenset("cd pushd popd chdir set-location sl push-location pop-location".split())
_ENVIRONMENT = (
    "HOME", "CLAUDE_PROJECT_DIR", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
)  # fmt: skip
# Commands that make no files.
_QUIET = frozenset(
    "[ [[ test test-path exist echo printf write-host write-output cd set-location pushd popd : true "
    "false exit return break continue export local readonly declare set shopt trap unset read ls dir "
    "cat head tail grep rg wc which command type uname id whoami date sleep basename dirname pwd fi "
    "done esac if then else elif do { } ( ) get-childitem get-content".split()
)
_TEMPORARY = "$(mktemp)"  # a temporary file or folder the script made itself
_NOWHERE = "$(folder)"  # a folder that is only known once the command runs
_LANGUAGES = {
    ".py": "python", ".pyw": "python",
    ".sh": "shell", ".bash": "shell", ".zsh": "shell", ".ksh": "shell", ".command": "shell",
    ".js": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".mts": "js", ".cts": "js",
    ".jsx": "js", ".tsx": "js",
    ".ps1": "powershell", ".psm1": "powershell",
    ".bat": "batch", ".cmd": "batch",
    ".rb": "other", ".pl": "other", ".php": "other", ".sql": "sql",
    ".fish": "shell", ".nu": "shell", ".ipynb": "notebook", **rules.CODE_ENDINGS,
}  # fmt: skip

_SQL_WIPE = re.compile(
    r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA|KEYSPACE)\b|\bTRUNCATE\s+(?:TABLE\s+)?[\w\"`\[.]+|"
    r"\bDELETE\s+FROM\s+[\w\"`\].\[]+\s*(?:;|$)",
    re.I | re.M,
)
_SQL_START = re.compile(r"^\s*(?:DROP|TRUNCATE|DELETE)\b", re.I)


@dataclass(frozen=True)
class Finding:
    kind: str
    file: str
    line: int = 0
    what: str = ""  # one of this module's own fixed words, never script text


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    @property
    def looked(self) -> bool:
        """Whether the command starts any script or inline code at all."""
        return bool(self.files or self.findings)

    def payload(self) -> dict:
        return {
            "files": self.files[:8],
            "findings": [
                {"kind": f.kind, "file": f.file, "line": f.line, "what": f.what}
                for f in self.findings
            ],
        }


def check_command(command: str, cwd: str = "", tool: str = "Bash") -> Report:
    """What the scripts started by one shell command would do. Never raises."""
    scan = _Scan(command, cwd)
    try:
        if tool.lower() == "powershell":
            scan.powershell(command, "", scan.root, 0, top=True)
        else:
            scan.shell(command, "", scan.root, 0, top=True)
    except Exception:  # an unreadable command must not pass as a checked one
        if _might_start_a_script(command):
            scan.add("unread", "the command", 0, "could not be read")
    return scan.report()


def _might_start_a_script(command: str) -> bool:
    return bool(
        re.search(
            r"\b(?:python|py|node|bun|deno|bash|sh|zsh|pwsh|powershell|ruby|perl|php|make|npm|"
            r"pnpm|yarn)\b|\.(?:py|sh|js|ts|ps1|bat|cmd|rb|pl|php)\b",
            command,
            re.I,
        )
    )


def _program(token: str) -> str:
    token = re.sub(r"(?<=[\w-])@[\w.^~-]+$", "", token)  # vercel@latest
    if token.lower() in _PACKAGES:
        return _PACKAGES[token.lower()]
    name = re.split(r"[\\/]", token)[-1].lower()
    return re.sub(r"\.(?:exe|cmd|bat)$", "", name) if "." in name else name


def _build_output(target: str) -> bool:
    """A project's own build output, by its plain relative name."""
    t = target.strip("'\"").replace("\\", "/").rstrip("/")
    if t.startswith(_TEMPORARY) and ".." not in t:
        return True  # what this script made with mktemp
    if not t or any(c in t for c in "$`%~{}") or ".." in t or t.startswith("/") or ":" in t:
        return False
    parts = [p.lower() for p in t.split("/") if p not in ("", ".", "**")]
    while parts and parts[-1] == "*":
        parts.pop()
    if not parts:
        return False
    names = _BUILD_NAMES
    return parts[-1] in names or parts[0] in names or parts[-1].endswith((".pyc", ".egg-info"))


def _line(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


# ─── splitting shell text ────────────────────────────────────────────────

_HEREDOC = re.compile(
    r"<<(?P<dash>-?)\s*(?P<q>['\"]?)(?P<tag>[A-Za-z_][\w.]*)(?P=q)(?P<rest>[^\n]*)\n"
    r"(?P<body>.*?)(?:^[ \t]*(?P=tag)[ \t]*$|\Z)",
    re.S | re.M,
)


@dataclass
class _Command:
    words: list[str]
    line: int
    piped_from: "_Command | None" = None
    stdin: str | None = None  # here-document or here-string text
    stdin_file: str = ""
    out_files: list[str] = field(default_factory=list)
    scope: int = 0  # +1 opens a subshell and -1 closes it: a ``cd`` inside ends with it


class _TooDeep(Exception):
    """Commands nested further than anyone writes them."""


def _split(
    text: str, windows: bool = False, depth: int = 0, bodies: list[str] | None = None
) -> list[_Command]:
    """The simple commands in shell text, with quoting, comments, pipes and
    here-documents understood. Command substitutions are returned as commands too."""
    if depth > 2 * MAX_DEPTH:
        raise _TooDeep
    bodies = [] if bodies is None else bodies  # shared with the $(...) inside

    def keep(match: re.Match) -> str:
        bodies.append(match.group("body"))
        # Newlines stay, so line numbers do.
        gap = "\n" * match.group("body").count("\n")
        return f" <<\x00{len(bodies) - 1}\x00 {match.group('rest')}\n{gap}"

    if not windows:
        text = _HEREDOC.sub(keep, text)
        text = re.sub(r"\\\r?\n", " \x01", text)
    else:
        text = re.sub(r"[`^]\r?\n", " \x01", text)
    commands: list[_Command] = []
    words: list[str] = []
    word: list[str] = []
    started = False
    quote = ""
    line = start = 1
    pipe_next = False
    last: _Command | None = None
    inner: list[tuple[str, int]] = []

    def end_word() -> None:
        nonlocal started
        if started:
            words.append("".join(word))
        word.clear()
        started = False

    def end_command(piped: bool = False) -> None:
        nonlocal words, pipe_next, start, last
        end_word()
        for body, at in inner:  # $(...) runs before the command it is part of
            commands.append(_Command([], at, scope=1))
            for command in _split(body, windows, depth + 1, bodies):
                command.line += at - 1
                commands.append(command)
            commands.append(_Command([], at, scope=-1))
        inner.clear()
        if words:
            command = _redirects(words, line=start, bodies=bodies)
            if pipe_next:
                command.piped_from = last
            commands.append(command)
            last = command
        words = []
        pipe_next = piped
        start = line

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\x01":
            line += 1
        elif quote:
            if ch == quote:
                quote = ""
            elif (
                ch == "\\" and quote == '"' and not windows and i + 1 < n and text[i + 1] in '"\\$`'
            ):
                i += 1
                word.append(text[i])
            elif quote == '"' and ch == "$" and text[i + 1 : i + 2] == "(":
                end = _closing(text, i + 1)
                inner.append((text[i + 2 : end], line))
                word.append(_stands_for(inner[-1][0]))
                line += text.count("\n", i, end)
                i = end
            else:
                word.append(ch)
                line += ch == "\n"
        elif ch in "'\"":
            quote, started = ch, True
        elif ch == "\\" and not windows and i + 1 < n:
            # `C:\x\y.py` pasted into bash loses its backslashes there too.
            i += 1
            word.append(text[i])
            started = True
        elif ch == "$" and text[i + 1 : i + 2] == "(" and text[i + 2 : i + 3] != "(":
            end = _closing(text, i + 1)
            inner.append((text[i + 2 : end], line))
            word.append(_stands_for(inner[-1][0]))
            started = True
            line += text.count("\n", i, end)
            i = end
        elif ch == "`" and not windows:
            end = text.find("`", i + 1)
            end = n if end < 0 else end
            inner.append((text[i + 1 : end], line))
            word.append(_stands_for(inner[-1][0]))
            started = True
            i = end
        elif ch == "#" and not started and (i == 0 or text[i - 1] in " \t\n;"):
            end = text.find("\n", i)
            i = (n if end < 0 else end) - 1
        elif ch == "\n" or ch == ";":
            end_command()
            if ch == "\n":
                line += 1
                start = line
        elif ch == "|":
            double = text[i + 1 : i + 2] == "|"
            end_command(piped=not double)
            i += 1 if double or text[i + 1 : i + 2] == "&" else 0
        elif ch == "&" and text[i + 1 : i + 2] == ">":
            end_word()
            word.append(">")
            started = True
            i += 1
        elif ch == "&" and i and text[i - 1] in "<>":
            word.append(ch)
        elif ch == "&":
            if windows and not words and not started and text[i + 1 : i + 2] != "&":
                pass  # PowerShell's call operator
            else:
                end_command()
                i += 1 if text[i + 1 : i + 2] == "&" else 0
        elif ch == "(" and not windows and word and word[-1] == "=":  # F=(a b): a list
            end = _closing(text, i)
            for at in re.finditer(r"\$\(", text[i:end]):
                start_at = i + at.start() + 1
                inner.append((text[start_at + 1 : _closing(text, start_at)], line))
            word.append("$()")
            line += text.count("\n", i, end)
            i = end
        elif ch in "()":
            end_command()
            if not windows:
                commands.append(_Command([], line, scope=1 if ch == "(" else -1))
        elif ch == "<" and not windows and (given := _FROM_FILE.match(text, i)):
            word.append(given.group(1).strip("\"'"))  # bash <(cat x.sh)
            started = True
            i = given.end() - 1
        elif ch in "<>":
            digits = "".join(word)
            if digits.isdigit():
                word.clear()
                started = False
            end_word()
            run = ch
            while text[i + 1 : i + 2] and text[i + 1] in "<>|":
                i += 1
                run += text[i]
            words.append("\x02" + run)
        elif ch.isspace():
            end_word()
        else:
            word.append(ch)
            started = True
        i += 1
    end_command()
    return commands


_FROM_FILE = re.compile(r"<\(\s*cat\s+(\"[^\"\n$`]+\"|'[^'\n]+'|[^\s()|;&<>\"'`$*?]+)\s*\)")


def _stands_for(body: str) -> str:
    """What ``$(body)`` is replaced with: a folder this scan can work out, or ``$()``."""
    body = body.strip()
    if body == "pwd":
        return "$PWD"
    if re.fullmatch(r"git rev-parse --show-toplevel(?: 2> ?/dev/null)?", body):
        return "$(toplevel)"
    simple = re.fullmatch(
        r"(?:cygpath(?: -\w+)*|realpath|readlink -f) ([\"']?)([\w./~$ {}:@-]+?)\1", body
    )
    if simple:
        return simple.group(2)
    if re.match(r"mktemp(?: [^|;&`$()]*)?(?:\$\{?TMPDIR[^|;&`()]*)?$", body):
        return _TEMPORARY
    found = re.fullmatch(r"(?:which|command -v|type -p) ([\w.-]+)(?: 2> ?/dev/null)?", body)
    if found:
        return found.group(1)
    here = re.fullmatch(
        r"(?:CDPATH= ?)?cd (?:-P |-- )*\"?\$\((?:[^()]|\([^()]*\))*\$\{?(?:0|BASH_SOURCE)(?:[^()]|\([^()]*\))*\)"
        r"(?P<rest>(?:/[\w.-]+)*)/?\"?(?: ?&?> ?/dev/null)?(?: 2>&1)? ?&& ?pwd(?: -P)?",
        body,
    )
    if here and body.count("dirname") == 1:
        return "$(dirname)" + here.group("rest")
    if "dirname" in body and re.search(r"\$\{?(?:0|BASH_SOURCE|\(%\))", body):
        return "$(dirname)" + "/.." * (len(re.findall(r"\bdirname\b", body)) - 1)
    return "$()"


def _fill(word: str, known: dict[str, str]) -> str:
    """``$NAME`` with a value the script itself set; anything else stays."""
    if "$" not in word:
        return word
    word = re.sub(r"\$\{(?:0|BASH_SOURCE(?:\[0\])?)%/\*\}", "$(dirname)", word)
    word = word.replace("$(dirname)", known["(dirname)"])
    return re.sub(
        r"\$(?:\{(\w+)(?::?[-?=+][^{}]*)?\}|(\w+))",
        lambda m: known.get(m.group(1) or m.group(2), m.group()),
        word,
    )


_PART = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s()"']+)"""
_JOIN_PATH = re.compile(
    rf"(?P<open>\(\s*)?\bJoin-Path\s+(?:-Path\s+)?(?P<a>{_PART})\s+(?:-ChildPath\s+)?(?P<b>{_PART})"
    r"(?(open)\s*\))",
    re.IGNORECASE,
)
_WINDOWS_SET = re.compile(
    r"(?:\[[^\]]{1,60}\])?\$(?:(?:script|global|local|private):)?((?:env:)?[A-Za-z_]\w*)(?:=(.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_WINDOWS_NAME = re.compile(
    r"\$\{?((?:env:)?[A-Za-z_]\w*)\}?|%([A-Za-z_]\w*)%|%(~dp0)\\?", re.IGNORECASE
)


def _closing(text: str, opening: int) -> int:
    depth, quote = 0, ""
    for i in range(opening, len(text)):
        ch = text[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if not depth:
                return i
    return len(text)


def _redirects(words: list[str], line: int, bodies: list[str]) -> _Command:
    out = _Command([], line)
    i = 0
    while i < len(words):
        w = words[i]
        if w.startswith("\x02"):
            target = words[i + 1] if i + 1 < len(words) else ""
            op = w[1:]
            if op == "<<" and target.startswith("\x00"):
                out.stdin = bodies[int(target.strip("\x00"))]
            elif op == "<<<":
                out.stdin = target
            elif op == "<":
                out.stdin_file = target
            elif op.startswith(">") and target and not target.startswith("&"):
                out.out_files.append(target)
            i += 2
            continue
        out.words.append(_here_again(w, bodies) if "<<\x00" in w else w)
        i += 1
    return out


def _here_again(word: str, bodies: list[str]) -> str:
    """``ssh host "cat <<E ... E"``: the quoted text gets its here-document back."""

    def put(match: re.Match) -> str:
        body = bodies[int(match.group(1))]
        end = "" if not body or body.endswith("\n") else "\n"
        left = match.group(3)[body.count("\n") :]
        return f"<<'SP_HERE'{match.group(2)}\n{body}{end}SP_HERE\n{left}"

    return re.sub(r"<<\x00(\d+)\x00([^\n]*)\n(\n*)", put, word)


# ─── the scan ────────────────────────────────────────────────────────────


class _Scan:
    def __init__(self, command: str, cwd: str):
        self.root = Path(cwd or os.getcwd())
        self.findings: list[Finding] = []
        self.files: list[str] = []
        self.seen: set[tuple[str, str]] = set()
        self.written: dict[str, str | None] = {}  # files this command writes first
        self.away = False  # inside a command that runs on another machine
        self.back: list[Path] = []  # what popd returns to
        self.previous: Path | None = None  # what "cd -" returns to
        self.unknown = 0  # folders and values met so far that can't be worked out
        self.busy = False  # something ran that could have made a file
        self.tested: set[str] = set()  # files the command runs only if they are there
        self.own: set[str] = set()  # functions the shell text defines itself
        self.passing = False  # one of them runs what it is given: "$@"
        self._where = ""  # the script whose commands are being read
        self.copies = False  # away, in a container that may hold this project's files
        self.deadline = time.monotonic() + MAX_SECONDS

    # results

    def add(self, kind: str, file: str, line: int, what: str) -> None:
        found = Finding(kind, file or "the command", line, what)
        if found not in self.findings and len(self.findings) < MAX_FINDINGS:
            self.findings.append(found)

    def unread(self, name: str, why: str = "nested too deep to follow") -> None:
        self.add("unread", name, 0, why)

    def commands(self, text: str, name: str, windows: bool = False) -> Iterator[_Command]:
        """The commands in shell text, until the time is up. What was skipped is said."""
        try:
            split = _split(text, windows)
        except _TooDeep:
            return self.unread(name)
        for command in split:
            if time.monotonic() > self.deadline:
                return self.unread(name, "took too long to read")
            yield command

    def report(self) -> Report:
        return Report(self.findings, self.files)

    def name(self, path: Path) -> str:
        try:
            path = Path(os.path.normpath(str(path)))
            return _short(path.relative_to(os.path.normpath(str(self.root))).as_posix())
        except ValueError:
            return _short(path.name)

    # files

    def _key(self, path: Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    def resolve(self, target: str, cwd: Path) -> Path:
        t = os.path.expanduser(target)
        if os.name != "nt" and "\\" in t:  # PowerShell takes .\x.ps1 on Mac and Linux too
            t = t.replace("\\", "/")
        if os.name == "nt" and re.match(r"/tmp(?:/|$)", t):  # Git Bash's own /tmp
            t = tempfile.gettempdir() + t[4:]
        drive = re.match(r"^/([a-zA-Z])/(.*)$", t) if os.name == "nt" else None
        if drive:  # Git Bash writes C:\x as /c/x
            t = f"{drive.group(1)}:/{drive.group(2)}"
        t = t.replace("$PWD", str(cwd)).replace("${PWD}", str(cwd))
        return cwd / t

    def _lost(self, folder: Path) -> bool:
        return "$" in str(folder) and not os.path.isdir(folder)

    def _nowhere(self, cwd: Path) -> Path:
        self.unknown += 1
        return cwd / f"{_NOWHERE}{self.unknown}"

    def _toplevel(self, cwd: Path) -> str:
        """The project folder, as ``git rev-parse --show-toplevel`` says it."""
        for folder in (cwd, *list(cwd.parents)[:40]):
            if (folder / ".git").exists():
                return folder.as_posix()
        return self._nowhere(cwd).as_posix()

    def _move(self, program: str, args: list[str], cwd: Path, windows: bool) -> Path:
        """The folder after ``cd``. One that can't be worked out is said so, because
        looking for the next script in the old folder would find nothing, or the wrong one."""
        to = [a for a in args if (a == "-" or not a.startswith("-")) and a.lower() != "/d"]
        if program in ("popd", "pop-location"):
            return self.back.pop() if self.back else self._nowhere(cwd)
        if program in ("pushd", "push-location"):
            self.back.append(cwd)
        before, self.previous = self.previous, cwd
        if not to:
            return Path.home() if program == "cd" and not windows and not args else cwd
        if to[0] == "-":
            return before or self._nowhere(cwd)
        path = self.resolve(to[0], cwd)
        plain = not re.search(r"[$*?`]" + ("|%" if windows else ""), str(path))
        return path if plain or path.is_dir() else self._nowhere(cwd)

    def _find(self, path: Path, language: str) -> Path:
        """The file node or python starts for a name without an ending, or a folder."""
        if path.is_file() or language not in ("js", "python"):
            return path
        if language == "python":
            return path / "__main__.py" if (path / "__main__.py").is_file() else path
        main = ""
        if path.is_dir():
            try:
                main = json.loads((path / "package.json").read_text("utf-8-sig")).get("main") or ""
            except (OSError, ValueError, AttributeError):
                pass
        names = [path.with_name(path.name + e) for e in _JS_ENDINGS] if path.name else []
        if isinstance(main, str) and main:
            names += [path / main, path / (main + ".js"), path / main / "index.js"]
        names += [path / ("index" + e) for e in _JS_ENDINGS]
        return next((n for n in names if n.is_file()), path)

    def _known(self, folder: Path) -> dict[str, str]:
        known = {n: v for n in _ENVIRONMENT if (v := os.environ.get(n)) and "$" not in v}
        return known | {"(dirname)": str(folder), "PWD": ""}

    def script(
        self, target: str, cwd: Path, depth: int, language: str = "", asked: bool = True
    ) -> bool:
        """Read one script file. ``asked`` is False for a guess (an import, a bare word)."""
        if self.away:
            return self.copies and self._copy_here(target, cwd, depth, language)
        if not target or depth > MAX_DEPTH:
            if target and asked:
                self.add("unread", _short(target), 0, "too many scripts to follow")
            return False
        if re.search(r"[\\/](?:bin|Scripts)[\\/][Aa]ctivate(?:\.\w+)?$", target):
            return True  # a Python environment's own switch
        path = self.resolve(target, cwd)
        if re.search(r"[*?\[]", target) and not os.path.isfile(path):
            return self._several(path, target, cwd, depth, language, asked)
        if "$" in str(path) and self._key(path) not in self.written and not os.path.isfile(path):
            if asked:
                lost = _NOWHERE in str(path)
                self.add(
                    "unread", _short(target), 0,
                    "its folder is worked out later" if lost else "its name is worked out later",
                )  # fmt: skip
            return False
        key = self._key(path)
        if key not in self.written:
            try:
                path = self._find(path, language)
            except OSError:
                pass
            key = self._key(path)
        if key in self.written:
            text = self.written[key]
            if text is None:
                self.add("unread", self.name(path), 0, "this command changes it first")
                return True
            data = text
        else:
            try:
                if not path.is_file():
                    if asked and (self.written or key not in self.tested):
                        self.add(
                            "unread", _short(target), 0,
                            "it does not exist yet" if self.written else "it isn't there to read",
                        )  # fmt: skip
                    return False
                if len(self.seen) >= MAX_FILES or time.monotonic() > self.deadline:
                    self.add("unread", self.name(path), 0, "too many scripts to follow")
                    return True
                if path.stat().st_size > MAX_BYTES:
                    with path.open("rb") as big:
                        if b"\x00" in big.read(4096) and not language:
                            return True  # a compiled program
                    if asked:
                        self.add("unread", self.name(path), 0, "it is too large to read")
                    return True
                raw = path.read_bytes()
            except OSError:
                if asked:
                    self.add("unread", self.name(path), 0, "it could not be opened")
                return False
            if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                if language or path.suffix.lower() in _LANGUAGES and raw[:4] != b"\x7fELF":
                    self.add("unread", self.name(path), 0, "it isn't plain text")
                return True  # a compiled program, not a script
            wide = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
            data = raw.decode("utf-16" if wide else "utf-8-sig", "replace")
            data = data.replace("\r\n", "\n")
        language = language or _LANGUAGES.get(path.suffix.lower(), "") or _shebang(data)
        if not language:
            return False
        if (key, language) in self.seen:
            return True
        self.seen.add((key, language))
        name = self.name(path)
        self.files.append(name)
        self.code(language, data, name, cwd, depth + 1, path)
        return True

    def _copy_here(self, target: str, cwd: Path, depth: int, language: str) -> bool:
        """``docker compose exec web python /app/clean.py`` runs the project's own file."""
        if "$" in target or not (language or Path(target).suffix.lower() in _LANGUAGES):
            return False
        parts = [p for p in re.split(r"[\\/]+", target) if p not in ("", ".")]
        starts = range(1, min(len(parts), 4)) if target[:1] == "/" else (0,)
        self.away = False
        try:
            for start in starts:
                for folder in dict.fromkeys((cwd, self.root)):
                    path = folder.joinpath(*parts[start:])
                    if ".." not in parts and path.is_file():
                        return self.script(str(path), cwd, depth, language, asked=False)
        except (OSError, ValueError):
            pass
        finally:
            self.away = True
        return False

    def _several(self, path, target, cwd, depth, language, asked) -> bool:
        """``node --test test/*.js``: every file the name stands for."""
        if not language and not re.search(r"\w", re.split(r"[\\/]", target)[-1]):
            return False  # "/*" in a comment, not a file
        found: list[Path] = []
        base, _, rest = re.sub(r"\\", "/", str(path)).partition("**/")
        try:
            if rest and not re.search(r"[*?\[$]", base):
                ending = re.compile(fnmatch.translate(rest.rpartition("/")[2]))
                for folder, inside, files in os.walk(base):
                    inside[:] = [d for d in inside if d not in ("node_modules", ".git")]
                    found += [Path(folder, f) for f in files if ending.match(f)]
                    if len(found) > 50 or time.monotonic() > self.deadline:
                        break
            elif not re.search(r"[*?\[$]", str(path.parent)):
                found = [
                    f for f in itertools.islice(path.parent.glob(path.name), 200) if f.is_file()
                ]
        except (OSError, ValueError, re.error):
            pass
        for each in sorted(found)[:50]:
            self.script(str(each), cwd, depth, language, asked)
        if asked and (len(found) > 50 or not found and (language or path.suffix in _LANGUAGES)):
            self.add("unread", _short(target), 0, "its name is worked out later")
        return bool(found)

    def code(self, language, text, name, cwd, depth, path: Path | None = None) -> None:
        if depth > MAX_DEPTH:
            self.add("unread", name, 0, "too many scripts to follow")
            return
        folder = path.parent if path is not None else cwd
        if language == "python":
            self.python(text, name, cwd, depth, folder)
        elif language == "shell":
            self.shell(text, name, cwd, depth, folder=folder)
        elif language in ("powershell", "batch"):
            self.powershell(text, name, cwd, depth, batch=language == "batch", folder=folder)
        elif language == "js":
            self.javascript(text, name, cwd, depth, folder)
        elif language == "sql":
            self.sql(text, name)
        elif language == "notebook":
            self.notebook(text, name, cwd, depth, folder)
        elif language == "code":
            self.compiled(text, name, cwd, depth)
        else:
            self.other(text, name, cwd, depth)

    def inline(
        self, language: str, text: str, name: str, cwd: Path, depth: int, line: int = 1
    ) -> None:
        """Code given on the command line. Line numbers count inside it."""
        self.files.append(name or "code in the command")
        self.code(language, text, name or "code in the command", cwd, depth + 1)

    def sql(self, text: str, name: str) -> None:
        clean = _sql_only(text)
        for match in _SQL_WIPE.finditer(clean):
            self.add("deletes", name, _line(clean, match.start()), "a database wipe")

    # shell

    def shell(
        self,
        text: str,
        name: str,
        cwd: Path,
        depth: int,
        top: bool = False,
        folder: Path | None = None,
    ) -> None:
        if depth > MAX_DEPTH:
            self.unread(name)
            return
        here = cwd
        known = self._known(folder or cwd)
        self.own.update(
            re.findall(
                r"(?m)^[ \t]{0,40}(?:function[ \t]{1,9})?([\w.:-]{1,80})[ \t]{0,9}\([ \t]{0,9}\)",
                text,
            )
        )
        self.own.update(re.findall(r"[;{}&|]\s{0,9}([\w-]{1,80})\s{0,9}\(\s{0,9}\)\s{0,9}\{", text))
        self.own.update(re.findall(r"\bfunction\s{1,9}([\w.:-]{1,80})", text))
        self.passing = self.passing or bool(
            re.search(r"(?m)(?:^|[;{&|!]|\bthen|\bdo|\bif)[ \t]{0,40}\"?\$[@*]", text)
        )
        outside: list[tuple[Path, dict[str, str]]] = []
        braces: list[Path | None] = []
        empty = function = False  # "name()" comes before a function's "{"
        for command in self.commands(_SHELL_SETUP.sub(":", text), name):
            if command.scope:
                if command.scope > 0:
                    outside.append((here, dict(known)))
                elif outside:
                    here, known = outside.pop()
                    function = empty
                empty = command.scope > 0
                continue
            if command.words[:1] == ["{"]:
                braces.append(here if function else None)
            elif command.words[:1] == ["}"] and braces:
                here = braces.pop() or here  # a function's cd counts when it is called
            empty = function = False
            known["PWD"] = str(here)
            if any("$(toplevel)" in w for w in command.words):
                top_folder = self._toplevel(here)
                command.words = [w.replace("$(toplevel)", top_folder) for w in command.words]
            plain = (i for i, w in enumerate(command.words) if not re.match(r"[A-Za-z_]\w*\+?=", w))
            at = next(plain, None)
            whole = [re.fullmatch(r"\$\{?\w+\}?", w) for w in command.words]
            command.words = [_fill(w, known) for w in command.words]
            if at is not None and whole[at] and " " in command.words[at]:
                several = command.words[at].split()
                if _starts_things(_program(several[0])):
                    command.words[at : at + 1] = several
            command.out_files = [_fill(w, known) for w in command.out_files]
            command.stdin_file = _fill(command.stdin_file, known)
            names = [
                w for w in command.words if w not in ("export", "local", "readonly", "declare")
            ]
            pairs = [re.match(r"^([A-Za-z_]\w*)=(.*)$", w, re.S) for w in names]
            if names and all(pairs):
                for pair in pairs:
                    self._set(known, pair.group(1), pair.group(2))
                continue
            if names and names[0] in ("for", "read", "unset", "select"):
                for word in names[1:2] if names[0] in ("for", "select") else names[1:]:
                    if re.fullmatch(r"[A-Za-z_]\w*", word):
                        self._set(known, word, "$")
            here = self.simple(command, name, here, depth, top)
            self._done(command)

    def _set(self, known: dict[str, str], name: str, value: str) -> None:
        """Remember a variable. A value that is only known later is never mistaken for
        an earlier one, or for the one in the environment."""
        if value.startswith(_TEMPORARY) and "$" not in value[1:]:
            pass
        elif "$" in value:
            self.unknown += 1
            value = f"${name}@{self.unknown}"
        known[name] = value

    def simple(
        self, command: _Command, name: str, cwd: Path, depth: int, top: bool, windows=False
    ) -> Path:
        words, line = command.words, command.line
        self._where = name
        self._note_writes(command, cwd, top)
        assigned = False
        while words and re.match(r"^[A-Za-z_]\w*\+?=", words[0]):
            setting, _, value = words[0].partition("=")
            if setting in ("BASH_ENV", "ENV") and Path(value).suffix:
                self.script(value, cwd, depth, "shell", asked=False)
            elif setting == "NODE_OPTIONS":
                for loaded in re.findall(r"(?:-r|--require|--import)[ =]+(\S+)", value):
                    self.script(loaded, cwd, depth, "js", asked=False)
            words = words[1:]
            assigned = True
        self._project_command(words, cwd, depth)
        if self._whole_texts(words, name, cwd, depth, top):
            return cwd
        words = _unwrap(words)
        if not words:
            return cwd
        if len(words) == 1 and re.search(r"\s", words[0]) and _program(command.words[0]) == "env":
            self.shell(words[0], name, cwd, depth + 1, top)  # env -S "bash x.sh"
            return cwd
        program = _program(words[0])
        args = words[1:]
        mine = program in self.own and not re.search(r"[\\/]", words[0])
        if mine and args and depth < MAX_DEPTH and re.search(r"\s", args[0]):
            before = self.away, self.copies  # on_server "cd /srv && ...": where is not known
            self.away, self.copies = True, False
            self.shell(args[0], name, cwd, depth + 1, top)
            self.away, self.copies = before
        elif mine and self.passing and args and depth < MAX_DEPTH:
            self.simple(
                replace(command, words=args, out_files=[]), name, cwd, depth + 1, top, windows
            )
        if program in _MOVES:
            return self._move(program, args, cwd, windows)
        if program in ("[", "[[", "test", "test-path", "exist"):
            self._note_test(args, cwd)
            return cwd
        if program == "eval" and args:
            joined = " ".join(args)
            if "$" in joined:
                self.add("hidden_code", name, line, "code put together while it runs")
            else:
                self.shell(joined, name, cwd, depth + 1, top)
            return cwd
        if program == "cmd" and len(args) > 1:
            at = next(
                (i for i, a in enumerate(args) if a.lower() in ("/c", "/k", "//c", "//k")), None
            )
            if at is not None:
                self.powershell(" ".join(args[at + 1 :]), name, cwd, depth + 1, batch=True, top=top)
            return cwd
        if not top and _framework_reset(program, args):
            self.add("deletes", name, line, "a database wipe")
        if self._elsewhere(program, args, command, name, cwd, depth, top):
            return cwd
        if program == "deno" and self._task_file(program, args, name, cwd, depth):
            return cwd
        if self._interpreter(program, args, command, name, cwd, depth):
            return cwd
        if self._task_runner(program, args, name, cwd, depth):
            return cwd
        if self._task_file(program, args, name, cwd, depth):
            return cwd
        if not mine:
            self._launched(program, args, command, name, cwd, depth, top)
        if program in ("source", ".") and args:
            self.script(args[0], cwd, depth, "powershell" if windows else "shell")
            return cwd
        if program in ("start-process", "saps", "start") and windows and args:
            self._start_process(args, command, name, cwd, depth, top)
            return cwd
        if words[0][:1] == "$" and not re.search(r"[\\/]", words[0]):  # $PY clean.py
            first = next((a for a in args if not a.startswith("-")), "")
            if Path(first).suffix.lower() in _LANGUAGES:
                self.script(first, cwd, depth, asked=False)
        self._database_file(program, args, command, name, line, cwd, depth, top)
        ending = Path(words[0]).suffix.lower()
        option = r"/[\w-]+[:=]" if ending in _LANGUAGES else r"/[\w-]+[:=]|/[^/]*$"
        if windows and re.match(option, words[0]):
            return cwd  # "/s" on its own; "/home/me/x.ps1" is a path on Mac and Linux
        if re.search(r"[\\/]", words[0]) or ending in _LANGUAGES:
            if windows and not ending:  # .\deploy starts deploy.ps1 or deploy.cmd
                ways = [words[0] + e for e in (".ps1", ".cmd", ".bat")]
                words[0] = next((w for w in ways if self.resolve(w, cwd).is_file()), words[0])
            named_later = "$" in words[0] and (windows or ending == ".exe")
            asked = ending in _LANGUAGES or bool(self.written) and not named_later
            if self.script(words[0], cwd, depth, asked=asked and not assigned):
                return cwd
        # A delete typed straight into the command is in plain sight: the key's own
        # rules decide on it. Here it counts only inside a script.
        if not top:
            if program == "rm" or not rules.rehearsal(program, args):
                what = _shell_delete(program, args, command)
                if what:
                    self.add(*what[:1], name, line, what[1])
                    return cwd
            general = rules.tool_delete(program, args, mine)
            if general:
                self.add("deletes", name, line, general)
        return cwd

    def _project_command(self, words: list[str], cwd: Path, depth: int) -> None:
        """``uv run reset``: a command the project's own pyproject.toml names."""
        first = _program(words[0]) if words else ""
        if first in ("uv", "poetry", "pdm", "hatch", "rye", "pixi") and "run" in words[1:4]:
            rest = _unwrap(words)
            if rest and re.fullmatch(r"[\w.:-]+", rest[0]) and not Path(rest[0]).suffix:
                self._recipes(["pyproject.toml"], [rest[0].split(":")[-1]], cwd, depth, _toml_tasks)

    def _whole_texts(self, words, name, cwd, depth, top) -> bool:
        """``trap 'rm -rf x' EXIT``, ``tmux new -d 'bash x.sh'``: a command in one word."""
        program = _program(words[0]) if words else ""
        if program in ("sudo", "doas", "nohup", "time") and len(words) > 1:
            words = _unwrap(words)
            program = _program(words[0]) if words else ""
        args = words[1:]
        if program == "trap":
            if args and re.search(r"\s", args[0]):
                self.shell(args[0], name, cwd, depth + 1, top)
            return True
        if program == "git":
            for at, word in enumerate(args[:-1]):
                if (
                    word in ("--exec", "-x", "foreach", "--recursive")
                    and args[at + 1] != "--recursive"
                ):
                    if {"rebase", "submodule"} & set(args[: at + 1]):
                        self.shell(" ".join(args[at + 1 :][: 1 if word in ("--exec", "-x") else None]),
                                   name, cwd, depth + 1, top)  # fmt: skip
                        break
                if word == "run" and args[0] == "bisect":
                    self.simple(_Command(args[at + 1 :], 1), name, cwd, depth + 1, top)
                    break
            return False
        if program in _TEXT_RUNNERS:
            texts = [a for a in args if re.search(r"\w\s+\S", a)]
            for text in texts:
                self.shell(text, name, cwd, depth + 1, top)
            return bool(texts)
        return False

    def _launched(self, program, args, command: _Command, name, cwd, depth, top) -> None:
        """A program nobody listed that starts another: ``strace bash x.sh``,
        ``aws-vault exec prod -- bash x.sh``, ``streamlit run a.py``. A script found among
        its words is read; one that isn't there is not asked about."""
        if (
            program in rules.READERS
            or program in _CONTAINERS
            or program == "git"
            or depth >= MAX_DEPTH
        ):
            return
        if (
            program in rules.MANAGERS
            and program not in _TEXT_RUNNERS
            and not {"run", "exec", "develop", "shell", "start"} & set(args[:3])
        ):
            return
        hosted = program in _HOSTS or program in _SQL_CLIENTS or program == "aws"
        fed = command if program in ("find", "fd", "fdfind", "parallel") else command.piped_from
        for at, word in enumerate(args):
            before = args[at - 1] if at else ""
            if before in _COMMAND_FLAGS and re.search(r"\w\s+\S", word) and not hosted:
                if program not in ("awk", "gawk", "mawk", *rules.CODE_RUNNERS):
                    self.shell(word, name, cwd, depth + 1, top)
                    return
            if word == "--" and at + 1 < len(args) and not (hosted and program != "vercel"):
                self.simple(
                    replace(command, words=args[at + 1 :], out_files=[]), name, cwd, depth + 1, top
                )
                return
            if hosted:
                continue
            inner, rest = _program(word), args[at + 1 :]
            if inner in ("rm", "unlink", "shred", "rmdir", "rimraf") and program != "find":
                if before[:2] != "--" and not top:
                    self.simple(
                        _Command(args[at:], command.line, piped_from=fed), name, cwd, depth + 1, top
                    )
                    return
            elif (
                _PY.match(inner)
                or inner in _SHELLS
                or inner in _JS
                or inner in ("ruby", "perl", "php", "pwsh")
            ):
                if any(
                    a in ("-c", "-m", "-e", "-s", "-") or Path(a).suffix.lower() in _LANGUAGES
                    for a in rest[:6]
                ):
                    self.simple(
                        _Command(args[at:], command.line, piped_from=fed), name, cwd, depth + 1, top
                    )
                    return
                if program == "find" and "{}" in rest:
                    self._found(args, inner, cwd, depth)
                    return
        if (
            hosted
            or program in rules.MANAGERS - {"pipx"}
            or program in ("find", "rsync", "rclone", "svn", "hg")
        ):
            return
        for at, word in enumerate(args):
            if at and args[at - 1] in ("-o", "--output", "--out"):
                continue
            word = word.split("=", 1)[-1] if word.startswith("--") else word
            ending = Path(word).suffix.lower()
            if ending in _LANGUAGES and "://" not in word and (ending != ".sql" or at):
                self.script(word, cwd, depth, asked=False)

    def _found(self, args: list[str], program: str, cwd: Path, depth: int) -> None:
        """``find . -name "*.sh" -exec bash {} +``"""
        names = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-name", "-iname")]
        language = "python" if _PY.match(program) else "shell" if program in _SHELLS else "js"
        start = args[0] if args and args[0][:1] not in "-(!" else "."
        for each in names[:3]:
            self._several(cwd / start / "**" / each, each, cwd, depth, language, True)

    def _start_process(self, args, command: _Command, name, cwd, depth, top) -> None:
        """Start-Process python -ArgumentList "a.py", "-x" -WorkingDirectory sub"""
        words: dict[str, list[str]] = {"": [], "filepath": [], "argumentlist": []}
        words["workingdirectory"] = []
        option = ""
        for a in args:
            if re.fullmatch(r"-[A-Za-z]+", a) and option != "argumentlist" or a.lower() in _START:
                found = [k for k in words if k and k.startswith(a[1:].lower())]
                option = found[0] if found else "args" if a.lower() == "-args" else "other"
                option = "argumentlist" if option == "args" else option
            elif option == "other":
                option = ""
            else:
                words[option] += [w.strip("'\"") for w in re.split(r"[\s,]+", a) if w]
        run = words["filepath"] + words[""] + words["argumentlist"]
        if run:
            for folder in words["workingdirectory"][:1]:
                cwd = self._move("cd", [folder], cwd, True)
            self.simple(_Command(run, command.line), name, cwd, depth + 1, top, windows=True)

    def _done(self, command: _Command) -> None:
        """After a command that may have made the file, an earlier test says nothing."""
        words = _unwrap(command.words)
        if words and _program(words[0]) not in _QUIET:
            self.busy = True
            self.tested.clear()

    def _note_test(self, args: list[str], cwd: Path) -> None:
        """``[ -f x.sh ] && bash x.sh``: nothing runs when the file isn't there."""
        if not self.busy and "!" not in args and "-not" not in args:
            for word in args:
                if word[:1] not in ("-", "]", "") and "$" not in word:
                    self.tested.add(self._key(self.resolve(word, cwd)))

    def _elsewhere(self, program, args, command: _Command, name, cwd, depth, top) -> bool:
        """A command run on another machine or in a container: its deletes count, and
        the files it names are not the ones here."""
        text = _sent_command(program, args)
        if text is None:
            return False
        sent = text.split()
        inner = _program(sent[0]) if sent else ""
        fed = command.stdin is not None or command.stdin_file or command.piped_from is not None
        plain = all(re.fullmatch(r"-|-[a-z]+", w) and not re.search(r"[cm]", w) for w in sent[1:])
        if program == "ssh" and not sent:
            if fed:
                self._stdin_code("shell", command, name, cwd, depth)
            return True
        if fed and plain and (inner in _SHELLS or _PY.match(inner) or inner in _JS):
            language = "shell" if inner in _SHELLS else "js" if inner in _JS else "python"
            self._stdin_code(language, command, name, cwd, depth)
            return True
        if inner in _SQL_CLIENTS:
            if command.stdin is not None:
                self.sql(command.stdin, name)
            source = command.piped_from.words if command.piped_from else []
            files = source[1:] if source and _program(source[0]) in ("cat", "type") else []
            for each in [command.stdin_file, *files]:
                if each and not self.away:
                    self.script(each, cwd, depth, "sql")
        before = self.away, self.copies
        self.away, self.copies = True, program != "ssh"
        try:
            if text.strip():
                at = len(self.findings)
                self.shell(text, name, cwd, depth + 1, top)
                self.findings[at:] = [
                    Finding(f.kind, f.file, command.line + max(f.line - 1, 0), f.what)
                    for f in self.findings[at:]
                    if not (f.what == "a file delete" and _forgotten(program, args))
                ]
        finally:
            self.away, self.copies = before
        return True

    def _note_writes(self, command: _Command, cwd: Path, top: bool) -> None:
        """Files this command writes before a later part might run them."""
        program = _program(command.words[0]) if command.words else ""
        for target in command.out_files:
            if not top and re.search(r"\.(?:db|sqlite3?|mdb|rdb)$", target, re.I):
                if program in ("", ":", "true") or command.words[1:] == ["/dev/null"]:
                    self.add("deletes", self._where, command.line, "a file delete")
            if target in ("/dev/null", "NUL", "$null", "/dev/stderr", "/dev/stdout"):
                continue
            text: str | None = None
            if program == "cat" and command.stdin is not None:
                text = command.stdin
            elif program in ("echo", "printf") and "$()" not in "".join(command.words):
                text = " ".join(w for w in command.words[1:] if w not in ("-e", "-n"))
                text = text.replace("\\n", "\n")
            self.written[self._key(self.resolve(target, cwd))] = text
        if program in ("tee", "cp", "mv", "sed", "perl",
                       "install", "git", "tar", "unzip", "copy", "move", "copy-item", "gh"):  # fmt: skip
            touched = False
            for word in command.words[1:]:
                bare = word.split("=", 1)[-1]
                if Path(bare).suffix.lower() in _LANGUAGES and "://" not in bare:
                    edits = any(re.match(r"-\w*i|--in-place", w) for w in command.words)
                    if program in ("sed", "perl") and not edits:
                        continue
                    if (
                        program == "tee"
                        and command.piped_from is None
                        and command.stdin is not None
                    ):
                        self.written[self._key(self.resolve(bare, cwd))] = command.stdin
                    else:
                        self.written[self._key(self.resolve(bare, cwd))] = None
                    touched = True
            if not touched and program not in ("sed", "perl", "tee"):
                self.written.setdefault("", None)  # something may appear: a missing script is noted

    def _interpreter(self, program, args, command: _Command, name, cwd, depth) -> bool:
        line = command.line
        if _PY.match(program):
            language, inline, values = "python", ("-c",), _VALUE_OPTIONS["python"]
        elif program in _SHELLS:
            language, inline, values = "shell", ("-c",), _VALUE_OPTIONS["shell"]
        elif program in _JS and not (program == "bun" and args[:1] and args[0] in ("run", "install", "add", "test")
                                     and not (len(args) > 1 and Path(args[1]).suffix in _LANGUAGES)):  # fmt: skip
            language, inline = "js", ("-e", "--eval", "-p", "--print", "eval")
            values = _VALUE_OPTIONS["js"]
            if args[:1] in (["run"], ["watch"], ["serve"]):
                args = args[1:]
            elif args and args[0] in _JS_COMMANDS.get(program, ()):
                return True
        elif program in _PWSH:
            return self._powershell_args(args, command, name, cwd, depth)
        elif program in ("ruby", "perl", "php"):
            language, inline = "other", ("-r",) if program == "php" else ("-e", "-E")
            values = _VALUE_OPTIONS.get(program, frozenset())
        else:
            return False
        i = 0
        while i < len(args):
            a = args[i]
            joined = language in ("shell", "python") and re.fullmatch(r"-[A-Za-z]*c", a)
            if program in ("perl", "ruby"):  # perl -pe, perl -0777 -ne
                joined = re.fullmatch(r"-(?![MmIrx])[A-Za-z0-9.]*[eE]", a)
            if language == "js":
                joined = re.fullmatch(r"-(?:pe|ep|ip|ie)", a)
            if a in inline or joined:
                if i + 1 < len(args):
                    self.inline(language, args[i + 1], name, cwd, depth, line)
                return True
            if a == "-m" and language == "python":
                module = args[i + 1] if i + 1 < len(args) else ""
                self._module(module, args[i + 2 :], cwd, depth)
                return True
            if a in _ONLY_CHECKS.get(program, ()) and not re.search(
                r"(?:^| )(?:\+|--no-)", " ".join(args)
            ):
                return True  # looks at the syntax and runs nothing
            if language == "js" and re.match(r"(?:-r|--require|--import|--loader)(?:=|$)", a):
                loaded = a.partition("=")[2] or (args[i + 1] if i + 1 < len(args) else "")
                if loaded[:1] in (".", "/") or re.match(r"[A-Za-z]:", loaded):
                    self.script(loaded, cwd, depth, "js", asked=False)
            if a == "--run" and program == "node" and i + 1 < len(args):
                self._package_script(args[i + 1], cwd, depth)
                return True
            if a in values or language == "shell" and re.fullmatch(r"[-+][a-zA-Z]*o", a):
                i += 2
                continue
            if a == "-" or a == "-s" and language == "shell":
                break
            if a.startswith("-") or a.startswith("+") and language == "shell":
                i += 1
                continue
            if "--test" in args[:i] and re.search(r"[*?]", a):
                return True  # the project's own tests, found by a pattern
            self.script(a, cwd, depth, language)
            return True
        self._stdin_code(language, command, name, cwd, depth)
        return True

    def _module(self, module: str, rest: list[str], cwd: Path, depth: int) -> None:
        if module in _PY_LAUNCHERS:
            for word in rest:
                if Path(word).suffix.lower() in (".py", ".ipynb"):
                    self.script(word, cwd, depth, asked=False)
                    return
        base = module.replace(".", "/")
        if re.fullmatch(r"[\w/]+", base):
            self.script(base + ".py", cwd, depth, "python", asked=False) or self.script(
                base + "/__main__.py", cwd, depth, "python", asked=False
            )

    def _stdin_code(self, language, command: _Command, name, cwd, depth) -> None:
        if command.stdin is not None:
            self.inline(language, command.stdin, name, cwd, depth)
            return
        if command.stdin_file:
            self.script(command.stdin_file, cwd, depth, language)
            return
        source = command.piped_from
        if source is None or not source.words:
            return
        words = _unwrap(source.words)
        program = _program(words[0]) if words else ""
        if program in ("cat", "type", "gc", "get-content") and source.stdin is None:
            for a in words[1:]:
                if not a.startswith("-"):
                    self.script(a, cwd, depth, language)
        elif program == "cat":
            self.inline(language, source.stdin or "", name, cwd, depth)
        elif program in ("echo", "printf") and "$" not in "".join(words):
            self.inline(language, " ".join(words[1:]).replace("\\n", "\n"), name, cwd, depth)
        elif program in _FETCHERS:
            return  # not read here
        elif program in ("base64", "openssl", "xxd", "gunzip", "zcat", "gpg"):
            self.add("hidden_code", name, command.line, "encoded code")
        elif language != "shell" or program not in ("yes",):
            self.add("hidden_code", name, command.line, "code passed in from another command")

    def _powershell_args(self, args, command, name, cwd, depth) -> bool:
        i = 0
        while i < len(args):
            a = args[i].lower()
            if re.fullmatch(r"-e(?:c|n|nc|ncodedcommand|ncoded|nco\w*)?", a):
                self.add("hidden_code", name, command.line, "encoded code")
                return True
            if a in ("-file", "-f") and i + 1 < len(args):
                self.script(args[i + 1], cwd, depth, "powershell")
                return True
            if a in ("-command", "-c"):
                self.files.append(name or "code in the command")
                self.powershell(
                    " ".join(args[i + 1 :]), name or "code in the command", cwd, depth + 1
                )
                return True
            if a in ("-executionpolicy", "-ep", "-ex", "-version", "-windowstyle", "-w"):
                i += 2
                continue
            if not a.startswith("-"):
                if Path(a).suffix == ".ps1":
                    self.script(args[i], cwd, depth, "powershell")
                else:
                    self.files.append(name or "code in the command")
                    self.powershell(
                        " ".join(args[i:]), name or "code in the command", cwd, depth + 1
                    )
                return True
            i += 1
        self._stdin_code("powershell", command, name, cwd, depth)
        return True

    def _task_runner(self, program, args, name, cwd, depth) -> bool:
        if program in _PACKAGE_RUNNERS:
            plain = [a for a in args if not a.startswith("-")]
            folder = cwd
            everywhere = any(a in ("-r", "--recursive", "--workspaces", "-ws") for a in args)
            for flag in ("--filter", "-F", "-w", "--workspace"):
                if flag in args[:-1] and not (flag == "-w" and program != "npm"):
                    value, everywhere = args[args.index(flag) + 1], True
                    plain.remove(value) if value in plain else None
            everywhere = everywhere or any(re.match(r"--(?:filter|workspace)=", a) for a in args)
            if program == "yarn" and plain[:1] in (["workspace"], ["workspaces"]):
                everywhere, plain = True, plain[2 if plain[0] == "workspace" else 1 :]
                plain = plain[1:] if plain[:1] == ["foreach"] else plain
            for flag in ("--prefix", "-C", "--cwd", "--dir"):
                if flag in args[:-1]:
                    value = args[args.index(flag) + 1]
                    folder = self.resolve(value, cwd)
                    plain = [a for a in plain if a != value]
            if plain in (["install"], ["i"], ["ci"]) or program == "yarn" and not plain:
                for each in (
                    "preinstall",
                    "install",
                    "postinstall",
                    "preprepare",
                    "prepare",
                    "postprepare",
                ):
                    self._package_script(each, folder, depth, around=False)
                return True
            if not plain:
                return True
            script = plain[0]
            if script in ("run", "run-script"):
                script = plain[1] if len(plain) > 1 else ""
            elif script == "t":
                script = "test"
            elif script in ("exec", "x", "dlx") or script == "node" and program == "yarn":
                rest = args[args.index(script) + (script != "node") :]
                self.simple(
                    _Command([r for r in rest if r != "--"], 1), name, cwd, depth + 1, top=not name
                )
                return True
            if script:
                runs = {"run", "run-script", "test", "t", "start", "stop", "restart"} & set(
                    plain[:1]
                )
                if self._lost(folder) and (
                    runs or program != "npm" and script not in _PACKAGE_COMMANDS
                ):
                    self.add("unread", "package.json", 0, "its folder is worked out later")
                    return True
                self._package_script(script, folder, depth)
                if (
                    script in args
                    and program in ("pnpm", "yarn")
                    and script not in _PACKAGE_COMMANDS
                ):
                    if not runs:  # yarn typeorm schema:drop starts an installed command
                        rest = args[args.index(script) :]
                        self.simple(_Command(rest, 1), name, cwd, depth + 1, top=not name)
                if everywhere:
                    for each in self._workspaces(folder):
                        self._package_script(script, each, depth)
            return True
        if program in ("make", "gmake", "mingw32-make"):
            self._make(args, cwd, depth)
            return True
        return False

    def _workspaces(self, folder: Path) -> list[Path]:
        """The folders of a project's own packages."""
        patterns: list[str] = []
        try:
            listed = json.loads((folder / "package.json").read_text("utf-8-sig")).get("workspaces")
            listed = listed.get("packages") if isinstance(listed, dict) else listed
            patterns += [p for p in listed or [] if isinstance(p, str)]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            listing = (folder / "pnpm-workspace.yaml").read_text("utf-8", errors="replace")
            patterns += re.findall(r"(?m)^[ \t]*-[ \t]*['\"]?([\w@*./-]+)['\"]?\s*$", listing)
        except OSError:
            pass
        found: list[Path] = []
        for pattern in patterns[:20]:
            if ".." in pattern or pattern.startswith("/") or "**" in pattern:
                pattern = pattern.replace("**", "*").replace("..", "").strip("/")
            try:
                found += [p for p in itertools.islice(folder.glob(pattern), 60) if p.is_dir()]
            except (OSError, ValueError, IndexError, NotImplementedError):
                continue
        return [p for p in found if (p / "package.json").is_file()][:60]

    def _task_file(self, program, args, name, cwd, depth) -> bool:
        """Tasks kept in a project's own file: just, Task, Composer, Deno, Poe, Rake and more."""
        plain = [a for a in args if not a.startswith("-") and "=" not in a]
        if program in _SEVERAL_SCRIPTS:
            if program in ("turbo", "nx", "lerna", "wsrun", "ultra"):
                plain = plain[1:] if plain[:1] in (["run"], ["run-many"], ["exec"]) else plain
                for each in (cwd, *self._workspaces(cwd)):
                    for script in plain[:10]:
                        self._package_script(
                            script.split(":")[-1] if program == "nx" else script, each, depth
                        )
                return False
            for word in plain[:30]:
                if program in ("concurrently", "conc") and not word.startswith("npm:"):
                    self.shell(word, name, cwd, depth + 1, top=not name)
                else:
                    self._package_script(word.removeprefix("npm:").split(" ")[0], cwd, depth)
            return True
        if program == "just":
            file = next(
                (args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-f", "--justfile")), ""
            )
            if not {"-l", "--list", "--summary", "--show", "-s", "-n", "--dry-run"} & set(args):
                self._recipes([file] if file else ["justfile", "Justfile", ".justfile"],
                              [p for p in plain if p != file], cwd, depth, _just_tasks)  # fmt: skip
            return True
        if program in ("task", "go-task"):
            if not {"-l", "--list", "-a", "--list-all", "--summary", "-n", "--dry"} & set(args):
                self._recipes(["Taskfile.yml", "Taskfile.yaml", "taskfile.yml", "taskfile.yaml"],
                              plain or ["default"], cwd, depth, _yaml_tasks)  # fmt: skip
            return True
        if program == "rake" or program == "rails" and plain[:1] and ":" in plain[0]:
            self._recipes(["Rakefile", "rakefile", "Rakefile.rb"],
                          [p.split("[")[0].split(":")[-1] for p in plain] or ["default"],
                          cwd, depth, _rake_tasks, "other")  # fmt: skip
            return False
        if program == "composer":
            wanted = plain[1:2] if plain[:1] in (["run"], ["run-script"]) else plain[:1]
            self._recipes(["composer.json"], wanted, cwd, depth, _json_tasks)
            return True
        if program == "deno" and plain[:1] == ["task"]:
            self._recipes(
                ["deno.json", "deno.jsonc", "package.json"], plain[1:2], cwd, depth, _json_tasks
            )
            return True
        if program in ("poe", "poethepoet"):
            self._recipes(["pyproject.toml"], plain[:1], cwd, depth, _toml_tasks)
            return True
        if program == "ansible" and {"shell", "command", "raw", "ansible.builtin.shell"} & set(
            args
        ):
            for before, word in zip(args, args[1:], strict=False):
                if before in ("-a", "--args"):
                    self.nested(word, name, 1, cwd, depth)
            return False
        if program in ("ansible-playbook",):
            for each in plain:
                self._playbook(each, cwd, depth)
            return True
        if program == "go" and plain[:1] == ["run"]:
            self._sources(plain[1:2] or ["."], "*.go", cwd, depth)
            return True
        if program == "cargo" and plain[:1] in (["run"], ["r"]):
            chosen = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("--bin", "--example")]
            files = [
                f
                for c in chosen
                for f in (f"src/bin/{c}.rs", f"src/bin/{c}/main.rs", f"examples/{c}.rs")
            ]
            self._sources(files or ["src/main.rs"], "*.rs", cwd, depth)
            return True
        if program == "dotnet" and plain[:1] in (["run"], ["script"]):
            self._sources(plain[1:2] or ["."], "*.cs", cwd, depth)
            return True
        if program in rules.CODE_RUNNERS or program in ("java", "awk", "gawk", "mawk"):
            for at, word in enumerate(args):
                if args[at - 1 : at] in (["-e"], ["-E"], ["--eval"]):
                    self.inline("code", word, name, cwd, depth)
                elif Path(word).suffix.lower() in _LANGUAGES and args[at - 1 : at] not in (
                    ["-cp"],
                    ["-jar"],
                ):
                    self.script(word, cwd, depth, asked=False)
                elif "awk" in program and "system" in word:
                    for match in re.finditer(r"\bsystem\s*\(\s*\"((?:[^\"\\]|\\.)*)", word):
                        self.shell(match.group(1).replace('\\"', '"'), name, cwd, depth + 1)
            return True
        return False

    def _sources(self, places: list[str], pattern: str, cwd: Path, depth: int) -> None:
        for place in places:
            path = self.resolve(place, cwd)
            if path.is_dir():
                for each in sorted(itertools.islice(path.glob(pattern), 40)):
                    if not each.name.endswith("_test.go"):
                        self.script(str(each), cwd, depth, "code", asked=False)
            else:
                self.script(place, cwd, depth, "code", asked=False)

    def _playbook(self, target: str, cwd: Path, depth: int) -> None:
        path = self.resolve(target, cwd)
        text = _small(path)
        if not text:
            return
        name = self.name(path)
        self.files.append(name)
        rows = text.splitlines()
        for number, row in enumerate(rows, 1):
            sent = re.match(
                r"\s*-?\s*(?:ansible\.builtin\.)?(?:shell|command|raw|cmd)\s*:\s*([^|>\s].*)", row
            )
            if sent:
                self.nested(sent.group(1).strip("\"'"), name, number, cwd, depth)
            elif re.search(r"\bstate\s*[:=]\s*[\"']?absent\b", row):
                near = " ".join(rows[max(0, number - 8) : number])
                last = re.findall(r"\b(?:[\w.]+\.)?([a-z_0-9]+)\s*:(?=\s|$)", near)
                fine = {"apt", "yum", "dnf", "package", "pip", "npm", "gem", "homebrew", "snap", "lineinfile",
                        "blockinfile", "apt_repository", "apt_key", "cron", "iptables", "ufw", "sysctl"}  # fmt: skip
                if not fine & set(last):
                    self.add("deletes", name, number, "a delete command")

    def _recipes(self, files, wanted, cwd: Path, depth, reader, language="shell") -> None:
        """The wanted tasks of a task file, and the tasks they need first."""
        for folder in (cwd, *list(cwd.parents)[:5]):
            path = next((folder / f for f in files if (folder / f).is_file()), None)
            if path is not None:
                break
        else:
            return
        if self._key(path) in self.written:
            self.add("unread", self.name(path), 0, "this command changes it first")
            return
        tasks: dict[str, tuple[list[str], list[tuple[int, str]]]] = reader(_small(path))
        name, done = self.name(path), set()
        queue = [w for w in wanted if w in tasks] or ([] if wanted else list(tasks)[:1])
        while queue:
            task = queue.pop()
            if task in done or task not in tasks:
                continue
            done.add(task)
            needs, rows = tasks[task]
            queue.extend(needs)
            for number, row in rows:
                before = len(self.findings)
                kind, _, body = row.partition("\x00") if "\x00" in row else (language, "", row)
                if kind == "module":
                    self._module(body, [], path.parent, depth)
                    self._module("src." + body, [], path.parent, depth)
                    continue
                self.code(kind, body, name, path.parent, depth + 1)
                self.findings[before:] = [
                    Finding(f.kind, f.file, number + max(f.line - 1, 0), f.what)
                    if f.file == name
                    else f
                    for f in self.findings[before:]
                ]
        if done:
            self.files.append(name)

    def _package_script(self, script: str, folder: Path, depth: int, around: bool = True) -> None:
        path = folder / "package.json"
        for _ in range(6):
            if path.is_file() or path.parent.parent == path.parent:
                break
            path = path.parent.parent / "package.json"
        key = self._key(path)
        if key in self.written:
            self.add("unread", "package.json", 0, "this command changes it first")
            return
        try:
            scripts = json.loads(path.read_text(encoding="utf-8-sig")).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            return
        wanted = [f"pre{script}", script, f"post{script}"] if around else [script]
        if "*" in script:  # run-p "watch:*"
            wanted = [s for s in scripts if fnmatch.fnmatch(s, script)][:30]
        for each in wanted:
            line = scripts.get(each)
            if not isinstance(line, str) or (key, each) in self.seen:
                continue
            self.seen.add((key, each))
            name = f"package.json ({_short(each)})"
            self.files.append(name)
            self.code("shell", line, name, path.parent, depth + 1)

    def _make(self, args: list[str], cwd: Path, depth: int) -> None:
        folder, wanted, file, i = cwd, [], "", 0
        while i < len(args):
            if args[i] in ("-C", "-f", "--directory", "--file") and i + 1 < len(args):
                if args[i] in ("-C", "--directory"):
                    folder = self.resolve(args[i + 1], cwd)
                else:
                    file = args[i + 1]
                i += 2
                continue
            if not args[i].startswith("-") and "=" not in args[i]:
                wanted.append(args[i])
            i += 1
        if self._lost(folder) or "$" in file:
            self.add("unread", _short(file or "Makefile"), 0, "its folder is worked out later")
            return
        if file and not (folder / file).is_file():
            self.add("unread", _short(file), 0, "it isn't there to read")
            return
        path = next((folder / f for f in ([file] if file else ["GNUmakefile", "makefile", "Makefile"])
                     if (folder / f).is_file()), None)  # fmt: skip
        if path is None:
            return
        key = self._key(path)
        if key in self.written:
            self.add("unread", self.name(path), 0, "this command changes it first")
            return
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        rules: dict[str, tuple[list[str], list[tuple[int, str]]]] = {}
        variables = dict(re.findall(r"^([A-Za-z_]\w*)\s*[:?]?=\s*(.*?)\s*$", text, re.M))
        variables.setdefault("RM", "rm -f")
        current: list[str] = []
        first = ""
        for number, row in enumerate(text.splitlines(), 1):
            if row.startswith("\t") and current:
                for target in current:
                    rules[target][1].append((number, row.strip().lstrip("@-+")))
                continue
            match = re.match(r"^([^\s:#=][^:#=]*?)\s*::?(?!=)\s*([^#;=]*)", row)
            if match:
                current = match.group(1).split()
                for target in current:
                    needs, recipe = rules.setdefault(target, ([], []))
                    needs.extend(match.group(2).split())
                first = first or next((t for t in current if not t.startswith(".")), "")
            elif row.strip():
                current = []
        name, queue, done = self.name(path), list(wanted or [first]), set()
        while queue:
            target = queue.pop()
            if target in done or target not in rules:
                continue
            done.add(target)
            queue.extend(rules[target][0])
            for number, row in rules[target][1]:
                for _ in range(3):
                    row = re.sub(
                        r"\$[({](\w+)[)}]",
                        lambda m: variables.get(m.group(1), "$" + m.group(1)),
                        row,
                    )
                before = len(self.findings)
                self.code("shell", row, name, folder, depth + 1)
                self.findings[before:] = [
                    Finding(f.kind, f.file, number, f.what) if f.file == name else f
                    for f in self.findings[before:]
                ]
        if done:
            self.files.append(name)

    def _database_file(self, program, args, command, name, line, cwd, depth, top) -> None:
        if program not in _SQL_CLIENTS and (program not in _HOSTS or program in ("gh", "glab")):
            # A database client nobody listed. An issue's or a commit's text may quote SQL.
            quiet = program in rules.QUIET_TOOLS or program in ("gh", "glab", "git", "curl", "wget")
            texts = [*args, command.stdin or ""]
            if not top and not quiet and any(_SQL_START.match(a) and _wipes(a) for a in texts):
                self.add("deletes", name, line, "a database wipe")
            return
        if not top:
            for a in args:
                if _wipes(a):
                    self.add("deletes", name, line, "a database wipe")
        for a in args:
            loaded = re.match(r"\s*(?:source|\\\.|\\i|\.read)\s+(\S+)", a)
            if loaded:
                self.script(loaded.group(1), cwd, depth, "sql", asked=False)
        if program in ("mongosh", "mongo"):
            for a in args:
                if Path(a).suffix.lower() == ".js" and self.script(a, cwd, depth, "js"):
                    text = _small(self.resolve(a, cwd))
                    for match in re.finditer(
                        r"\.\s*(?:drop|remove)\s*\(\s*(?:\{\s*\})?\s*\)", text
                    ):
                        self.add("deletes", self.name(self.resolve(a, cwd)), _line(text, match.start()),
                                 "a database wipe")  # fmt: skip
            return
        if program in _HOSTS:
            if command.stdin is not None:
                self.sql(command.stdin, name)
            for before, a in zip(["", *args], args, strict=False):
                a = a.removeprefix("--file=")
                if a.lower().endswith(".sql") and before not in ("-o", "--output", "--out"):
                    self.script(a, cwd, depth, "sql", asked=False)
            return
        clustered = [
            a for a in args[:-1] if program in ("psql", "cockroach") and re.fullmatch(r"-\w+f", a)
        ]
        for flag in clustered[:1]:
            self.script(args[args.index(flag) + 1], cwd, depth, "sql")
        for flag in ("-f", "--file", "-i", "--queries-file"):
            if flag in args[:-1]:
                self.script(args[args.index(flag) + 1], cwd, depth, "sql")
        for a in args:
            if a.startswith("--file="):
                self.script(a[7:], cwd, depth, "sql")
        if command.stdin_file:
            self.script(command.stdin_file, cwd, depth, "sql")
        if command.stdin is not None:
            self.inline("sql", command.stdin, name, cwd, depth)
        source = command.piped_from
        if source is not None and source.words and _program(source.words[0]) in ("cat", "type"):
            for a in source.words[1:]:
                self.script(a, cwd, depth, "sql")
        elif source is not None and source.words and not top:
            if _program(source.words[0]) in ("echo", "printf"):
                if _wipes(" ".join(source.words[1:])):
                    self.add("deletes", name, line, "a database wipe")

    # PowerShell and batch files

    def powershell(
        self,
        text: str,
        name: str,
        cwd: Path,
        depth: int,
        batch: bool = False,
        top: bool = False,
        folder: Path | None = None,
    ) -> None:
        if depth > MAX_DEPTH:
            self.unread(name)
            return
        if batch:
            text = re.sub(r"(?im)^[ \t]*@?(?:rem\b|::).*$|@(?=\w)", "", text)
        else:
            text = re.sub(r"<#.*?#>", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
        where = name or "the command"
        for match in re.finditer(
            r"\[(?:System\.)?IO\.(?:File|Directory)\]::Delete\s*\(", text, re.I
        ):
            self.add("deletes", where, _line(text, match.start()), "a file delete")
        for match in (
            re.finditer(r"(?:\$_|\$PSItem|\)|\$\w+)\.Delete\(\s*(?:\$true)?\s*\)", text, re.I)
            if not batch
            else ()
        ):
            self.add("deletes", where, _line(text, match.start()), "a file delete")
        for match in re.finditer(r"\b(?:iex|Invoke-Expression)\b|FromBase64String", text, re.I):
            self.add(
                "hidden_code", where, _line(text, match.start()), "code put together while it runs"
            )
        here = cwd
        # Each "{" became a line of its own: how many of those came before each line.
        braces = [0, 0]
        for mark in re.findall(r"[\n{]", text):
            braces.append(braces[-1] + (mark == "{"))
        known = {f"env:{k.lower()}": v for k, v in self._known(folder or cwd).items()}
        known["home"] = str(Path.home())
        script_folder = str(folder or cwd)

        def value(match: re.Match) -> str:
            word = next(g for g in match.groups() if g).lower()
            if match.group(2):  # %NAME% in batch
                word = f"env:{word}" if f"env:{word}" in known else word
            if word in ("psscriptroot", "~dp0"):
                return script_folder + ("/" if word == "~dp0" else "")
            if word in ("pwd", "cd"):
                return str(here)
            return known.get(word, match.group())

        for _ in range(3):  # Join-Path $PSScriptRoot "x.ps1"
            text = _JOIN_PATH.sub(
                lambda m: '"' + "/".join(p.strip("\"'") for p in m.group("a", "b")) + '"', text
            )
        given: set[str] = set()  # what the caller can pass in: param($Dir)
        for match in itertools.islice(re.finditer(r"\bparam\s*(?=\()", text, re.I), 20):
            inside = text[match.end() : _closing(text, match.end())]
            given.update(n.lower() for n in re.findall(r"\$([A-Za-z_]\w*)", inside))
        split = text.replace("{", "\n\x03").replace("}", " ;")
        for command in self.commands(split, name, windows=True):
            command.words = [w.lstrip("\x03") for w in command.words if w.strip("\x03")]
            command.line -= braces[min(command.line, len(braces) - 1)]
            raw = command.words
            var = None if batch or not raw else _WINDOWS_SET.match(raw[0])
            command.words = [_WINDOWS_NAME.sub(value, w) for w in raw]
            if var and var.group(2) is None and raw[1:2] == ["in"]:  # foreach ($f in ...)
                self._set(known, var.group(1).lower(), "$")
            elif var and (var.group(2) is not None or raw[1:2] in (["="], ["+="])):
                rest = command.words[1 if var.group(2) is not None else 2 :]
                if var.group(2):
                    rest.insert(0, _WINDOWS_NAME.sub(value, var.group(2)))
                own = var.group(1).lower()
                sure = len(rest) == 1 and raw[1:2] != ["+="] and own not in given
                self._set(known, own, rest[0] if sure else "$")
                if len(rest) == 1 and Path(rest[0]).suffix.lower() in _LANGUAGES:
                    self.script(rest[0], here, depth, asked=False)  # a name, or a run
                if len(rest) < 2:
                    continue
                command.words = rest
            elif not batch and raw and raw[0][:1] == "$" and "=" in raw[1:8]:
                command.words = command.words[raw.index("=") + 1 :]  # $a, $b = python x.py
            if command.words[:1] == ["set"] and batch:
                pair = re.match(r"([A-Za-z_]\w*)=(.*)$", " ".join(command.words[1:]))
                if pair:
                    later = "$" if "%" in pair.group(2) else pair.group(2)
                    self._set(known, pair.group(1).lower(), later)
                    continue
            if command.words:
                here = self.simple(command, name, here, depth, top, windows=True)
                self._done(command)

    # Python

    def python(self, text: str, name: str, cwd: Path, depth: int, folder: Path) -> None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # a script's own odd "\\d"
                tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            for match in re.finditer(
                r"\bos\.(?:remove|unlink|rmdir|removedirs)\s*\(|\brmtree\s*\(|\.unlink\s*\(", text
            ):
                self.add("deletes", name, _line(text, match.start()), "a file delete")
            self.sql(text, name)
            return
        _Python(self, name, cwd, depth, folder).run(tree)

    # JavaScript and TypeScript

    def javascript(self, text: str, name: str, cwd: Path, depth: int, folder: Path) -> None:
        text = re.sub(
            r"/\*.*?\*/|(?<![:'\"`\\])//[^\n]*",
            lambda m: "\n" * m.group().count("\n"),
            text,
            flags=re.S,
        )
        text = rules.js_ready(text)
        uses_fs = re.search(r"['\"](?:node:)?(?:fs(?:/promises)?|fs-extra|graceful-fs)['\"]", text)
        literal = r"\s*\(\s*(?:(?:path\.)?(?:join|resolve)\s*\(\s*__dirname\s*,\s*)?(?P<q>['\"`])(?P<arg>[^'\"`\n]*)(?P=q)"
        for match in re.finditer(
            r"\b(?P<name>unlinkSync|unlink|rmSync|rmdirSync|rmdir|rm|removeSync|remove|emptyDirSync|"
            r"truncateSync|emptyDir|rimraf(?:\.sync|Sync)?|deleteSync|deleteAsync|trash)\s*\(",
            text,
        ):
            before = text[max(0, match.start() - 60) : match.start()]
            owned = re.search(r"([\w$]+)[)\]]*(?:\.promises)?\s*\.\s*$", before)
            owner = owned.group(1) if owned else ("?" if before.rstrip().endswith(".") else "")
            word = match.group("name")
            sure = word.startswith(
                (
                    "unlink",
                    "rmSync",
                    "rmdir",
                    "truncateSync",
                    "rimraf",
                    "emptyDir",
                    "deleteSync",
                    "deleteAsync",
                )
            )
            if not sure and not (
                uses_fs and owner.lower() in ("fs", "fsp", "fspromises", "fse", "promises", "")
            ):
                if owner != "Deno":
                    continue
            if re.search(r"(?:function|async)\s*$", before):
                continue
            arg = re.compile(literal).match(text, match.end() - 1)
            if arg and _build_output(arg.group("arg").lstrip("/")):
                continue
            self.add("deletes", name, _line(text, match.start()), "a file delete")
        self.javascript_web(text, name)
        for match in re.finditer(
            r"\b(?:execSync|exec|execa|execaCommand|execaSync|spawn|spawnSync|execFile|execFileSync)\s*\(\s*"
            r"(?P<q>['\"`])(?P<cmd>(?:(?!(?P=q)).)*)(?P=q)(?:\s*,\s*\[(?P<args>[^\]]*)\])?",
            text,
            re.S,
        ):
            words = re.findall(r"['\"`]([^'\"`]*)['\"`]", match.group("args") or "")
            shell = " ".join([match.group("cmd"), *(shlex.quote(w) for w in words)])
            self.nested(shell, name, _line(text, match.start()), cwd, depth)
        for match in rules.JS_WIPES.finditer(text):
            self.add("deletes", name, _line(text, match.start()), "a database or cloud delete")
        for match in rules.JS_SQL.finditer(text):
            if _SQL_START.match(match.group(1)) and _wipes(match.group(1)):
                self.add("deletes", name, _line(text, match.start()), "a database wipe")
        for match in re.finditer(r"(?<![\w$])\$\s*`([^`]*)`", text):
            self.nested(match.group(1), name, _line(text, match.start()), cwd, depth)
        for match in re.finditer(
            r"\beval\s*\((?!\s*\))|\bnew\s+Function\s*\(|\bvm\.run\w*\s*\(|"
            r"\.\s*(?:deleteMany\s*\(\s*(?:\{\s*\})?\s*\)|dropDatabase\s*\(|dropCollection\s*\()",
            text,
        ):
            wipe = "delete" in match.group() or "drop" in match.group()
            self.add(
                "deletes" if wipe else "hidden_code",
                name,
                _line(text, match.start()),
                "a database wipe" if wipe else "code put together while it runs",
            )
        sql = re.search(r"\b(?:drop|truncate|delete)\s", text, re.I)
        for match in re.finditer(r"['\"`]([^'\"`]{6,2000})['\"`]", text) if sql else ():
            if _SQL_START.match(match.group(1)) and _SQL_WIPE.search(match.group(1)):
                self.add("deletes", name, _line(text, match.start()), "a database wipe")
        for match in re.finditer(
            r"(?:\bfrom\s*|\brequire\s*\(\s*|\bimport\s*\(?\s*)['\"](\.{1,2}/[^'\"]+)['\"]", text
        ):
            base = folder / match.group(1)
            options = [
                base,
                *(Path(str(base) + s) for s in (".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx")),
            ]
            options += [base / "index.js", base / "index.ts"]
            if base.suffix == ".js":
                options.append(base.with_suffix(".ts"))
            for option in options:
                if option.is_file() and option.suffix in _LANGUAGES:
                    self.script(str(option), cwd, depth, "js", asked=False)
                    break

    def api_deletes(self, text: str, name: str) -> None:
        for at in _api_deletes(text):
            if self.enough(name):
                return
            self.add("deletes", name, _line(text, at), "a delete request")

    def enough(self, name: str) -> bool:
        """Nothing more fits in the report, or the time is up (which is then said)."""
        if time.monotonic() > self.deadline:
            self.unread(name, "took too long to read")
            return True
        return len(self.findings) >= MAX_FINDINGS

    def javascript_web(self, text: str, name: str) -> None:
        """Deletes sent to a web API. A path on its own (``/api/x``) is the app's own server."""
        for match in re.finditer(r"\bmethod\s*:\s*['\"`]delete['\"`]", text, re.I):
            if self.enough(name):
                return
            near = text[max(0, match.start() - 300) : match.end() + 300]
            at = min(match.start(), 300)
            called = re.findall(
                r"\b(?:fetch|request|axios|got|ky|ofetch)\s*\(\s*['\"`]([^'\"`\n]*)", near[:at]
            )
            named = re.search(r"\b(?:url|uri|path)\s*:\s*['\"`]([^'\"`\n]*)", near)
            target = called[-1] if called else named.group(1) if named else ""
            if not (target.startswith("/") or target and _local(target)):
                self.add("deletes", name, _line(text, match.start()), "a delete request")
        for match in re.finditer(
            r"(?<![\w$])([\w$]{1,60})\s{0,99}\.\s{0,99}(?:delete|del)\s{0,9}\(\s{0,99}(?:['\"`]([^'\"`\n]*))?",
            text,
        ):
            if self.enough(name):
                return
            owner, target = match.group(1), match.group(2) or ""
            client = owner in ("axios", "got", "ky", "superagent", "needle")
            if re.match(r"https?://", target) and not _local(target):
                client = True
            elif target.startswith("/") or target and _local(target):
                client = False
            if client:
                self.add("deletes", name, _line(text, match.start()), "a delete request")
        for match in rules.JS_COMMANDS.finditer(text):
            self.add("deletes", name, _line(text, match.start()), "a cloud or container delete")
        self.api_deletes(text, name)

    # Ruby, Perl, PHP

    def other(self, text: str, name: str, cwd: Path, depth: int) -> None:
        text = re.sub(r"(?m)^[ \t]*(?:#|//).*$", "", text)
        for match in re.finditer(
            r"\b(?:File|Dir|FileUtils|Pathname)\.(?:delete|unlink|rmdir|rm\w*|remove\w*)\b|"
            r"(?<![\w.])rm_(?:rf|r|f)\b|\bStorage::delete\w*\s*\(|"
            r"\bunlink\s+glob\b|\bunlink\b\s*[(\"'$]|\brmdir\s*[(\"'$]|\bremove_tree\b|\brmtree\b",
            text,
        ):
            self.add("deletes", name, _line(text, match.start()), "a file delete")
        for match in re.finditer(
            r"(?:\b(?:system|exec|shell_exec|passthru|sh)\s*\(?\s*(['\"])(?P<a>.*?)\1|`(?P<b>[^`\n]+)`)",
            text,
        ):
            self.nested(
                match.group("a") or match.group("b"), name, _line(text, match.start()), cwd, depth
            )
        for match in re.finditer(
            r"\bNet::HTTP::Delete\b|\b(?:HTTParty|RestClient|Faraday)\.delete\b|\bHttp::delete\s*\(|"
            r"\bCURLOPT_CUSTOMREQUEST\s*(?:,|=>)\s*['\"]DELETE\b",
            text,
        ):
            self.add("deletes", name, _line(text, match.start()), "a delete request")
        for match in re.finditer(
            r"\.(?:delete_all|destroy_all|drop_database|flushall|flushdb)\b|->\s*(?:truncate|flushall|flushdb|"
            r"dropDatabase|deleteMany)\s*\(|\bSchema::drop\w*\s*\(|\bdrop_table\b",
            text,
        ):
            self.add("deletes", name, _line(text, match.start()), "a database wipe")
        self.api_deletes(text, name)
        for match in re.finditer(r"\beval\s*\(?\s*\(?\s*(?:base64_decode|Base64|decode)", text):
            self.add("hidden_code", name, _line(text, match.start()), "encoded code")
        for match in re.finditer(r"(['\"])((?:(?!\1).){6,2000})\1", text, re.S):
            if _SQL_START.match(match.group(2)) and _SQL_WIPE.search(match.group(2)):
                self.add("deletes", name, _line(text, match.start()), "a database wipe")

    def compiled(self, text: str, name: str, cwd: Path, depth: int) -> None:
        """Go, Rust, Java, C#, Lua, R and the like: the plain ways to delete, by pattern."""
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
        text = re.sub(r"(?m)(?:^|(?<=\s))//.*$|^[ \t]*#(?!\[).*$", "", text)
        made = set(
            re.findall(
                r"\b(\w{1,80})\s{0,9}(?:,\s{0,9}\w{1,80}\s{0,9})?:?=\s*(?:os|ioutil)\.(?:MkdirTemp|CreateTemp|TempDir|TempFile)",
                text,
            )
        )
        for match in rules.CODE_DELETES.finditer(text):
            target = (match.group("a") or match.group("b") or "").strip(" &")
            if (
                re.split(r"\W", target)[0] in made
                or re.match(r"[\"']", target)
                and _build_output(target)
            ):
                continue
            self.add("deletes", name, _line(text, match.start()), "a file delete")
        for match in rules.CODE_COMMANDS.finditer(text):
            line = match.group("osa") or match.group("spawn")
            if not line:
                words = re.findall(
                    r"[\"'`]([^\"'`\n]*)[\"'`]", match.group("list") + (match.group("more") or "")
                )
                line = words[0] if len(words) == 1 else " ".join(shlex.quote(w) for w in words)
            self.nested(line, name, _line(text, match.start()), cwd, depth)
        for match in re.finditer(
            r"\bhttp\.MethodDelete\b|\bNewRequest\w*\([^\n]*\"DELETE\"|\.DELETE\(\)|\bDeleteAsync\s*\(",
            text,
        ):
            self.add("deletes", name, _line(text, match.start()), "a delete request")
        for match in re.finditer(r"(['\"`])((?:(?!\1).){6,2000})\1", text, re.S):
            if _SQL_START.match(match.group(2)) and _wipes(match.group(2)):
                self.add("deletes", name, _line(text, match.start()), "a database wipe")

    def notebook(self, text: str, name: str, cwd: Path, depth: int, folder: Path) -> None:
        try:
            cells = json.loads(text).get("cells") or []
            sources = [c.get("source") or "" for c in cells if c.get("cell_type") == "code"]
        except (ValueError, AttributeError):
            self.add("unread", name, 0, "it isn't a notebook that can be read")
            return
        code: list[str] = []
        for source in sources:
            for row in ("".join(source) if isinstance(source, list) else str(source)).splitlines():
                if row.lstrip()[:1] in "!%" and row.strip():
                    shell = re.sub(r"^\s*(?:!+|%%?(?:sh|bash|system|sx)\b|%\S*)", "", row)
                    if row.lstrip()[0] == "!" or re.match(r"\s*%%?(?:sh|bash|system|sx)\b", row):
                        self.shell(shell, name, cwd, depth + 1)
                    code.append(re.match(r"\s*", row).group() + "pass")
                else:
                    code.append(row)
        self.python("\n".join(code), name, cwd, depth, folder)

    def nested(self, shell: str, name: str, line: int, cwd: Path, depth: int) -> None:
        """A shell command a script starts; its findings carry the script's line."""
        if _SQL_START.match(shell) and re.match(
            r"\s*\w+\s+(?:from|table|database|schema)\b", shell, re.I
        ):
            return  # db.exec("delete from x"): the database rules look at it
        before = len(self.findings)
        self.shell(shell, name, cwd, depth + 1)
        self.findings[before:] = [
            Finding(f.kind, f.file, line, f.what) if f.file == name else f
            for f in self.findings[before:]
        ]


def _small(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_BYTES:
            return ""
        return path.read_text("utf-8-sig", errors="replace")
    except OSError:
        return ""


def _sql_only(text: str) -> str:
    """SQL without its comments, on the same lines."""
    return re.sub(r"--[^\n]*|/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)


def _wipes(text: str) -> bool:
    text = _sql_only(text)
    if re.match(r"\s*(?:select|explain|show)\b", text, re.I):
        text = re.sub(r"'[^']*'", "''", text)
    return bool(_SQL_WIPE.search(text))


# Each reader gives a task file's tasks: name -> (tasks it needs, its numbered lines).
_Tasks = dict[str, tuple[list[str], list[tuple[int, str]]]]


def _just_tasks(text: str) -> _Tasks:
    tasks: _Tasks = {}
    rows: list[tuple[int, str]] | None = None
    for number, row in enumerate(text.splitlines(), 1):
        if row[:1] in (" ", "\t"):
            if rows is not None and row.strip():
                body = re.sub(r"\{\{.*?\}\}", "$x", row.strip().lstrip("@-"))
                if rows and "\x00" in rows[0][1]:
                    rows[0] = (rows[0][0], rows[0][1] + "\n" + body)
                elif body.startswith("#!"):
                    rows.append((number, (_shebang(body) or "shell") + "\x00"))
                else:
                    rows.append((number, body))
            continue
        match = re.match(r"@?([A-Za-z_][\w-]{0,80})([^:=#]{0,300}):(?!=)\s*([^#]*)", row)
        if match:
            rows = []
            needs = re.findall(r"[A-Za-z_][\w-]*", match.group(3))
            tasks[match.group(1)] = (needs, rows)
        elif row.strip() and not row.startswith("#"):
            rows = None
    return tasks


def _yaml_tasks(text: str) -> _Tasks:
    """The tasks of a Taskfile, by their indentation."""
    tasks: _Tasks = {}
    inside, own, current = False, 0, ""
    for number, row in enumerate(text.splitlines(), 1):
        if not row.strip() or row.lstrip().startswith("#"):
            continue
        indent = len(row) - len(row.lstrip())
        if not indent:
            inside, own = row.startswith("tasks:"), 0
            continue
        if not inside:
            continue
        own = own or indent
        if indent == own:
            match = re.match(r"\s*[\"']?([\w:.-]+?)[\"']?\s*:(?:\s+(.*))?$", row)
            current = match.group(1) if match else ""
            tasks[current] = ([], [])
            row = "- " + (match.group(2) or "").strip("[]") if match and match.group(2) else ""
        if not current or not row:
            continue
        needs, rows = tasks[current]
        listed = re.match(r"\s*(deps|cmds)\s*:\s*\[(.*)\]\s*$", row)
        if listed:
            each = [
                w.strip(" \"'")
                for w in re.split(r",(?=(?:[^'\"]|'[^']*'|\"[^\"]*\")*$)", listed.group(2))
            ]
            needs.extend(each) if listed.group(1) == "deps" else rows.extend(
                (number, e) for e in each
            )
            continue
        named = re.match(r"\s*(?:-\s*)?(?:task)\s*:\s*[\"']?([\w:.-]+)", row)
        if named:
            needs.append(named.group(1))
            continue
        body = re.sub(r"^\s*(?:-\s+)?(?:(?:cmd|sh|defer)\s*:\s*)?", "", row).strip()
        if re.match(r"[a-z_]+\s*:(?:\s|$)", body) or body in ("|", ">", "|-", ">-", ""):
            continue
        if re.fullmatch(r"([\"']).*\1", body):
            body = body[1:-1]
        if re.fullmatch(r"[\w:-]+", body):
            needs.append(body)  # a line under "deps:"
        rows.append((number, re.sub(r"\{\{.*?\}\}", "$x", body)))
    return tasks


def _rake_tasks(text: str) -> _Tasks:
    tasks: _Tasks = {}
    rows = text.splitlines()
    starts = [
        (i, m) for i, row in enumerate(rows)
        if (m := re.match(r"\s*(?:task|file)\s*\(?\s*[:\"']?([\w-]+)[\"']?(.*)", row))
    ]  # fmt: skip
    for at, (i, match) in enumerate(starts):
        end = starts[at + 1][0] if at + 1 < len(starts) else len(rows)
        needs = re.findall(r"[:\"']([\w:-]+)", match.group(2).split(" do")[0])
        needs += [match.group(2)[1:].strip().split(" ")[0]] if match.group(2)[:1] == ":" else []
        tasks[match.group(1)] = (
            [n.split(":")[-1] for n in needs],
            [(i + 1, "\n".join(rows[i:end]))],
        )
    return tasks


def _json_tasks(text: str) -> _Tasks:
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = json.loads(
                re.sub(r"(?m)^[ \t]*//.*$|/\*.*?\*/|,(?=\s*[}\]])", "", text, flags=re.S | re.M)
            )
        except ValueError:
            return {}
    if not isinstance(data, dict):
        return {}
    tasks: _Tasks = {}
    for group in ("scripts", "tasks"):
        for key, value in (
            (data.get(group) or {}).items() if isinstance(data.get(group), dict) else ()
        ):
            value = value.get("command") if isinstance(value, dict) else value
            lines = [
                v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)
            ]
            tasks[key] = (
                [v[1:].split(" ")[0] for v in lines if v[:1] == "@"],
                [(1, v) for v in lines if v[:1] != "@"],
            )
    return tasks


def _plain_toml(text: str) -> dict:
    """Sections and ``name = "value"`` lines, for a Python without ``tomllib``."""
    data: dict = {}
    here = data
    for row in text.splitlines():
        section = re.match(r"\[([\w.\"-]+)\]", row)
        if section:
            here = data
            for key in section.group(1).replace('"', "").split("."):
                here = here.setdefault(key, {})
                if not isinstance(here, dict):
                    return data
            continue
        pair = re.match(r"[\"']?([\w.:-]+)[\"']?[ \t]*=[ \t]*([\"'])(.*)\2[ \t]*(?:#.*)?$", row)
        if pair:
            here[pair.group(1)] = pair.group(3).replace('\\"', '"')
    return data


def _toml_tasks(text: str) -> _Tasks:
    """The commands a Python project names in pyproject.toml."""
    try:
        data = tomllib.loads(text) if tomllib is not None else _plain_toml(text)
    except ValueError:
        return {}

    def at(*path: str):
        here = data
        for key in path:
            here = here.get(key) if isinstance(here, dict) else None
        return here if isinstance(here, dict) else {}

    tasks: _Tasks = {}
    for key, value in {**at("project", "scripts"), **at("tool", "poetry", "scripts")}.items():
        if isinstance(value, str):
            tasks[key] = ([], [(1, "module\x00" + value.split(":")[0])])
    groups = [
        at("tool", "poe", "tasks"),
        at("tool", "pdm", "scripts"),
        at("tool", "hatch", "scripts"),
    ]
    groups += [at("tool", "pixi", "tasks"), at("tool", "rye", "scripts")]
    groups += [v["scripts"] for v in at("tool", "hatch", "envs").values()
               if isinstance(v, dict) and isinstance(v.get("scripts"), dict)]  # fmt: skip
    for group in groups:
        for key, value in group.items():
            if isinstance(value, dict):
                value = next(
                    (
                        value[k]
                        for k in ("cmd", "shell", "sequence", "composite", "script")
                        if k in value
                    ),
                    "",
                )
            each = [
                v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)
            ]
            tasks[key] = ([v for v in each if re.fullmatch(r"[\w-]+", v)], [(1, v) for v in each])
    return tasks


def _starts_things(program: str) -> bool:
    return (
        bool(_PY.match(program))
        or any(
            program in group
            for group in (
                _SHELLS,
                _JS,
                _PWSH,
                _PACKAGE_RUNNERS,
                _WRAPPERS,
                _RUN_WRAPPERS,
                _CONTAINERS,
            )
        )
        or program in ("ssh", "make", "git", "kubectl", "php", "ruby", "perl")
    )


def _short(text: str) -> str:
    return re.sub(r"[^\w./\\: ()$@+-]", "?", text)[:80]


def _shebang(text: str) -> str:
    first = text[:200].split("\n", 1)[0]
    if not first.startswith("#!"):
        return ""
    program = (
        _program(first[2:].replace("/usr/bin/env", "").replace("-S", "").split()[0])
        if first[2:].strip()
        else ""
    )
    if _PY.match(program):
        return "python"
    if program in _SHELLS:
        return "shell"
    if program in _JS:
        return "js"
    if program in _PWSH:
        return "powershell"
    return "other" if program in ("ruby", "perl", "php") else ""


def _unwrap(words: list[str]) -> list[str]:
    """The program behind ``sudo``, ``timeout 5``, ``uv run`` and the like."""
    for _ in range(12):
        if not words:
            return words
        first = _program(words[0])
        if first in _RUN_WRAPPERS and "run" in words[1:4]:
            words = words[words.index("run") + 1 :]
        elif first == "bundle" and words[1:2] == ["exec"]:
            words = words[2:]
        elif first in ("npx", "bunx") or first not in _WRAPPERS:
            if first not in ("npx", "bunx"):
                return words
            words = words[1:]
        else:
            words = words[1:]
        values = _VALUE_OPTIONS.get(
            {"gtimeout": "timeout", "doas": "sudo"}.get(first, first), frozenset()
        )
        while words:
            if words[0] in values:
                words = words[2:]
            elif words[0].startswith("-") or re.match(r"^[A-Za-z_]\w*=", words[0]):
                words = words[1:]
            elif first in ("timeout", "gtimeout") and re.fullmatch(r"[\d.]+[smhd]?", words[0]):
                words = words[1:]
            else:
                break
    return words


_SQL_CLIENTS = frozenset(
    "mongosh mongo psql mysql mariadb sqlite3 sqlcmd duckdb clickhouse-client cqlsh snowsql cockroach pgcli mycli".split()
)
# Hosting, cloud and data command lines. They delete with the same few words, so a
# new one needs only its name here.
_HOSTS = frozenset(
    "railway render vercel netlify wrangler fly flyctl heroku doctl koyeb northflank zeabur dokku "
    "supabase neon neonctl pscale turso firebase atlas upstash convex gcloud az gh glab ibmcloud "
    "linode-cli hcloud vultr-cli scw civo exo oci aliyun eksctl kubectl oc helm argocd flux velero nomad "
    "vault consul cdk sst serverless sls sam amplify copilot eb influx confluent temporal".split()
)  # fmt: skip
_DELETE_WORDS = frozenset(
    "delete destroy remove rm del purge wipe terminate uninstall delete-batch bulk-delete delete-all "
    "bulkdelete".split()
)
# What the words above don't cover, looked for in the command without its quoted text.
_CLOUD_DELETES = (
    (("railway",), r"^down\b"),
    (("terraform", "tofu", "terragrunt"), r"(?:^| )-{0,2}destroy(?: |$)|\bworkspace delete\b"),
    (("pulumi",), r"(?:^| )destroy(?: |$)|\bstack rm\b"),
    (("aws",), r"\bs3 (?:rm|rb)\b|\bs3 sync\b.*--delete"),
    (("heroku",), r"\bpg:reset\b"),
    (("firebase",), r"\bhosting:disable\b"),
    (("convex",), r"\bimport\b.* --replace(?:-all)?\b"),
    (("nomad",), r"\bstop\b.* -purge\b"),
    (("ibmcloud",), r"\b[\w-]+-delete\b"),
    (("b2",), r"^(?:delete-|rm\b)|\bbucket delete\b"),
    (("gsutil", "mc", "s3cmd", "s5cmd", "bq"), r"(?:^| )(?:rm|rb|del)(?: |$)"),
    (("azcopy",), r"^(?:rm|remove)\b"),
    (("restic",), r"(?:^| )(?:forget|prune)(?: |$)"),
    (("rsync",), r"--delete"),
    (("git",), r"\bclean\b(?!.* -\w*n).* -\w*f|\breset\b.*--hard"),
    (("rclone",), r"\b(?:delete|purge|deletefile)\b"),
)  # fmt: skip
_CLOUD_CMDLET = re.compile(r"remove-(?:az|gc|s3|rds|ec2|ddb|efs|cfn|eks)\w+")


# Containers, pods, volumes and what runs them. Images, networks and the build cache can be
# made or fetched again, and "compose down" without -v keeps the volumes, so those pass.
_CONTAINERS = frozenset("docker podman nerdctl docker-compose podman-compose".split())
_CONTAINER_KINDS = frozenset(
    "container pod volume system service stack secret config machine".split()
)
_CONTAINER_VALUES = frozenset(
    "-H --host -c --context --config -l --log-level --log-driver --connection --url --identity --root "
    "-f --file -p --project-name --project-directory --env-file --profile --namespace -n "
    "--parallel --progress --ansi".split()
)


def _container_delete(program: str, args: list[str]) -> bool:
    """docker rm, podman pod rm, docker volume prune, docker compose down -v."""
    words, i = [], 0
    while i < len(args) and len(words) < 3:
        if args[i] in _CONTAINER_VALUES:
            i += 1
        elif not args[i].startswith("-"):
            words.append(args[i].lower())
            if words[0] in ("run", "exec", "create", "build", "buildx"):
                return False
        i += 1
    if program.endswith("-compose") or words[:1] == ["compose"]:
        verb = (words if program.endswith("-compose") else words[1:])[:1]
        return verb == ["rm"] or (
            verb == ["down"] and any(a in ("-v", "--volumes", "--volumes=true") for a in args)
        )
    if words[:1] in (["rm"], ["remove"]):
        return True
    return bool(
        words
        and words[0] in _CONTAINER_KINDS
        and words[1:2]
        and words[1] in ("rm", "remove", "prune", "reset")
    )


# Options whose value is a name somebody chose, so "--service delete" deletes nothing.
_NAMED = frozenset(
    "--service --app --application --name --project --project-name --project-ref --environment --env "
    "--site --org --organization --team --scope --namespace --context --cluster --profile --account "
    "--subscription --resource-group --region --zone --location --database --db --instance --group "
    "--workspace --stack --branch --user --tag --label --message --title --description --reason "
    "--comment".split()
)
_NAMED_SHORT = frozenset("-s -a -e -p -n -g".split())
_LOOKS = frozenset("list ls get describe show inspect view status info select".split())
_LOOKS_FIRST = _LOOKS | frozenset(
    "logs log open top tail events link deploy up start restart create connect new use history rollout "
    "auth explain template lint search install upgrade".split()
)


def _verbs(program: str, args: list[str]) -> list[str]:
    """``args`` without a "delete" or "remove" that is only what something is called:
    ``railway logs --service delete``, ``vercel logs delete``, ``kubectl get pods -n delete``."""
    if not any(a.lower() in _DELETE_WORDS or a.lower() == "destroy" for a in args):
        return args
    values = {
        i + 1
        for i, a in enumerate(args)
        if a in _NAMED or (a in _NAMED_SHORT and program in _HOSTS)
    }
    plain = [i for i, a in enumerate(args) if i not in values and not a.startswith("-")]
    names = set(values)
    if len(plain) > 1:
        first, before, end = args[plain[0]], args[plain[-2]], plain[-1]
        if program in ("kubectl", "oc", "helm") and first in _LOOKS_FIRST:
            names.update(plain[1:])
        elif before in _LOOKS or (len(plain) == 2 and before in _LOOKS_FIRST):
            names.add(end)
        elif before == "deploy" and program != "gcloud":
            names.add(end)
    return [a for i, a in enumerate(args) if i not in names or a.lower() not in _DELETE_WORDS]


def _cloud_delete(program: str, args: list[str]) -> bool:
    """Whether a cloud or hosting command line deletes something. Whole words only, so a
    title that says "remove" or a service named ``delete-me`` is not a delete."""
    if _CLOUD_CMDLET.fullmatch(program):
        return True
    if program in _CONTAINERS:
        return _container_delete(program, args)
    words = [a for a in args if a and not re.search(r"\s", a)]
    verbs = _verbs(program, words)
    if program in _HOSTS:
        for word in verbs:
            last = word.lower().rsplit(":", 1)[-1]  # apps:destroy, functions:secrets:destroy
            if last in _DELETE_WORDS and not re.search(r"[/=]", word) and word[0] != "-":
                return True
    if program == "aws":
        for before, word in zip(["", *words], words, strict=False):
            value = before.startswith("--") and "=" not in before and before[:5] != "--no-"
            if re.match(r"(?:delete|terminate|purge)-\w", word) and (
                not value or before == "--debug"
            ):
                return True
    line = " ".join(verbs)
    if program in ("terraform", "tofu", "terragrunt") and re.search(
        r"(?:^| )(?:run-all )?plan(?: |$)", line
    ):
        return False
    return any(program in names and re.search(p, line) for names, p in _CLOUD_DELETES)


_FRAMEWORK_RESETS = (
    (("rails", "rake"), r"\bdb:(?:drop|reset|purge|truncate_all|migrate:reset)\b"),
    (
        ("php",),
        r"\bartisan (?:migrate:(?:fresh|refresh|reset)|db:wipe)\b|\bdoctrine:(?:database|schema):drop\b",
    ),
    (("sequelize",), r"\bdb:(?:drop|migrate:undo:all)\b"),
    (("typeorm", "typeorm-ts-node-commonjs", "typeorm-ts-node-esm"), r"\bschema:drop\b"),
    (("prisma",), r"\bmigrate reset\b|--force-reset\b|--accept-data-loss\b"),
    (("drizzle-kit",), r"\bpush\b.* --force\b"),
    (("alembic",), r"\bdowngrade base\b"),
    (("flyway",), r"(?:^| )clean(?: |$)"),
    (("liquibase",), r"\bdrop-?all\b"),
    (("mix",), r"^ecto\.(?:drop|reset)\b"),
    (("mysqladmin",), r"(?:^| )drop(?: |$)"),
)


def _framework_reset(program: str, args: list[str]) -> bool:
    """Whether a framework's own command empties or drops the database."""
    line = " ".join(a for a in args if not re.search(r"\s", a))
    if _PY.match(program):
        return bool(re.search(r"(?:^|[ /\\])manage\.py (?:flush|reset_db)\b", line))
    return any(program in names and re.search(p, line, re.I) for names, p in _FRAMEWORK_RESETS)


_SSH_VALUES = frozenset("-b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W -w".split())
_EXEC_VALUES = frozenset(
    "-e --env --env-file -u --user -w --workdir --detach-keys --index -n --namespace -c --container "
    "-a --app -r --remote -s --size --type --service --environment -p --project -i --identity-file "
    "-d --deployment-instance --context --kubeconfig".split()
)


_RUN_VALUES = _EXEC_VALUES | frozenset(
    "-v --volume -p --publish --name --network --net --mount --entrypoint -m --memory --cpus --platform "
    "--gpus -l --label -h --hostname --link --add-host --volumes-from --restart --shm-size --cap-add "
    "--cap-drop --device --ulimit --log-driver --log-opt --pull --tmpfs --ipc --pid --security-opt --ip "
    "--cidfile --dns --expose --runtime --stop-signal --userns --cgroupns".split()
)


def _forgotten(program: str, args: list[str]) -> bool:
    """``docker run alpine rm -rf /x``: without a volume, nothing outside is touched."""
    if program not in _CONTAINERS or program.endswith("-compose") or "run" not in args[:6]:
        return False
    if "compose" in args[:4] or "exec" in args[:6]:
        return False
    return not any(re.match(r"-v|--volume|--mount|--volumes-from", a) for a in args)


def _sent_command(program: str, args: list[str]) -> str | None:
    """The command another machine or container is asked to run, or None."""

    def after(rest: list[str], values: frozenset[str]) -> list[str]:
        while rest and rest[0].startswith("-"):
            if rest[0] == "--":
                return rest[1:]
            rest = rest[2:] if rest[0] in values else rest[1:]
        return rest

    def joined(rest: list[str]) -> str | None:
        if not rest:
            return None
        return rest[0] if len(rest) == 1 else " ".join(shlex.quote(w) for w in rest)

    if program == "ssh":
        rest = after(args, _SSH_VALUES)
        return " ".join(after(rest[1:], _SSH_VALUES)) if rest else None
    if program in _CONTAINERS and "run" in args[:6] and "exec" not in args[:6]:
        at = args.index("run")
        given = args[at + 1 :]
        whole = "compose" in args[:at] or program.endswith("-compose")
        enters = [given[i + 1] for i, a in enumerate(given[:-1]) if a == "--entrypoint"]
        rest = after(given, _RUN_VALUES)
        return joined([*enters, *rest[1:]]) if whole or rest[1:] or enters else None
    if program in (*_CONTAINERS, "kubectl", "oc", "k") and "exec" in args[:6]:
        rest = after(args[args.index("exec") + 1 :], _EXEC_VALUES - {"-i"})
        rest = after(rest[1:], _EXEC_VALUES if program in ("kubectl", "oc") else frozenset())
        return joined(rest)
    if program == "heroku" and args[:1] and args[0] in ("run", "run:detached"):
        return joined(after(args[1:], _EXEC_VALUES))
    if program == "railway" and args[:1] == ["ssh"]:
        return joined(after(args[1:], _EXEC_VALUES))
    if program in ("fly", "flyctl", "gcloud") and "ssh" in args[:4]:
        for i, a in enumerate(args):
            if a in ("-C", "--command") and i + 1 < len(args):
                return args[i + 1]
            if a.startswith("--command="):
                return a[10:]
    return None


# ─── deletes sent straight to a web API ──────────────────────────────────

_LOCAL_HOST = re.compile(
    r"localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|::1|host\.docker\.internal|[\w.-]+\.(?:localhost|test|local)"
)


def _local(url: str) -> bool:
    """Whether an address is the machine's own, as when a test calls its own server."""
    if re.match(r":\d", url):  # httpie writes :3000/x
        return True
    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname
    except ValueError:
        return False
    return bool(host and _LOCAL_HOST.fullmatch(host))


# A GraphQL request that deletes: Railway's volumeDelete(...), GitHub's deleteRef(...).
_API_DELETE = re.compile(
    r"\b(?:[a-z]\w{0,60}?(?:Delete|Destroy|Purge|Wipe)\w{0,60}|"
    r"(?:delete|destroy|purge|wipe)[A-Z_]\w{0,60}|deploymentRemove)\s{0,9}[({]"
)


def _api_deletes(text: str) -> Iterator[int]:
    """Where a GraphQL mutation deletes something: a deleting field soon after ``mutation``."""
    if "mutation" in text:
        for match in _API_DELETE.finditer(text):
            if re.search(r"\bmutation\b", text[max(0, match.start() - 600) : match.start()]):
                yield match.start()


_WEB_CLIENTS = frozenset(
    "curl curlie wget http https xh xhs gh iwr irm invoke-webrequest invoke-restmethod".split()
)


def _web_delete(program: str, args: list[str], stdin: str | None) -> bool:
    if program not in _WEB_CLIENTS:
        return False
    urls = [a for a in args if "://" in a and " " not in a and "{" not in a] or [
        a for a in args if not a.startswith("-") and _local(a)
    ]
    if urls and all(_local(u) for u in urls):
        return False  # a test against the machine's own server
    if any(True for a in (*args, stdin or "") for _ in _api_deletes(a)):
        return True
    for i, a in enumerate(args):
        after = args[i + 1].lower() if i + 1 < len(args) else ""
        if re.fullmatch(r"-[A-Za-z]*X|--request|--method|-method:?", a, re.I) and after == "delete":
            return True
        if re.fullmatch(r"(?:-[A-Za-z]*X=?|--request=|--method=|-method:)delete", a, re.I):
            return True
    if program in ("http", "https", "xh", "xhs"):
        plain = [a for a in args if not a.startswith("-")]
        return len(plain) > 1 and plain[0].upper() == "DELETE"
    return False


def _shell_delete(program: str, args: list[str], command: _Command) -> tuple[str, str] | None:
    """What a command inside a script deletes, as (kind, fixed words), or None."""
    line = " ".join(args)
    if program in ("rm", "rmdir", "unlink", "shred", "srm", "trash", "del", "erase", "rd", "remove-item", "ri",
                   "clear-content", "rimraf", "del-cli", "trash-put"):  # fmt: skip
        options = r"/[a-zA-Z]" if program in ("del", "erase", "rd", "rmdir") else "(?!)"
        named = args[args.index("--") + 1 :] if "--" in args else []
        targets = [a for a in args if not a.startswith("-") and not re.fullmatch(options, a)]
        targets += [a for a in named if a.startswith("-")]
        targets = [a for a in targets if not re.match(r"(?i)(?:env|variable|alias|function):", a)]
        if program in ("remove-item", "ri", "clear-content"):
            targets = [a for a in targets if a.lower() not in ("silentlycontinue", "ignore")]
        fed = command.piped_from is not None or "xargs" in command.words[:-1]
        if (targets and all(_build_output(t) for t in targets)) or (not targets and not fed):
            return None
        return "deletes", "a file delete"
    if program == "find" and (
        "-delete" in args or re.search(r"-exec(?:dir)? (?:sudo )?(?:rm|rmdir|unlink|shred)\b", line)
    ):
        names = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-name", "-iname")]
        return (
            None if names and all(_build_output(n) for n in names) else ("deletes", "a file delete")
        )
    if program in ("mkfs", "wipefs", "diskpart", "format-volume", "format") or program.startswith(
        "mkfs."
    ):
        return "deletes", "a disk wipe"
    if program == "dd" and re.search(r"\bof=/dev/(?!null)", line):
        return "deletes", "a disk wipe"
    if program in ("dropdb",) or (
        program == "redis-cli" and re.search(r"\bflush(?:all|db)\b", line, re.I)
    ):
        return "deletes", "a database wipe"
    if program in ("mongosh", "mongo") and re.search(r"drop(?:Database|\s*\()|deleteMany", line):
        return "deletes", "a database wipe"
    if program == "supabase" and re.search(r"\breset\b", line):
        return "deletes", "a database wipe"
    if program == "crontab" and "-r" in args:
        return "deletes", "scheduled jobs"
    if _web_delete(program, args, command.stdin):
        return "deletes", "a delete request"
    if _cloud_delete(program, args):
        return "deletes", "saved work" if program == "git" else "a cloud or container delete"
    return None


# ─── Python ──────────────────────────────────────────────────────────────

_PY_DELETES = {
    "os": {"remove", "unlink", "rmdir", "removedirs"},
    "shutil": {"rmtree"},
    "send2trash": {"send2trash"},
}
_PY_RUNS = {
    "os": {"system", "popen"},
    "subprocess": {
        "run",
        "call",
        "check_call",
        "check_output",
        "Popen",
        "getoutput",
        "getstatusoutput",
    },
}
_PY_METHODS = {
    "delete_object", "delete_objects", "delete_bucket", "delete_db_instance", "delete_table", "delete_stack",
    "delete_db_cluster", "delete_db_snapshot", "delete_db_cluster_snapshot", "delete_volume", "delete_snapshot",
    "delete_file_system", "delete_cache_cluster", "delete_hosted_zone",
    "terminate_instances", "drop_collection", "drop_database", "delete_blob", "delete_container",
}  # fmt: skip


_PY_WEB_CLIENTS = {
    ("requests", "Session"), ("requests", "session"), ("httpx", "Client"), ("httpx", "AsyncClient"),
    ("aiohttp", "ClientSession"),
}  # fmt: skip


class _Python:
    def __init__(self, scan: _Scan, name: str, cwd: Path, depth: int, folder: Path):
        self.scan, self.name, self.cwd, self.depth, self.folder = scan, name, cwd, depth, folder
        self.modules: dict[str, str] = {}
        self.functions: dict[str, tuple[str, str]] = {}
        self.values: dict[str, list[ast.expr]] = {}
        self.services: set[str] = set()  # libraries that reach databases, clouds and hosts
        self.narrowed: set[int] = set()  # delete(X).where(...): not the whole table

    def run(self, tree: ast.AST) -> None:
        nodes = list(ast.walk(tree))
        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.modules[a.asname or a.name.split(".")[0]] = (
                        a.name if a.asname else a.name.split(".")[0]
                    )
                    self.follow(a.name, 0)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                for a in node.names:
                    self.functions[a.asname or a.name] = (module, a.name)
                    self.follow(f"{module}.{a.name}" if module else a.name, node.level)
                if module:
                    self.follow(module, node.level)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.values.setdefault(target.id, []).append(node.value)
            elif (
                isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value
            ):
                self.values.setdefault(node.target.id, []).append(node.value)
            elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
                self.values.setdefault(node.optional_vars.id, []).append(node.context_expr)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                for each in ast.walk(node.target):
                    if isinstance(each, ast.Name):
                        self.values.setdefault(each.id, []).append(node.iter)
            elif isinstance(node, ast.arguments):
                for a in (*node.posonlyargs, *node.args, *node.kwonlyargs, node.vararg, node.kwarg):
                    if a is not None:  # unknown until the function is called
                        self.values.setdefault(a.arg, []).append(ast.Constant(value=None))
            elif isinstance(node, ast.Attribute) and node.attr in ("where", "filter", "filter_by"):
                self.narrowed.add(id(node.value))
        used = {
            m.split(".")[0]
            for m in (*self.modules.values(), *(f[0] for f in self.functions.values()))
        }
        self.services = used & (rules.PY_SERVICES | {"fabric", "invoke", "pexpect", "sh", "redis"})
        # An alias such as ``wipe = shutil.rmtree``, then calls through it.
        for name, values in self.values.items():
            for value in values:
                known = (
                    self.function(value) if isinstance(value, (ast.Attribute, ast.Name)) else None
                )
                if known and known[1] in _PY_DELETES.get(known[0], set()) | _PY_RUNS.get(
                    known[0], set()
                ):
                    self.functions.setdefault(name, known)
        for node in nodes:
            if isinstance(node, ast.Call):
                self.call(node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if _SQL_START.match(node.value) and _SQL_WIPE.search(node.value):
                    self.scan.add("deletes", self.name, node.lineno, "a database wipe")
                elif next(_api_deletes(node.value), None) is not None:
                    self.scan.add("deletes", self.name, node.lineno, "a delete request")

    def follow(self, module: str, level: int) -> None:
        base = module.replace(".", "/")
        folders = [self.folder]
        if level:
            folder = self.folder
            for _ in range(level - 1):
                folder = folder.parent
            folders = [folder]
        elif self.cwd != self.folder:
            folders.append(self.cwd)
        for folder in folders:
            for option in (folder / (base + ".py"), folder / base / "__init__.py"):
                if option.is_file() and "site-packages" not in option.parts:
                    self.scan.script(str(option), self.cwd, self.depth, "python", asked=False)
                    return

    def function(self, node: ast.expr) -> tuple[str, str] | None:
        if isinstance(node, ast.Name):
            return self.functions.get(node.id)
        if not isinstance(node, ast.Attribute):
            return None
        owner = node.value
        if isinstance(owner, ast.Name):
            if owner.id in self.modules:
                return self.modules[owner.id], node.attr
            imported = self.functions.get(owner.id)  # from os import path
            return (f"{imported[0]}.{imported[1]}", node.attr) if imported else None
        if isinstance(owner, ast.Call):  # __import__("os").remove, import_module("os").remove
            maker = (
                owner.func.id
                if isinstance(owner.func, ast.Name)
                else getattr(owner.func, "attr", "")
            )
            if maker in ("__import__", "import_module") and owner.args:
                module = owner.args[0]
                if isinstance(module, ast.Constant) and isinstance(module.value, str):
                    return module.value, node.attr
                return "?", node.attr
        return None

    def web_delete(self, node: ast.Call, known: tuple[str, str] | None) -> bool | None:
        """Whether a call sends a delete to a web address: None when it isn't a web call,
        False when the address is this machine's own."""
        name = known[1] if known else getattr(node.func, "attr", getattr(node.func, "id", ""))
        module = known[0] if known else ""
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        client = module in ("requests", "httpx")
        if isinstance(owner, ast.Name) and not client:
            made = [v for v in self.values.get(owner.id, []) if isinstance(v, ast.Call)]
            client = any(self.function(v.func) in _PY_WEB_CLIENTS for v in made)
        elif isinstance(owner, ast.Call):
            client = self.function(owner.func) in _PY_WEB_CLIENTS
        given = {k.arg: k.value for k in node.keywords}
        method = given.get("method")
        address = given.get("url")
        if name == "delete":
            address = address or (node.args[0] if node.args else None)
        elif name in ("request", "Request"):
            method = method or (node.args[0] if name == "request" and node.args else None)
            if (self.text(method) if method else "" or "") not in ("DELETE", "delete"):
                return None
            at = 0 if name == "Request" or "method" in given else 1
            address = address or (node.args[at] if len(node.args) > at else None)
            client = client or name == "Request"
        else:
            return None
        url = (self.text(address) if address is not None else None) or ""
        if "://" in url:
            return not _local(url)
        return True if client else None

    def call(self, node: ast.Call) -> None:
        add, line = self.scan.add, node.lineno
        known = self.function(node.func)
        sent = self.web_delete(node, known)
        if sent is not None:
            if sent:
                add("deletes", self.name, line, "a delete request")
            return
        bare = node.func.id if isinstance(node.func, ast.Name) else ""
        if (
            bare == "open"
            and len(node.args) > 1
            and (self.text(node.args[1]) or "").startswith("w")
        ):
            if re.search(r"\.(?:db|sqlite3?|mdb)$", self.text(node.args[0]) or "", re.I):
                add("deletes", self.name, line, "a file delete")
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if known:
            module, name = known
            if module == "?":
                add("hidden_code", self.name, line, "code put together while it runs")
            elif name in _PY_DELETES.get(module, set()):
                if not (node.args and self.build_output(node.args[0])):
                    add("deletes", self.name, line, "a file delete")
                return
            elif name in _PY_RUNS.get(module, set()):
                self.shell(node)
                return
            elif module == "os" and re.match(r"(?:exec|spawn|posix_spawn)", name):
                self.started(node, name)
                return
            elif self.other_call(module, name, node):
                return
        elif method in ("unlink", "rmdir", "rmtree"):
            if isinstance(node.func, ast.Attribute) and not self.build_output(node.func.value):
                add("deletes", self.name, line, "a file delete")
            return
        for given in (*node.args, *(k.value for k in node.keywords)):  # map(os.remove, files)
            passed = self.function(given) if isinstance(given, (ast.Attribute, ast.Name)) else None
            if passed and passed[1] in _PY_DELETES.get(passed[0], set()):
                others = [a for a in node.args if a is not given]
                if not (others and all(self.build_output(a) for a in others)):
                    add("deletes", self.name, line, "a file delete")
        if method and method not in _PY_METHODS and self.library_delete(node, method):
            return
        if method in _PY_METHODS or (
            method == "delete_many" and node.args and _empty(node.args[0])
        ):
            add("deletes" if method != "delete_many" else "deletes", self.name, line,
                "a cloud or container delete" if method != "delete_many" else "a database wipe")  # fmt: skip
        if bare in ("exec", "eval") and node.args and bare not in self.functions:
            code = self.text(node.args[0])
            if code is not None and "$" not in code:
                self.scan.python(code, self.name, self.cwd, self.depth + 1, self.folder)
            elif bare == "exec" or any(isinstance(n, ast.Call) for n in ast.walk(node.args[0])):
                add("hidden_code", self.name, line, "code put together while it runs")
        if bare == "getattr" and len(node.args) > 1 and not isinstance(node.args[1], ast.Constant):
            owner = node.args[0]
            if isinstance(owner, ast.Name) and self.modules.get(owner.id) in (
                "os",
                "shutil",
                "subprocess",
            ):
                add("hidden_code", self.name, line, "code put together while it runs")
        elif bare == "getattr" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
            owner = node.args[0]
            if isinstance(owner, ast.Name) and node.args[1].value in _PY_DELETES.get(
                self.modules.get(owner.id, ""), set()
            ):
                add("deletes", self.name, line, "a file delete")

    def chain(self, node: ast.expr) -> set[str]:
        """Every name in ``a.b(c).d``, and in what a plain variable was made from."""
        names: set[str] = set()
        for _ in range(12):
            if isinstance(node, ast.Call):
                node = node.func
            elif isinstance(node, ast.Subscript):
                node = node.value
            elif isinstance(node, ast.Await):
                node = node.value
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
                node = node.value
            elif isinstance(node, ast.Name) and node.id not in names:
                names.add(node.id)
                made = self.values.get(node.id, [])
                if len(made) != 1:
                    break
                node = made[0]
            else:
                break
        return names

    def library_delete(self, node: ast.Call, method: str) -> bool:
        """A delete through a library's own method. True when it was one."""
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        if owner is None or isinstance(owner, ast.Name) and owner.id in ("self", "cls", "super"):
            return False
        used, what = self.services, ""
        if method in rules.PY_WIPES:
            what = "a database wipe"
        elif method in ("delete", "drop", "truncate") and self.chain(owner) & rules.PY_CHAINS:
            some = self.chain(owner) & {"where", "filter", "filter_by", "get", "eq", "exclude"}
            if method == "delete" and not some or used & {"pymongo", "motor"} and not node.args:
                what = "a database wipe"
        elif (
            method == "drop" and used & {"pymongo", "motor"} and not node.args and not node.keywords
        ):
            what = "a database wipe"
        elif (
            method in ("run", "sudo", "local")
            and used & {"fabric", "invoke"}
            or method == "exec_command"
        ):
            self.shell(node)
            return True
        if not what and used - {"redis", "sh", "fabric", "invoke", "pexpect"}:
            names = {n.lower() for n in self.chain(owner)}
            if (
                method != "drop"
                and rules.PY_VERB.fullmatch(method)
                and not rules.PY_FINE.fullmatch(method)
            ):
                what = "a cloud or container delete"
            elif method in ("remove", "prune") and "docker" in used and names & {
                "containers", "volumes", "container", "volume", "services", "secrets"
            }:  # fmt: skip
                what = "" if method == "remove" and node.args else "a cloud or container delete"
            elif method in ("rm", "rm_file", "rmdir", "remove", "rmd", "unlink") and (
                used & {"fsspec", "s3fs", "gcsfs", "hdfs"} and method != "remove"
                or used & {"paramiko", "pysftp"} and names & {"open_sftp", "sftp", "from_transport"}
            ):  # fmt: skip
                what = "a file delete"
        if what:
            self.scan.add("deletes", self.name, node.lineno, what)
        return bool(what)

    def other_call(self, module: str, name: str, node: ast.Call) -> bool:
        """Other modules that delete, or start a command or a script."""
        add, line = self.scan.add, node.lineno
        first = self.text(node.args[0]) if node.args else None
        if module == "sh" or module == "plumbum.cmd":
            words = [name, *((self.text(a) or "$x") for a in node.args)]
            self.scan.nested(" ".join(shlex.quote(w) if "$" not in w else w for w in words),
                             self.name, line, self.cwd, self.depth)  # fmt: skip
        elif module == "asyncio" and name == "create_subprocess_shell":
            self.shell(node)
        elif module == "asyncio" and name == "create_subprocess_exec":
            self.started(node, "")
        elif module in ("invoke", "pexpect", "pty") and name in ("run", "spawn", "sudo", "runu"):
            self.shell(node)
        elif module == "runpy" and first and "$" not in first:
            if name == "run_path":
                self.scan.script(first, self.cwd, self.depth, "python")
            else:
                self.scan._module(first, [], self.cwd, self.depth)
        elif module == "importlib" and name == "import_module" and first and "$" not in first:
            self.follow(first, 0)
        elif module == "os" and name == "truncate":
            add("deletes", self.name, line, "a file delete")
        elif module == "shutil" and name == "move" and len(node.args) > 1:
            if self.text(node.args[1]) != "/dev/null":
                return False
            add("deletes", self.name, line, "a file delete")
        elif module.startswith("sqlalchemy") and name == "delete":
            if id(node) in self.narrowed:
                return False
            add("deletes", self.name, line, "a database wipe")
        elif (
            module in rules.PY_SERVICES
            and rules.PY_VERB.fullmatch(name)
            and not rules.PY_FINE.fullmatch(name)
        ):
            add("deletes", self.name, line, "a cloud or container delete")
        else:
            return False
        return True

    def started(self, node: ast.Call, name: str) -> None:
        """os.execvp("rm", ["rm", "-rf", "x"]), os.execl("/bin/rm", "rm", "-rf", "x")"""
        given = node.args[1:] if name.startswith("spawn") else node.args
        listed = next((a for a in given if isinstance(a, (ast.List, ast.Tuple))), None)
        parts = listed.elts if listed is not None else given[1:] if name else given
        words = [self.text(e) or "$x" for e in parts if not isinstance(e, ast.Starred)]
        if words and parts and self._this_python(list(parts)):
            words[0] = "python"
        line = " ".join(shlex.quote(w) if "$" not in w else w for w in words)
        self.scan.nested(line, self.name, node.lineno, self.cwd, self.depth)

    def shell(self, node: ast.Call) -> None:
        arg = (
            node.args[0]
            if node.args
            else next((k.value for k in node.keywords if k.arg == "args"), None)
        )
        if arg is None:
            return
        if isinstance(arg, ast.Name) and len(self.values.get(arg.id, [])) == 1:
            arg = self.values[arg.id][0]
        if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute):
            if arg.func.attr == "split":  # "docker compose down -v".split()
                arg = arg.func.value
        elif isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add):
            arg = self.joined(arg) or arg
        if isinstance(arg, (ast.List, ast.Tuple)):
            words = [self.text(e) for e in arg.elts]
            line = " ".join(
                shlex.quote(w) if w is not None and "$" not in w else (w or "$x") for w in words
            )
            line = re.sub(r"^\$x\b", "python" if self._this_python(arg.elts) else "$x", line)
        else:
            text = self.text(arg)
            if text is None:
                return
            line = text
        cwd = self.cwd
        for keyword in node.keywords:
            if keyword.arg == "cwd":
                where = self.text(keyword.value)
                if where and "$" not in where:
                    cwd = self.scan.resolve(where, cwd)
                elif not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None):
                    cwd = self.scan._nowhere(cwd)
        self.scan.nested(line, self.name, node.lineno, cwd, self.depth)

    def joined(self, node: ast.expr, depth: int = 0) -> ast.List | None:
        """``cmd + ["x"]``: one list from two, a part that isn't known left as ``$x``."""
        if isinstance(node, ast.Name) and len(self.values.get(node.id, [])) == 1:
            node = self.values[node.id][0]
        if isinstance(node, (ast.List, ast.Tuple)):
            return ast.List(elts=list(node.elts))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and depth < 6:
            left, right = self.joined(node.left, depth + 1), self.joined(node.right, depth + 1)
            if left or right:
                unknown = [ast.Constant(value=None)]
                return ast.List(
                    elts=[*(left.elts if left else unknown), *(right.elts if right else unknown)]
                )
        return None

    def _this_python(self, elements: list[ast.expr]) -> bool:
        first = elements[0] if elements else None
        return isinstance(first, ast.Attribute) and first.attr == "executable"

    def text(self, node: ast.expr, depth: int = 0) -> str | None:
        """The text an expression builds; unknown pieces become ``$x``."""
        if depth > 6:
            return None
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.JoinedStr):
            return "".join(
                (self.text(v, depth + 1) or "$x") if isinstance(v, ast.Constant) else "$x"
                for v in node.values
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod, ast.Div)):
            left, right = self.text(node.left, depth + 1), self.text(node.right, depth + 1)
            if left is None and right is None:
                return None
            if isinstance(node.op, ast.Mod):
                return re.sub(r"%\w", "$x", left or "$x")
            return (left or "$x") + ("/" if isinstance(node.op, ast.Div) else "") + (right or "$x")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
        ):
            base = self.text(node.func.value, depth + 1)
            return re.sub(r"\{[^}]*\}", "$x", base) if base else None
        if isinstance(node, ast.Name):
            values = self.values.get(node.id, [])
            return self.text(values[0], depth + 1) if len(values) == 1 else None
        return None

    def build_output(self, node: ast.expr, depth: int = 0) -> bool:
        """Whether a delete's target is build output or a temporary file made here."""
        if depth > 6:
            return False
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str) and _build_output(node.value)
        if isinstance(node, ast.Name):
            values = self.values.get(node.id, [])
            return bool(values) and all(self.build_output(v, depth + 1) for v in values)
        if isinstance(node, (ast.List, ast.Tuple)):
            return bool(node.elts) and all(self.build_output(e, depth + 1) for e in node.elts)
        if isinstance(node, ast.Attribute):
            return node.attr == "name" and self.build_output(node.value, depth + 1)
        if isinstance(node, ast.Call):
            known = self.function(node.func)
            name = known[1] if known else getattr(node.func, "attr", "")
            if known and known[0] == "tempfile":
                return True
            if name in ("Path", "join") and node.args:
                pieces = [
                    a for a in node.args if not (isinstance(a, ast.Name) and a.id == "__file__")
                ]
                texts = [
                    a.value
                    for a in pieces
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                ]
                return len(texts) == len(pieces) and _build_output("/".join(texts))
        return False


def _empty(node: ast.expr) -> bool:
    return isinstance(node, ast.Dict) and not node.keys
