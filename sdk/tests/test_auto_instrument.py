"""@guard checks and records openai/anthropic calls with no extra code.

These tests use the real client libraries against a fake HTTP server, and
count the requests that reach it, so "refused" means the call never went out.
"""

import asyncio
import json

import pytest

from steerplane import guard
from steerplane.exceptions import (
    PolicyViolationError,
    SteerPlaneError,
    StepLimitExceeded,
)
from steerplane.runtime_context import get_active_run

httpx = pytest.importorskip("httpx")
openai = pytest.importorskip("openai")
anthropic = pytest.importorskip("anthropic")


# ─── Fake servers ────────────────────────────────────────


def chat_body(tool=None, model="gpt-4o-mini", prompt=100, completion=50):
    message = {"role": "assistant", "content": None if tool else "ok"}
    if tool:
        message["tool_calls"] = [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": tool, "arguments": json.dumps({"id": 42})},
            }
        ]
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }


class Server:
    """Counts requests and answers with whatever ``body`` returns."""

    def __init__(self, body):
        self.body = body
        self.requests = 0
        self.lib = httpx

    def handler(self, request):
        self.requests += 1
        out = self.body(request)
        if isinstance(out, SSE):
            return self.lib.Response(
                200, content=out.payload, headers={"content-type": "text/event-stream"}
            )
        if isinstance(out, tuple):
            return self.lib.Response(out[0], json=out[1])
        return self.lib.Response(200, json=out)


def openai_client(server, is_async=False):
    if is_async:
        return openai.AsyncOpenAI(
            api_key="test",
            base_url="http://fake/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(server.handler)),
            max_retries=0,
        )
    return openai.OpenAI(
        api_key="test",
        base_url="http://fake/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(server.handler)),
        max_retries=0,
    )


def anthropic_client(server):
    # Newer anthropic releases are built on httpx2 and reject httpx objects.
    try:
        import httpx2 as lib

        anthropic.Anthropic(api_key="t", http_client=lib.Client())
    except (ImportError, TypeError):
        lib = httpx
    server.lib = lib
    return anthropic.Anthropic(
        api_key="test",
        base_url="http://fake",
        http_client=lib.Client(transport=lib.MockTransport(server.handler)),
        max_retries=0,
    )


def sse(events):
    lines = []
    for e in events:
        if isinstance(e, tuple):
            lines.append(f"event: {e[0]}\ndata: {json.dumps(e[1])}\n\n")
        else:
            lines.append(f"data: {json.dumps(e) if e != '[DONE]' else e}\n\n")
    return SSE("".join(lines).encode())


class SSE:
    def __init__(self, payload: bytes):
        self.payload = payload


def ask(client):
    return client.chat.completions.create(
        model="gpt-4o-mini", messages=[{"role": "user", "content": "hi"}]
    )


# ─── OpenAI chat ─────────────────────────────────────────


class TestOpenAIChat:
    def test_calls_are_counted_with_real_cost(self):
        server = Server(lambda r: chat_body())
        client = openai_client(server)
        seen = {}

        @guard(max_steps=10, max_cost_usd=5, log_to_console=False)
        def agent():
            ask(client)
            ask(client)
            run = get_active_run()
            seen["steps"] = run.telemetry.step_count
            seen["cost"] = run.cost_tracker.total_cost

        agent()
        assert server.requests == 2
        assert seen["steps"] == 2
        assert seen["cost"] > 0

    def test_step_limit_refuses_the_call_before_it_goes_out(self):
        server = Server(lambda r: chat_body())
        client = openai_client(server)

        @guard(max_steps=2, log_to_console=False)
        def agent():
            for _ in range(5):
                ask(client)

        with pytest.raises(StepLimitExceeded):
            agent()
        # Two calls ran; the third was refused when it was recorded, and
        # nothing after that reached the server.
        # Calls 1-2 ran; call 3 was refused before it went out.
        assert server.requests == 2

    def test_cost_limit_refuses_the_next_call_before_it_starts(self):
        # Each call costs well over the limit.
        server = Server(lambda r: chat_body(model="gpt-4o", prompt=200_000, completion=50_000))
        client = openai_client(server)

        errors = []

        @guard(max_cost_usd=0.01, max_steps=50, log_to_console=False)
        def agent():
            for _ in range(5):
                try:
                    ask(client)
                except SteerPlaneError as e:
                    errors.append(type(e).__name__)

        agent()
        assert server.requests == 1
        assert errors[0] == "CostLimitExceeded"
        assert len(errors) == 5

    def test_denied_tool_is_stopped_before_the_agent_runs_it(self):
        server = Server(lambda r: chat_body(tool="delete_customer"))
        client = openai_client(server)
        ran = []

        @guard(denied_actions=["delete_*"], log_to_console=False)
        def agent():
            reply = ask(client)
            ran.append(reply)  # would run the tool here

        with pytest.raises(PolicyViolationError):
            agent()
        assert ran == []

    def test_approval_callback_gets_the_tool_arguments(self):
        server = Server(lambda r: chat_body(tool="refund_order"))
        client = openai_client(server)
        asked = []

        def approve(action, metadata):
            asked.append((action, metadata["arguments"]))
            return True

        @guard(require_approval=["refund_*"], approval_callback=approve, log_to_console=False)
        def agent():
            ask(client)

        agent()
        assert asked == [("refund_order", {"id": 42})]

    def test_same_model_repeating_is_not_a_loop(self):
        server = Server(lambda r: chat_body())
        client = openai_client(server)

        @guard(max_steps=50, log_to_console=False)
        def agent():
            for _ in range(10):
                ask(client)

        agent()
        assert server.requests == 10

    def test_switch_off(self):
        server = Server(lambda r: chat_body(tool="delete_customer"))
        client = openai_client(server)
        seen = {}

        @guard(denied_actions=["delete_*"], auto_instrument=False, log_to_console=False)
        def agent():
            ask(client)
            seen["steps"] = get_active_run().telemetry.step_count

        agent()
        assert seen["steps"] == 0

    def test_calls_outside_a_guard_are_untouched(self):
        server = Server(lambda r: chat_body(tool="delete_customer"))
        client = openai_client(server)

        @guard(denied_actions=["delete_*"], log_to_console=False)
        def agent():
            pass

        agent()  # installs the patch
        reply = ask(client)
        assert reply.choices[0].message.tool_calls[0].function.name == "delete_customer"

    def test_provider_error_is_recorded_and_raised(self):
        server = Server(lambda r: (500, {"error": {"message": "boom"}}))
        client = openai_client(server)
        seen = {}

        @guard(log_to_console=False)
        def agent():
            try:
                ask(client)
            except openai.APIStatusError:
                seen["steps"] = get_active_run().telemetry.step_count
                raise

        with pytest.raises(openai.APIStatusError):
            agent()
        assert seen["steps"] == 1

    def test_stream_is_counted_and_tool_checked(self):
        def body(request):
            return sse(
                [
                    {
                        "id": "c",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "gpt-4o-mini",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "t",
                                            "type": "function",
                                            "function": {"name": "drop_table", "arguments": "{}"},
                                        }
                                    ]
                                },
                            }
                        ],
                    },
                    {
                        "id": "c",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "gpt-4o-mini",
                        "choices": [],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    },
                    "[DONE]",
                ]
            )

        server = Server(body)
        client = openai_client(server)

        @guard(denied_actions=["drop_*"], log_to_console=False)
        def agent():
            stream = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": "hi"}],
                stream=True,
                stream_options={"include_usage": True},
            )
            for _ in stream:
                pass

        with pytest.raises(PolicyViolationError):
            agent()


# ─── OpenAI Responses (async, as the OpenAI Agents SDK uses it) ─


def test_async_responses_api_is_counted():
    body = {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "gpt-4o-mini",
        "status": "completed",
        "output": [
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "send_email",
                "arguments": "{}",
                "status": "completed",
            }
        ],
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
    }
    server = Server(lambda r: body)
    client = openai_client(server, is_async=True)
    seen = {}

    @guard(log_to_console=False)
    async def agent():
        await client.responses.create(model="gpt-4o-mini", input="hi")
        run = get_active_run()
        seen["actions"] = list(run.telemetry.action_history)
        seen["cost"] = run.cost_tracker.total_cost

    asyncio.run(agent())
    assert seen["actions"] == ["llm:gpt-4o-mini", "send_email"]
    assert seen["cost"] > 0


# ─── Anthropic ───────────────────────────────────────────


def anthropic_body(tool=None):
    content = [{"type": "text", "text": "ok"}]
    if tool:
        content = [{"type": "tool_use", "id": "tu_1", "name": tool, "input": {"path": "/"}}]
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": content,
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 200},
    }


class TestAnthropic:
    def test_call_is_counted_with_cost(self):
        server = Server(lambda r: anthropic_body())
        client = anthropic_client(server)
        seen = {}

        @guard(log_to_console=False)
        def agent():
            client.messages.create(
                model="claude-haiku-5-5",
                max_tokens=100,
                messages=[{"role": "user", "content": "hi"}],
            )
            run = get_active_run()
            seen["steps"] = run.telemetry.step_count
            seen["cost"] = run.cost_tracker.total_cost

        agent()
        assert seen["steps"] == 1
        assert seen["cost"] > 0

    def test_denied_tool_use_is_stopped(self):
        server = Server(lambda r: anthropic_body(tool="delete_files"))
        client = anthropic_client(server)

        @guard(denied_actions=["delete_*"], log_to_console=False)
        def agent():
            client.messages.create(
                model="claude-haiku-5-5",
                max_tokens=100,
                messages=[{"role": "user", "content": "hi"}],
            )

        with pytest.raises(PolicyViolationError):
            agent()

    def test_stream_usage_is_counted(self):
        def body(request):
            return sse(
                [
                    (
                        "message_start",
                        {
                            "type": "message_start",
                            "message": {
                                "id": "m",
                                "type": "message",
                                "role": "assistant",
                                "model": "claude-haiku-5-5",
                                "content": [],
                                "stop_reason": None,
                                "stop_sequence": None,
                                "usage": {"input_tokens": 1000, "output_tokens": 1},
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
                    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                    (
                        "message_delta",
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                            "usage": {"output_tokens": 300},
                        },
                    ),
                    ("message_stop", {"type": "message_stop"}),
                ]
            )

        server = Server(body)
        client = anthropic_client(server)
        seen = {}

        @guard(log_to_console=False)
        def agent():
            stream = client.messages.create(
                model="claude-haiku-5-5",
                max_tokens=100,
                messages=[{"role": "user", "content": "hi"}],
                stream=True,
            )
            for _ in stream:
                pass
            run = get_active_run()
            seen["steps"] = run.telemetry.step_count
            seen["cost"] = run.cost_tracker.total_cost

        agent()
        assert seen["steps"] == 1
        assert seen["cost"] > 0
