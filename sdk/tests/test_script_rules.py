"""Deletes by tools, libraries and launchers that no list names, and what only looks like one.

The cases are in ``data/script_rules.json``: a command, the files beside it, and the tool.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from steerplane import script_check as sc
from steerplane import script_rules as rules

CASES = json.loads((Path(__file__).parent / "data" / "script_rules.json").read_text("utf-8"))


def kinds(tmp_path, case):
    command, files, tool = case
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {f.kind for f in sc.check_command(command, str(tmp_path), tool).findings}


@pytest.mark.parametrize("case", CASES["deletes"], ids=str)
def test_a_delete_is_found(tmp_path, case):
    assert "deletes" in kinds(tmp_path, case)


@pytest.mark.parametrize("case", CASES["asks"], ids=str)
def test_what_cannot_be_read_asks(tmp_path, case):
    assert kinds(tmp_path, case)


@pytest.mark.parametrize("case", CASES["quiet"], ids=str)
def test_what_only_looks_like_a_delete_is_left_alone(tmp_path, case):
    assert kinds(tmp_path, case) == set()


def test_a_delete_typed_directly_is_left_to_the_keys_own_rules(tmp_path):
    for command in ("newtool db destroy x", "zfs destroy a/b", "stripe customers delete c"):
        assert kinds(tmp_path, (command, {}, "Bash")) == set()


def test_project_commands_are_read_without_tomllib(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "tomllib", None)  # Python 3.10
    cases = [c for c in CASES["deletes"] if "pyproject.toml" in c[1]]
    assert len(cases) >= 3
    for number, case in enumerate(cases):
        assert "deletes" in kinds(tmp_path / str(number), case)


PIECES = ["aDelete", "a@", "db.", "{", "(", '"', "` ", "\n", "a(", "import {", "sql`", 'run("', "rm(",
          "delete-", "a:=", "function a", ".from('x')", "- x\n", "a: ", "<(cat "]  # fmt: skip


@pytest.mark.parametrize("piece", PIECES)
def test_crafted_text_is_read_in_time(tmp_path, piece):
    text = (piece * 60_000)[:60_000]
    names = {"a.js": "node a.js", "a.go": "go run a.go", "a.sh": "bash a.sh", "a.rb": "ruby a.rb",
             "justfile": "just", "Taskfile.yml": "task", "deno.json": "deno task a",
             "Rakefile": "rake a", "a.yml": "ansible-playbook a.yml"}  # fmt: skip
    for name, command in names.items():
        started = time.monotonic()
        kinds(tmp_path, (command, {name: text}, "Bash"))
        assert time.monotonic() - started < 9, name  # Claude Code waits 20 seconds
    started = time.monotonic()
    rules.tool_delete("x" + piece * 2000, [text, "a", text])
    assert time.monotonic() - started < 1
