"""Anthropic Messages gateway (/gateway/v1/messages) against a mocked Anthropic.

What Claude Code needs from a gateway (Anthropic's gateway compatibility
guide): body and anthropic-* headers forwarded unchanged, streams relayed
event by event with pings, upstream errors passed through untouched, both
credential headers accepted, and our own refusals in Anthropic's error shape.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, hash_api_key
from api.app.models.step import Step
from api.app.services.gateway_service import reset_gateway_state

SP_KEY = "sk_sp_anthropic_route_test"
ANT_KEY = "sk-ant-test-provider-key"

# A request shaped like Claude Code's: system array with the attribution block
# first, cache_control markers, a beta-only body field, adaptive thinking.
REQUEST = {
    "model": "claude-opus-4-6",
    "max_tokens": 1024,
    "system": [
        {"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.300"},
        {"type": "text", "text": "You are Claude Code.", "cache_control": {"type": "ephemeral"}},
    ],
    "messages": [{"role": "user", "content": [{"type": "text", "text": "fix the bug"}]}],
    "thinking": {"type": "adaptive"},
    "context_management": {"edits": [{"type": "clear_tool_uses_20250919"}]},
    "some_future_field": {"kept": True},
}
CACHED_USAGE = {
    "input_tokens": 100,
    "output_tokens": 1_000,
    "cache_read_input_tokens": 100_000,
    "cache_creation_input_tokens": 0,
}
MESSAGE = {
    "id": "msg_01",
    "type": "message",
    "role": "assistant",
    "model": "claude-opus-4-6",
    "content": [{"type": "text", "text": "done"}],
    "stop_reason": "end_turn",
    "usage": CACHED_USAGE,
}


class Upstream:
    """A mocked Anthropic that records every request it receives."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


@pytest.fixture()
def env(monkeypatch):
    reset_gateway_state()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = APIKey(
        name="cc-key",
        key_hash=hash_api_key(SP_KEY),
        key_prefix="sk_sp_anthr...",
        max_cost_usd=5.0,
        max_cost_monthly=100.0,
        max_requests_per_min=60,
        created_at=datetime.now(timezone.utc),
    )
    db.add(key)
    db.commit()

    state = {"upstream": Upstream(lambda r: httpx.Response(200, json=MESSAGE))}
    real_client = httpx.AsyncClient

    class MockedAsyncClient(real_client):
        # A class, not a factory: libraries such as openai isinstance-check it.
        def __init__(self, **kwargs):
            super().__init__(
                transport=httpx.MockTransport(lambda r: state["upstream"](r)), **kwargs
            )

    monkeypatch.setattr(httpx, "AsyncClient", MockedAsyncClient)
    app.dependency_overrides[get_db] = lambda: db

    class Env:
        client = TestClient(app)
        api_key = key

        @property
        def upstream(self):
            return state["upstream"]

        def set_upstream(self, handler):
            state["upstream"] = Upstream(handler)
            return state["upstream"]

        def steps(self):
            db.expire_all()
            return db.query(Step).order_by(Step.step_number).all()

        def commit(self):
            db.commit()

    yield Env()
    app.dependency_overrides.clear()
    reset_gateway_state()


def _headers(**extra):
    headers = {
        "Authorization": f"Bearer {SP_KEY}",
        "X-LLM-API-Key": ANT_KEY,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "context-management-2025-06-27,some-future-beta-2027-01-01",
        "content-type": "application/json",
    }
    headers.update(extra)
    return headers


def _post(env, body=None, path="/gateway/v1/messages?beta=true", **headers):
    raw = json.dumps(body if body is not None else REQUEST).encode()
    return env.client.post(path, content=raw, headers=_headers(**headers)), raw


# --- forwarding -------------------------------------------------------------


def test_body_and_anthropic_headers_reach_anthropic_unchanged(env):
    response, raw = _post(
        env,
        **{
            "x-claude-code-session-id": "sess-1234",
            "x-claude-code-agent-id": "agent-abc",
            "x-claude-code-request-class": "subagent",
        },
    )
    assert response.status_code == 200, response.text

    sent = env.upstream.requests[0]
    assert str(sent.url) == "https://api.anthropic.com/v1/messages?beta=true"
    assert sent.content == raw  # byte for byte: system order, cache_control, betas
    assert sent.headers["anthropic-beta"] == (
        "context-management-2025-06-27,some-future-beta-2027-01-01"
    )
    assert sent.headers["anthropic-version"] == "2023-06-01"
    assert sent.headers["x-api-key"] == ANT_KEY
    # Our credential and the Claude Code bookkeeping headers stay here.
    assert "authorization" not in sent.headers
    assert "x-llm-api-key" not in sent.headers
    assert not any(name.startswith("x-claude-code") for name in sent.headers)


def test_response_body_is_returned_unchanged_and_priced_with_cache_tokens(env):
    response, _ = _post(env)
    assert response.json() == MESSAGE
    # 100 x $5 + 100,000 x $0.50 + 1,000 x $25 per million = $0.0755.
    assert float(response.headers["X-SteerPlane-Request-Cost"]) == pytest.approx(0.0755)


def test_each_step_records_cost_tokens_and_claude_code_headers(env):
    _post(
        env,
        **{
            "x-claude-code-session-id": "sess-1234",
            "x-claude-code-agent-id": "agent-abc",
            "x-claude-code-parent-agent-id": "agent-root",
            "x-claude-code-request-class": "subagent",
        },
    )
    (step,) = env.steps()
    assert step.cost_usd == pytest.approx(0.0755)
    assert step.tokens == 100_100 + 1_000
    meta = step.metadata_json
    assert meta["api_format"] == "anthropic"
    assert meta["session_id"] == "sess-1234"
    assert meta["claude_code_agent_id"] == "agent-abc"
    assert meta["claude_code_parent_agent_id"] == "agent-root"
    assert meta["claude_code_request_class"] == "subagent"
    assert meta["cache_read_tokens"] == 100_000
    assert meta["uncached_input_tokens"] == 100


def test_one_claude_code_session_is_one_run(env):
    for _ in range(2):
        _post(env, **{"x-claude-code-session-id": "sess-same"})
    _post(env, **{"x-claude-code-session-id": "sess-other"})
    runs = {step.run_id for step in env.steps()}
    assert len(runs) == 2


def test_us_only_inference_from_the_request_is_priced_at_1_1x(env):
    response, _ = _post(env, body={**REQUEST, "inference_geo": "us"})
    assert float(response.headers["X-SteerPlane-Request-Cost"]) == pytest.approx(0.0755 * 1.1)


# --- credentials --------------------------------------------------------------


def test_the_key_is_accepted_in_x_api_key(env):
    response, _ = _post(env, Authorization="", **{"x-api-key": SP_KEY})
    assert response.status_code == 200, response.text


def test_bearer_key_wins_when_x_api_key_holds_something_else(env):
    response, _ = _post(env, **{"x-api-key": "not-a-steerplane-key"})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("headers", "status", "error_type"),
    [
        ({"Authorization": ""}, 401, "authentication_error"),
        ({"Authorization": "Bearer sk-ant-oauth-token"}, 401, "authentication_error"),
        ({"Authorization": "Bearer sk_sp_unknown"}, 401, "authentication_error"),
        ({"X-LLM-API-Key": ""}, 400, "invalid_request_error"),
        ({"X-Provider-URL": "https://example.com"}, 400, "invalid_request_error"),
    ],
)
def test_refusals_use_anthropics_error_shape(env, headers, status, error_type):
    response, _ = _post(env, **headers)
    assert response.status_code == status
    body = response.json()
    assert body["type"] == "error"
    assert body["error"]["type"] == error_type
    assert body["error"]["message"].startswith("SteerPlane:")
    assert response.headers["x-should-retry"] == "false"
    assert env.upstream.requests == []


def test_invalid_json_and_missing_model_are_refused_before_anthropic(env):
    response = env.client.post("/gateway/v1/messages", content=b"{nope", headers=_headers())
    assert response.status_code == 400
    response, _ = _post(env, body={"messages": []})
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "model: Field required"
    assert env.upstream.requests == []


# --- upstream errors --------------------------------------------------------------


def test_upstream_errors_pass_through_unchanged(env):
    error_body = (
        b'{"type":"error","error":{"type":"invalid_request_error",'
        b'"message":"context_management: Extra inputs are not permitted"},'
        b'"request_id":"req_123"}'
    )
    env.set_upstream(
        lambda r: httpx.Response(
            400,
            content=error_body,
            headers={
                "content-type": "application/json",
                "request-id": "req_123",
                "x-should-retry": "false",
                "anthropic-ratelimit-unified-status": "allowed",
            },
        )
    )
    response, _ = _post(env)
    assert response.status_code == 400
    assert response.content == error_body
    assert response.headers["request-id"] == "req_123"
    assert response.headers["x-should-retry"] == "false"
    assert response.headers["anthropic-ratelimit-unified-status"] == "allowed"
    (step,) = env.steps()
    assert step.status == "error"
    assert step.cost_usd == 0


def test_upstream_429_keeps_its_retry_after(env):
    env.set_upstream(
        lambda r: httpx.Response(
            429,
            json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}},
            headers={"retry-after": "7"},
        )
    )
    response, _ = _post(env)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"


def test_upstream_timeout_is_an_anthropic_504(env):
    def boom(request):
        raise httpx.ReadTimeout("slow", request=request)

    env.set_upstream(boom)
    response, _ = _post(env)
    assert response.status_code == 504
    assert response.json()["error"]["type"] == "timeout_error"


# --- limits -----------------------------------------------------------------------


def test_spend_limit_refuses_the_next_request_without_retry(env):
    env.api_key.max_cost_usd = 0.05
    env.commit()
    first, _ = _post(env, **{"x-claude-code-session-id": "sess-limit"})
    assert first.status_code == 200  # $0.0755 spent, over the $0.05 limit
    second, _ = _post(env, **{"x-claude-code-session-id": "sess-limit"})
    assert second.status_code == 403
    assert second.json()["error"]["type"] == "permission_error"
    assert second.headers["x-should-retry"] == "false"
    assert len(env.upstream.requests) == 1


def test_rate_limit_is_a_429_with_integer_retry_after(env):
    env.api_key.max_requests_per_min = 1
    env.commit()
    _post(env)
    response, _ = _post(env)
    assert response.status_code == 429
    assert response.json()["error"]["type"] == "rate_limit_error"
    assert response.headers["retry-after"] == "60"
    assert "x-should-retry" not in response.headers


def test_identical_bodies_are_not_treated_as_a_loop(env):
    """Claude Code resends the same body after an error; that's a retry. The
    OpenAI route's whole-prompt check would block the third one."""
    for _ in range(4):
        response, _ = _post(env, **{"x-claude-code-session-id": "sess-retry"})
        assert response.status_code == 200, response.text


# --- streaming --------------------------------------------------------------------

STREAM_EVENTS = [
    b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_01",'
    b'"type":"message","role":"assistant","model":"claude-opus-4-6","content":[],'
    b'"usage":{"input_tokens":100,"output_tokens":1,"cache_read_input_tokens":100000,'
    b'"cache_creation_input_tokens":0}}}\n\n',
    b'event: content_block_start\ndata: {"type":"content_block_start","index":0,'
    b'"content_block":{"type":"text","text":""}}\n\n',
    b'event: ping\ndata: {"type": "ping"}\n\n',
    b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
    b'"delta":{"type":"text_delta","text":"Hello there, this is a reply."}}\n\n',
    b'event: ping\ndata: {"type": "ping"}\n\n',
    b'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
    b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
    b'"usage":{"output_tokens":1000}}\n\n',
    b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
]
STREAM = b"".join(STREAM_EVENTS)
STREAM_REQUEST = {**REQUEST, "stream": True}


def _stream_upstream(chunk_size=None, headers=None):
    async def chunks():
        if chunk_size is None:
            for event in STREAM_EVENTS:
                yield event
        else:
            for start in range(0, len(STREAM), chunk_size):
                yield STREAM[start : start + chunk_size]

    def handler(_request):
        return httpx.Response(
            200,
            content=chunks(),
            headers={"content-type": "text/event-stream", **(headers or {})},
        )

    return handler


def test_stream_is_relayed_byte_for_byte_with_pings(env):
    env.set_upstream(_stream_upstream(headers={"anthropic-ratelimit-unified-status": "allowed"}))
    response, raw = _post(env, body=STREAM_REQUEST)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["anthropic-ratelimit-unified-status"] == "allowed"
    assert response.content == STREAM
    assert env.upstream.requests[0].content == raw  # stream flag sent as received


@pytest.mark.parametrize("chunk_size", [1, 7, 64])
def test_stream_split_mid_event_still_arrives_intact(env, chunk_size):
    env.set_upstream(_stream_upstream(chunk_size=chunk_size))
    response, _ = _post(env, body=STREAM_REQUEST)
    assert response.content == STREAM


def test_streamed_call_is_priced_with_cache_tokens(env):
    env.set_upstream(_stream_upstream())
    _post(env, body=STREAM_REQUEST, **{"x-claude-code-agent-id": "agent-s"})
    (step,) = env.steps()
    assert step.status == "completed"
    assert step.cost_usd == pytest.approx(0.0755)
    assert step.metadata_json["streamed"] is True
    assert step.metadata_json["claude_code_agent_id"] == "agent-s"


def test_spend_limit_stops_a_stream_with_an_error_event(env):
    # Input alone costs $0.0505, so the stream stops at message_start.
    env.api_key.max_cost_usd = 0.04
    env.commit()
    env.set_upstream(_stream_upstream())
    response, _ = _post(env, body=STREAM_REQUEST)
    assert response.status_code == 200
    text = response.content.decode()
    assert text.startswith("event: error\ndata: ")
    payload = json.loads(text.split("data: ", 1)[1])
    assert payload["type"] == "error"
    assert payload["error"]["type"] == "permission_error"
    assert "reached the limit" in payload["error"]["message"]
    assert "content_block_delta" not in text
    (step,) = env.steps()
    assert step.status == "terminated"
    assert step.cost_usd >= 0.05  # the input that was spent still counts


def test_a_limit_reached_only_by_the_final_usage_does_not_cut_the_stream(env):
    """Stopping at message_delta saves nothing (the reply is done) and would
    turn a finished reply into an error. The next request is refused instead."""
    env.api_key.max_cost_usd = 0.06  # $0.0505 input + a few estimated tokens < 0.06
    env.commit()
    env.set_upstream(_stream_upstream())
    response, _ = _post(env, body=STREAM_REQUEST, **{"x-claude-code-session-id": "sess-end"})
    assert response.content == STREAM
    nxt, _ = _post(env, **{"x-claude-code-session-id": "sess-end"})
    assert nxt.status_code == 403


def test_stream_upstream_error_passes_through(env):
    env.set_upstream(
        lambda r: httpx.Response(
            529,
            json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
        )
    )
    response, _ = _post(env, body=STREAM_REQUEST)
    assert response.status_code == 529
    assert response.json()["error"]["type"] == "overloaded_error"


# --- count_tokens -----------------------------------------------------------------


def test_count_tokens_is_forwarded_and_not_billed(env):
    upstream = env.set_upstream(lambda r: httpx.Response(200, json={"input_tokens": 42}))
    body = {"model": "claude-opus-4-6", "messages": [{"role": "user", "content": "hi"}]}
    response, raw = _post(env, body=body, path="/gateway/v1/messages/count_tokens?beta=true")
    assert response.status_code == 200
    assert response.json() == {"input_tokens": 42}
    sent = upstream.requests[0]
    assert str(sent.url) == "https://api.anthropic.com/v1/messages/count_tokens?beta=true"
    assert sent.content == raw
    assert sent.headers["x-api-key"] == ANT_KEY
    assert env.steps() == []


def test_count_tokens_needs_a_key(env):
    response, _ = _post(env, path="/gateway/v1/messages/count_tokens", Authorization="")
    assert response.status_code == 401
    assert env.upstream.requests == []


# --- /models ----------------------------------------------------------------------


def test_models_list_serves_claude_code_discovery_directly(env):
    response = env.client.get(
        "/gateway/v1/models?limit=1000",
        headers={"x-api-key": SP_KEY},
        follow_redirects=False,
    )
    assert response.status_code == 200  # a redirect fails discovery
    body = response.json()
    ids = [m["id"] for m in body["data"]]
    assert "claude-opus-4-6" in ids and "gpt-4o" in ids
    entry = next(m for m in body["data"] if m["id"] == "claude-opus-4-6")
    assert entry["type"] == "model" and entry["object"] == "model"
    assert entry["display_name"] == "claude-opus-4-6"
    assert body["has_more"] is False
    assert body["first_id"] == ids[0] and body["last_id"] == ids[-1]


def test_models_list_pages(env):
    first = env.client.get("/gateway/v1/models?limit=2").json()
    assert len(first["data"]) == 2 and first["has_more"] is True
    second = env.client.get(f"/gateway/v1/models?limit=2&after_id={first['last_id']}").json()
    assert second["data"][0]["id"] != first["data"][-1]["id"]


def test_models_list_rejects_an_unknown_key(env):
    response = env.client.get("/gateway/v1/models", headers={"x-api-key": "sk_sp_unknown"})
    assert response.status_code == 401


# --- OpenAI route: no silent tool loss --------------------------------------------


# --- OpenAI-format /chat/completions with a Claude model --------------------

OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Weather for a city",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
        },
    }
]


def _chat(env, body):
    return env.client.post(
        "/gateway/v1/chat/completions",
        headers={"Authorization": f"Bearer {SP_KEY}", "X-LLM-API-Key": ANT_KEY},
        json=body,
    )


def test_openai_route_translates_tools_and_tool_results_for_claude(env):
    tool_message = {
        "id": "msg_tool",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-4-6",
        "content": [
            {"type": "text", "text": "Checking."},
            {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Pune"}},
        ],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 50, "output_tokens": 20},
    }
    env.set_upstream(lambda r: httpx.Response(200, json=tool_message))
    response = _chat(
        env,
        {
            "model": "claude-opus-4-6",
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Weather in Pune?"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "toolu_0",
                            "type": "function",
                            "function": {"name": "get_weather", "arguments": '{"city": "Goa"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_0", "content": "31C"},
            ],
            "tools": OPENAI_TOOLS,
            "tool_choice": "required",
            "max_tokens": 200,
        },
    )
    assert response.status_code == 200, response.text

    sent = json.loads(env.upstream.requests[0].content)
    assert str(env.upstream.requests[0].url) == "https://api.anthropic.com/v1/messages"
    assert sent["system"] == [{"type": "text", "text": "Be brief."}]
    assert sent["max_tokens"] == 200
    assert sent["tools"] == [
        {
            "name": "get_weather",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}},
            "description": "Weather for a city",
        }
    ]
    assert sent["tool_choice"] == {"type": "any"}
    assert sent["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "Weather in Pune?"}]},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_0",
                    "name": "get_weather",
                    "input": {"city": "Goa"},
                }
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_0", "content": "31C"}],
        },
    ]

    choice = response.json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] == "Checking."
    assert choice["message"]["tool_calls"] == [
        {
            "id": "toolu_1",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city": "Pune"}'},
        }
    ]
    assert response.json()["usage"]["prompt_tokens"] == 50


def _claude_sse(events):
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


CHAT_STREAM_EVENTS = [
    {
        "type": "message_start",
        "message": {
            "id": "msg_s",
            "model": "claude-opus-4-6",
            "usage": {"input_tokens": 40, "output_tokens": 1},
        },
    },
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "ping"},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "content_block_start",
        "index": 1,
        "content_block": {"type": "tool_use", "id": "toolu_9", "name": "get_weather", "input": {}},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": '{"city": '},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": '"Pune"}'},
    },
    {"type": "content_block_stop", "index": 1},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 30}},
    {"type": "message_stop"},
]


def _chunks(text):
    lines = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
    assert lines[-1] == "[DONE]"
    return [json.loads(line) for line in lines[:-1]]


def test_openai_route_streams_claude_as_openai_chunks(env):
    env.set_upstream(lambda r: _claude_sse(CHAT_STREAM_EVENTS))
    response = _chat(
        env,
        {
            "model": "claude-opus-4-6",
            "messages": [{"role": "user", "content": "Weather?"}],
            "tools": OPENAI_TOOLS,
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )
    assert response.status_code == 200, response.text
    assert "event:" not in response.text
    chunks = _chunks(response.text)
    assert all(c["object"] == "chat.completion.chunk" for c in chunks)

    text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks if c["choices"])
    assert text == "Hi"
    calls = [
        tc for c in chunks if c["choices"] for tc in c["choices"][0]["delta"].get("tool_calls", [])
    ]
    assert calls[0]["id"] == "toolu_9" and calls[0]["function"]["name"] == "get_weather"
    assert "".join(tc["function"]["arguments"] for tc in calls) == '{"city": "Pune"}'
    finishes = [c["choices"][0]["finish_reason"] for c in chunks if c["choices"]]
    assert finishes[-1] == "tool_calls"
    assert chunks[-1]["usage"] == {"prompt_tokens": 40, "completion_tokens": 30, "total_tokens": 70}

    sent = json.loads(env.upstream.requests[0].content)
    assert sent["stream"] is True and sent["tools"][0]["name"] == "get_weather"


def test_openai_route_claude_stream_still_stops_at_cost_limit(env):
    env.api_key.max_cost_usd = 0.0001
    env.commit()
    env.set_upstream(lambda r: _claude_sse(CHAT_STREAM_EVENTS))
    response = _chat(
        env,
        {
            "model": "claude-opus-4-6",
            "messages": [{"role": "user", "content": "Weather?"}],
            "stream": True,
        },
    )
    assert response.status_code == 200
    data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    assert data[-1] == "[DONE]"
    assert json.loads(data[-2])["error"]["code"] == "cost_limit_exceeded"
    assert '"Hi"' not in response.text


def test_openai_route_rejects_what_claude_cannot_take(env):
    response = _chat(
        env,
        {
            "model": "claude-opus-4-6",
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "code_interpreter"}],
        },
    )
    assert response.status_code == 400
    assert "Claude" in response.json()["detail"]
    assert env.upstream.requests == []


def test_openai_python_client_reads_claude_tool_calls_and_streams(env):
    openai = pytest.importorskip("openai")
    client = openai.OpenAI(
        api_key=SP_KEY,
        base_url="http://testserver/gateway/v1",
        default_headers={"X-LLM-API-Key": ANT_KEY},
        http_client=env.client,
    )

    env.set_upstream(lambda r: _claude_sse(CHAT_STREAM_EVENTS))
    stream = client.chat.completions.create(
        model="claude-opus-4-6",
        messages=[{"role": "user", "content": "Weather?"}],
        tools=OPENAI_TOOLS,
        stream=True,
    )
    text, args, names, finish = "", "", [], None
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        text += delta.content or ""
        for tc in delta.tool_calls or []:
            if tc.function.name:
                names.append(tc.function.name)
            args += tc.function.arguments or ""
        finish = chunk.choices[0].finish_reason or finish
    assert (text, names, json.loads(args), finish) == (
        "Hi",
        ["get_weather"],
        {"city": "Pune"},
        "tool_calls",
    )

    env.set_upstream(
        lambda r: httpx.Response(
            200,
            json={
                "id": "msg_x",
                "model": "claude-opus-4-6",
                "content": [
                    {"type": "tool_use", "id": "toolu_2", "name": "get_weather", "input": {}}
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 5, "output_tokens": 5},
            },
        )
    )
    reply = client.chat.completions.create(
        model="claude-opus-4-6",
        messages=[{"role": "user", "content": "Weather?"}],
        tools=OPENAI_TOOLS,
    )
    call = reply.choices[0].message.tool_calls[0]
    assert (call.id, call.function.name, call.function.arguments) == (
        "toolu_2",
        "get_weather",
        "{}",
    )
