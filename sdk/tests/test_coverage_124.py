"""1.2.4: wider automatic coverage, mid-stream cost stop, faster kill.

Real client libraries against fake HTTP servers (requests are counted at the
server), plus stand-ins where a library can't be pointed at a fake server.
"""

import asyncio
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

import steerplane
from steerplane import auto_instrument as ai
from steerplane import guard
from steerplane.exceptions import (
    CostLimitExceeded,
    PolicyViolationError,
    RunTerminatedError,
)
from steerplane.runtime_context import get_active_run

from .test_auto_instrument import (
    Server,
    anthropic_client,
    ask,
    chat_body,
    openai_client,
    sse,
)

httpx = pytest.importorskip("httpx")


def _run():
    return ai._guard_run.get()


# ─── Threads ─────────────────────────────────────────────


def test_calls_in_threads_are_counted_and_refused():
    server = Server(lambda r: chat_body())
    client = openai_client(server)
    seen = {}

    @guard(max_steps=3, max_cost_usd=5, log_to_console=False)
    def agent():
        t = threading.Thread(target=lambda: ask(client))
        t.start()
        t.join()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: ask(client), range(2)))
        seen["steps"] = _run().telemetry.step_count
        errors = []

        def over():
            try:
                ask(client)
            except Exception as e:
                errors.append(e)

        t = threading.Thread(target=over)
        t.start()
        t.join()
        seen["error"] = errors[0] if errors else None

    agent()  # the refusal happened inside the thread
    assert get_active_run() is None  # and didn't leak the run out of @guard
    assert seen["steps"] == 3
    assert type(seen["error"]).__name__ in ("StepLimitExceeded", "RunTerminatedError")
    assert server.requests == 3  # the 4th call never went out


def test_pool_workers_do_not_keep_an_old_run():
    server = Server(lambda r: chat_body())
    client = openai_client(server)
    pool = ThreadPoolExecutor(max_workers=1)
    counts = []

    @guard(max_steps=10, max_cost_usd=5, log_to_console=False)
    def agent():
        pool.submit(ask, client).result()
        counts.append(_run().telemetry.step_count)

    agent()
    agent()
    pool.shutdown()
    assert counts == [1, 1]


# ─── @steerplane.tool and MCP ────────────────────────────


def test_tool_decorator_checks_before_the_body_runs():
    ran = []

    @steerplane.tool
    def delete_customer(cid):
        ran.append(cid)

    @steerplane.tool
    def lookup(cid):
        ran.append(("lookup", cid))

    @guard(denied_actions=["delete_*"], log_to_console=False)
    def agent():
        lookup(1)
        delete_customer(2)

    with pytest.raises(PolicyViolationError):
        agent()
    assert ran == [("lookup", 1)]
    lookup(3)  # outside a run: just runs
    assert ran[-1] == ("lookup", 3)


def test_tool_the_model_asked_for_is_counted_once():
    server = Server(lambda r: chat_body(tool="lookup_order"))
    client = openai_client(server)
    seen = {}

    @steerplane.tool
    def lookup_order(id):
        return id

    @guard(max_steps=10, log_to_console=False)
    def agent():
        ask(client)
        lookup_order(42)
        seen["steps"] = [s.action for s in _run().telemetry.events]
        lookup_order(43)  # not asked for by the model: checked and counted
        seen["after"] = len(_run().telemetry.events)

    agent()
    assert seen["steps"] == ["llm:gpt-4o-mini", "lookup_order"]
    assert seen["after"] == 3


def test_async_tool_and_mcp_call_tool_are_checked():
    calls = []

    async def fake_call_tool(self, name, arguments=None, **kw):
        calls.append(name)
        return {"ok": name}

    wrapped = ai._wrap_mcp(fake_call_tool)

    @steerplane.tool(name="db.write")
    async def write():
        calls.append("db.write")

    @guard(denied_actions=["rm_*", "db.*"], log_to_console=False)
    async def mcp_agent():
        await wrapped(object(), "read_file", {"path": "a"})
        await wrapped(object(), "rm_rf", {})

    with pytest.raises(PolicyViolationError):
        asyncio.run(mcp_agent())
    assert calls == ["read_file"]

    @guard(denied_actions=["db.*"], log_to_console=False)
    async def tool_agent():
        await write()

    with pytest.raises(PolicyViolationError):
        asyncio.run(tool_agent())
    assert calls == ["read_file"]


def test_real_mcp_client_is_patched_when_installed():
    pytest.importorskip("mcp")
    ai.install()
    from mcp import ClientSession

    assert getattr(ClientSession.call_tool, "_steerplane_wrapped", False)


# ─── Mid-stream cost stop ────────────────────────────────


def _long_chat_stream(n=400):
    events = [
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-4o",
            "choices": [{"index": 0, "delta": {"content": "word " * 50}}],
        }
        for _ in range(n)
    ]
    events.append("[DONE]")
    return sse(events)


def test_stream_is_cut_when_the_run_passes_its_cost_limit():
    server = Server(lambda r: _long_chat_stream())
    client = openai_client(server)
    seen = {"chunks": 0}

    @guard(max_cost_usd=0.01, log_to_console=False)
    def agent():
        stream = client.chat.completions.create(
            model="gpt-4o", messages=[{"role": "user", "content": "write"}], stream=True
        )
        for _ in stream:
            seen["chunks"] += 1
        seen["finished"] = True

    with pytest.raises(CostLimitExceeded):
        agent()
    assert "finished" not in seen
    assert 0 < seen["chunks"] < 400


def test_anthropic_stream_helper_is_recorded_and_cut():
    def events(n):
        out = [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "m",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-sonnet-4-5",
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 20, "output_tokens": 1},
                    },
                },
            ),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
        ]
        out += [
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "word " * 50},
                },
            )
            for _ in range(n)
        ]
        out += [
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 30},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
        return sse(out)

    small = Server(lambda r: events(2))
    client = anthropic_client(small)
    seen = {}

    @guard(max_cost_usd=5, log_to_console=False)
    def ok():
        with client.messages.stream(
            model="claude-sonnet-4-5", max_tokens=100, messages=[{"role": "user", "content": "hi"}]
        ) as stream:
            seen["text"] = "".join(stream.text_stream)
        run = _run()
        seen["steps"] = run.telemetry.step_count
        seen["tokens"] = run.cost_tracker.total_output_tokens

    ok()
    assert seen["steps"] == 1 and seen["tokens"] == 30 and seen["text"]

    big = Server(lambda r: events(800))
    client = anthropic_client(big)

    @guard(max_cost_usd=0.01, log_to_console=False)
    def too_much():
        with client.messages.stream(
            model="claude-sonnet-4-5", max_tokens=100, messages=[{"role": "user", "content": "hi"}]
        ) as stream:
            for _ in stream:
                pass

    with pytest.raises(CostLimitExceeded):
        too_much()


# ─── Other clients (stand-ins) ───────────────────────────


def test_litellm_is_counted_once_even_when_it_calls_openai_underneath(monkeypatch):
    server = Server(lambda r: chat_body(tool="send_email"))
    client = openai_client(server)
    fake = types.ModuleType("litellm")

    def completion(**kwargs):
        # LiteLLM's OpenAI path goes through the openai client.
        return client.chat.completions.create(model="gpt-4o-mini", messages=kwargs["messages"])

    fake.completion = completion
    monkeypatch.setitem(sys.modules, "litellm", fake)
    ai._installed.discard(("litellm", "<module>", "completion"))
    ai.install()
    seen = {}

    @guard(denied_actions=["send_*"], log_to_console=False)
    def agent():
        import litellm

        try:
            litellm.completion(model="gpt-4o-mini", messages=[{"role": "user", "content": "x"}])
        finally:
            seen["actions"] = [e.action for e in _run().telemetry.events]

    with pytest.raises(PolicyViolationError):
        agent()
    assert seen["actions"] == ["llm:gpt-4o-mini"]  # one model step, then the tool refused
    assert server.requests == 1


def test_google_genai_reply_is_read():
    fn = types.SimpleNamespace(name="delete_user", args={"id": 1})
    response = types.SimpleNamespace(
        model_version="gemini-2.5-flash",
        usage_metadata=types.SimpleNamespace(
            prompt_token_count=100, candidates_token_count=20, thoughts_token_count=5
        ),
        candidates=[
            types.SimpleNamespace(
                content=types.SimpleNamespace(
                    parts=[types.SimpleNamespace(text=None, function_call=fn)]
                )
            )
        ],
    )
    reading = ai._Reading.from_response("genai", response)
    assert (reading.input_tokens, reading.output_tokens) == (100, 25)
    assert reading.tool_calls == [("delete_user", {"id": 1})]

    calls = []

    def generate_content(self, *, model, contents, config=None):
        calls.append(model)
        return response

    wrapped = ai._wrap(generate_content, "genai", False)

    @guard(denied_actions=["delete_*"], log_to_console=False)
    def agent():
        wrapped(object(), model="gemini-2.5-flash", contents="hi")

    with pytest.raises(PolicyViolationError):
        agent()
    assert calls == ["gemini-2.5-flash"]


def test_real_genai_client_is_patched_when_installed():
    pytest.importorskip("google.genai")
    ai.install()
    from google.genai import models

    assert getattr(models.Models.generate_content, "_steerplane_wrapped", False)
    assert getattr(models.AsyncModels.generate_content_stream, "_steerplane_wrapped", False)


# ─── Kill from outside ───────────────────────────────────


def test_kill_cuts_a_live_stream_and_calls_on_kill(monkeypatch):
    def slow_stream(request):
        return _long_chat_stream(5000)

    server = Server(slow_stream)
    client = openai_client(server)
    killed = []
    polls = {"n": 0}

    def get_run(self, run_id):
        polls["n"] += 1
        return {"status": "terminated" if polls["n"] >= 2 else "running", "error": "stopped by ops"}

    monkeypatch.setattr("steerplane.client.SteerPlaneClient.get_run", get_run)
    monkeypatch.setattr("steerplane.client.SteerPlaneClient.is_connected", lambda self: True)
    seen = {"chunks": 0}

    @guard(
        max_cost_usd=1000, kill_check_interval_sec=0.05, on_kill=killed.append, log_to_console=False
    )
    def agent():
        stream = client.chat.completions.create(
            model="gpt-4o-mini", messages=[{"role": "user", "content": "go"}], stream=True
        )
        for _ in stream:
            seen["chunks"] += 1
            time.sleep(0.002)

    with pytest.raises(RunTerminatedError, match="stopped by ops"):
        agent()
    assert killed and killed[0].is_terminated
    assert seen["chunks"] < 5000


def test_kill_watch_stays_off_without_the_api(monkeypatch):
    started = []
    real = threading.Thread.start

    def spy(self, *a, **k):
        started.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(threading.Thread, "start", spy)

    @guard(log_to_console=False)
    def agent():
        return get_active_run().run_id

    agent()
    assert not [n for n in started if n.startswith("steerplane-kill")]


def test_guard_works_in_a_fresh_process():
    """Nothing else imported first (a real bug: concurrent.futures.thread)."""
    import subprocess

    code = (
        "from steerplane import guard\n"
        "@guard(log_to_console=False, api_url='http://127.0.0.1:9')\n"
        "def a():\n    return 1\n"
        "print(a())\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("1")
