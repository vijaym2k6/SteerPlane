"""Action rules on tool calls in replies sent through the gateway.

A reply that asks for a tool a policy refuses is never delivered, on the
OpenAI route (plain and streamed, OpenAI and Claude upstreams) and on the
Anthropic Messages route (plain and streamed). Rules match tool names.
"""

from __future__ import annotations

import json
import uuid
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
from api.app.models.policy import Policy
from api.app.models.step import Step
from api.app.services.gateway_service import GatewayLoopDetector, reset_gateway_state
from api.app.services.state_store import build_state_store

RAW_KEY = "sk_sp_action_rules_test"


def _openai_reply(tool=None, text="ok"):
    message = {"role": "assistant", "content": None if tool else text}
    if tool:
        message["tool_calls"] = [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": tool, "arguments": json.dumps({"id": 7})},
            }
        ]
    return {
        "id": "x",
        "object": "chat.completion",
        "model": "gpt-4o",
        "choices": [
            {"index": 0, "message": message, "finish_reason": "tool_calls" if tool else "stop"}
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


def _anthropic_reply(tool=None):
    content = [{"type": "text", "text": "Let me do that."}]
    if tool:
        content.append({"type": "tool_use", "id": "toolu_1", "name": tool, "input": {"id": 7}})
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-5",
        "content": content,
        "stop_reason": "tool_use" if tool else "end_turn",
        "usage": {"input_tokens": 100, "output_tokens": 20},
    }


def _openai_stream(tool):
    chunks = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Working on it. "}}]},
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": tool, "arguments": ""},
                            }
                        ]
                    },
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]},
                }
            ]
        },
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 10}},
    ]
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def _anthropic_stream(tool):
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "m",
                    "model": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 50, "output_tokens": 1},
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
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Sure."},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": tool, "input": {}},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": "{}"},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 12},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {k}\ndata: {json.dumps(v)}\n\n" for k, v in events)


@pytest.fixture
def gw():
    reset_gateway_state()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    db.add(
        APIKey(
            name="rules",
            key_hash=hash_api_key(RAW_KEY),
            key_prefix="sk_sp_act...",
            max_cost_usd=100.0,
            max_cost_monthly=1000.0,
            max_requests_per_min=1000,
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    state = {"reply": None}

    def handler(request: httpx.Request):
        reply = state["reply"]
        if isinstance(reply, str):
            return httpx.Response(
                200, content=reply.encode(), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=reply)

    app.state.upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_db] = lambda: db

    def policy(name, **rules):
        db.add(Policy(id=f"pol_{uuid.uuid4().hex[:8]}", name=name, is_active=True, **rules))
        db.commit()

    try:
        yield {"client": TestClient(app), "db": db, "state": state, "policy": policy}
    finally:
        app.dependency_overrides.clear()
        del app.state.upstream_client
        db.close()
        reset_gateway_state()


def _chat(gw, model="gpt-4o", stream=False, session="s1"):
    body = {"model": model, "messages": [{"role": "user", "content": f"do it {uuid.uuid4()}"}]}
    if stream:
        body["stream"] = True
    return gw["client"].post(
        "/gateway/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {RAW_KEY}",
            "X-LLM-API-Key": "sk-upstream",
            "X-SteerPlane-Session-ID": session,
        },
        json=body,
    )


def _messages(gw, stream=False):
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": f"do it {uuid.uuid4()}"}],
    }
    if stream:
        body["stream"] = True
    return gw["client"].post(
        "/gateway/v1/messages",
        headers={"x-api-key": RAW_KEY, "X-LLM-API-Key": "sk-ant-upstream"},
        json=body,
    )


def test_denied_tool_reply_is_not_delivered(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _openai_reply("delete_customer")
    r = _chat(gw)
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "policy_violation" and err["tool"] == "delete_customer"
    assert "no-deletes" in err["message"] and "call_1" not in r.text
    step = gw["db"].query(Step).filter(Step.status == "blocked").one()
    assert step.cost_usd > 0  # the model call was paid for, and it counts


def test_allowed_tool_and_plain_text_pass(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _openai_reply("lookup_order")
    assert _chat(gw).status_code == 200
    gw["state"]["reply"] = _openai_reply(None)
    assert _chat(gw).status_code == 200


def test_allow_list_refuses_unlisted_tools(gw):
    gw["policy"]("read-only", allowed_actions=["lookup_*", "search_*"])
    gw["state"]["reply"] = _openai_reply("search_docs")
    assert _chat(gw).status_code == 200
    gw["state"]["reply"] = _openai_reply("issue_refund")
    r = _chat(gw)
    assert r.status_code == 403 and "doesn't allow issue_refund" in r.json()["error"]["message"]


def test_approval_rule_refuses_without_an_approval_service(gw):
    gw["policy"]("refunds", require_approval=["issue_refund"])
    gw["state"]["reply"] = _openai_reply("issue_refund")
    r = _chat(gw)
    assert r.status_code == 403 and r.json()["error"]["code"] == "approval_required"


def test_rate_limit_per_tool(gw):
    gw["policy"](
        "emails", rate_limits=[{"pattern": "send_*", "max_count": 2, "window_seconds": 60}]
    )
    gw["state"]["reply"] = _openai_reply("send_email")
    assert _chat(gw).status_code == 200
    assert _chat(gw).status_code == 200
    r = _chat(gw)
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"


def test_coding_agent_policies_do_not_apply(gw):
    gw["policy"]("claude-code-safety", denied_actions=["delete_*"])
    gw["state"]["reply"] = _openai_reply("delete_customer")
    assert _chat(gw).status_code == 200


def test_streamed_denied_tool_is_cut_before_it_is_sent(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _openai_stream("delete_customer")
    r = _chat(gw, stream=True)
    assert r.status_code == 200
    assert "Working on it." in r.text  # text before the tool call still arrives
    assert "delete_customer" not in r.text.split('"error"')[0]
    assert '"policy_violation"' in r.text and r.text.rstrip().endswith("data: [DONE]")
    assert gw["db"].query(Step).filter(Step.status == "blocked").count() == 1


def test_streamed_allowed_tool_passes(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _openai_stream("lookup_order")
    r = _chat(gw, stream=True)
    assert '"lookup_order"' in r.text and "policy_violation" not in r.text


def test_claude_on_the_openai_route(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _anthropic_reply("delete_customer")
    r = _chat(gw, model="claude-sonnet-4-5")
    assert r.status_code == 403 and r.json()["error"]["tool"] == "delete_customer"


def test_messages_route_refuses_denied_tool(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _anthropic_reply("delete_customer")
    r = _messages(gw)
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "permission_error"
    assert "toolu_1" not in r.text
    gw["state"]["reply"] = _anthropic_reply("lookup_order")
    assert _messages(gw).status_code == 200


def test_messages_stream_stops_at_denied_tool(gw):
    gw["policy"]("no-deletes", denied_actions=["delete_*"])
    gw["state"]["reply"] = _anthropic_stream("delete_customer")
    r = _messages(gw, stream=True)
    assert "Sure." in r.text
    assert "event: error" in r.text and "toolu_1" not in r.text


def test_prompt_loop_found_when_it_starts_partway():
    det = GatewayLoopDetector(build_state_store(), window_size=10, min_repetitions=3)
    hit = False
    for h in ["x", "y", "z", "a", "b", "a", "b", "a", "b"]:
        hit, _info = det.record_and_check("k", h)
    assert hit
    det2 = GatewayLoopDetector(build_state_store(), window_size=10, min_repetitions=3)
    for h in ["a", "b", "c", "d", "e", "f"]:
        found, _ = det2.record_and_check("k2", h)
        assert not found
