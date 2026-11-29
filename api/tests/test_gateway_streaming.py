"""Streaming gateway tests.

Cover token accumulation and mid-stream cost enforcement for both OpenAI and
Anthropic SSE shapes. The Anthropic case is a regression test: its `data:` lines
used to fall into the OpenAI parser, so usage was never read and the mid-stream
cost kill could never fire for Claude.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.db.base import Base
from api.app.models.api_key import APIKey
from api.app.models.step import Step
from api.app.routes.gateway import _handle_streaming
from api.app.services.gateway_service import (
    GatewayService,
    reset_gateway_state,
)


def _make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_local()


def _make_api_key(max_cost_usd: float = 5.0) -> APIKey:
    return APIKey(
        name="prod-key",
        key_hash="b" * 64,
        key_prefix="sk_sp_test...",
        max_cost_usd=max_cost_usd,
        max_cost_monthly=100.0,
        max_requests_per_min=60,
        created_at=datetime.now(timezone.utc),
    )


def setup_function():
    reset_gateway_state()


def _drive_stream(svc, api_key, session, model, provider, sse_text):
    """Run _handle_streaming against a mocked upstream and return the forwarded body."""

    async def run():
        def handler(_request):
            return httpx.Response(200, content=sse_text.encode())

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            resp = await _handle_streaming(
                client=client,
                target_url="https://upstream.test/v1/messages",
                headers={},
                body={},
                svc=svc,
                api_key=api_key,
                session=session,
                model=model,
                start_time=time.time(),
                provider=provider,
            )
            chunks = []
            async for chunk in resp.body_iterator:
                chunks.append(chunk if isinstance(chunk, str) else chunk.decode())
            return "".join(chunks)

    return asyncio.run(run())


def _logged_llm_step(db, run_id) -> Step:
    return (
        db.query(Step)
        .filter(Step.run_id == run_id, Step.action.like("llm:%"))
        .order_by(Step.step_number.desc())
        .first()
    )


def test_openai_streaming_accumulates_usage_and_logs_cost():
    db = _make_db()
    api_key = _make_api_key()
    db.add(api_key)
    db.commit()
    db.refresh(api_key)

    svc = GatewayService(db)
    session = svc.resolve_session(api_key, "stream-openai")

    sse = "\n".join(
        [
            'data: {"choices":[{"delta":{"content":"Hello"}}]}',
            "",
            'data: {"choices":[{"delta":{"content":" world"}}]}',
            "",
            'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":10,"completion_tokens":5}}',
            "",
            "data: [DONE]",
            "",
        ]
    )

    body = _drive_stream(svc, api_key, session, "gpt-4o", "openai", sse)

    assert "Hello" in body
    assert "[DONE]" in body

    step = _logged_llm_step(db, session.run_id)
    assert step is not None
    assert step.metadata_json["input_tokens"] == 10
    assert step.metadata_json["output_tokens"] == 5
    assert step.tokens == 15
    assert step.cost_usd > 0
    assert step.status != "terminated"


def test_anthropic_streaming_accumulates_usage_and_logs_cost():
    # Regression for the dead-code branch: Anthropic usage must be read so cost
    # is non-zero and the mid-stream kill is reachable.
    db = _make_db()
    api_key = _make_api_key()
    db.add(api_key)
    db.commit()
    db.refresh(api_key)

    svc = GatewayService(db)
    session = svc.resolve_session(api_key, "stream-anthropic")

    sse = "\n".join(
        [
            "event: message_start",
            'data: {"type":"message_start","message":{"usage":{"input_tokens":20,"output_tokens":1}}}',
            "",
            "event: content_block_delta",
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi there"}}',
            "",
            "event: message_delta",
            'data: {"type":"message_delta","usage":{"output_tokens":7}}',
            "",
            "event: message_stop",
            'data: {"type":"message_stop"}',
            "",
        ]
    )

    _drive_stream(svc, api_key, session, "claude-3-sonnet", "anthropic", sse)

    step = _logged_llm_step(db, session.run_id)
    assert step is not None
    assert step.metadata_json["input_tokens"] == 20
    assert step.metadata_json["output_tokens"] == 7
    assert step.tokens == 27
    assert step.cost_usd > 0


def test_streaming_mid_stream_cost_kill_injects_termination_event():
    db = _make_db()
    api_key = _make_api_key(max_cost_usd=1e-9)  # ceiling so low the first chunk trips it
    db.add(api_key)
    db.commit()
    db.refresh(api_key)

    svc = GatewayService(db)
    session = svc.resolve_session(api_key, "stream-kill")

    sse = "\n".join(
        [
            'data: {"choices":[{"delta":{"content":"This is a long answer that keeps going"}}]}',
            "",
            'data: {"choices":[{"delta":{"content":"and going and going"}}]}',
            "",
            "data: [DONE]",
            "",
        ]
    )

    body = _drive_stream(svc, api_key, session, "gpt-4o", "openai", sse)

    assert "steerplane_enforcement" in body
    assert "cost_limit_exceeded" in body
    assert "exceeded ceiling $1.0e-09" in body  # a tiny limit is not shown as $0.00

    step = _logged_llm_step(db, session.run_id)
    assert step is not None
    assert step.status == "terminated"


def test_the_route_keeps_the_upstream_client_open_for_the_whole_stream(monkeypatch):
    """The route used to return from inside `async with client`, which closed the
    client before the first chunk. Every real stream failed with httpx.ReadError,
    while tests that read the body inside their own `async with` passed."""
    from fastapi.testclient import TestClient

    from api.app.db.database import get_db
    from api.app.main import app
    from api.app.models.api_key import hash_api_key

    # One shared connection: TestClient runs the app on another thread, and a new
    # connection to an in-memory SQLite database is a new, empty database.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = _make_api_key()
    key.key_hash = hash_api_key("sk_sp_route_test")
    db.add(key)
    db.commit()

    seen = {}
    created = []
    real_client = httpx.AsyncClient

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            seen["closed_during_stream"] = created[-1].is_closed
            yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
            yield b"data: [DONE]\n\n"

    def make_client(**kwargs):
        def handler(_request):
            return httpx.Response(200, stream=Body())

        client = real_client(transport=httpx.MockTransport(handler), **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).post(
            "/gateway/v1/chat/completions",
            headers={"Authorization": "Bearer sk_sp_route_test", "X-LLM-API-Key": "sk-upstream"},
            json={
                "model": "gpt-4o-mini",
                "stream": True,
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert "[DONE]" in response.text
    assert seen["closed_during_stream"] is False
    assert created[-1].is_closed, "the stream's client must close when the stream ends"


# --------------------------------------------------------------------------- #
# Prompt-cache tokens are billed (v2 cost fix).
# --------------------------------------------------------------------------- #


def test_anthropic_stream_bills_prompt_cache_tokens():
    db = _make_db()
    api_key = _make_api_key()
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    svc = GatewayService(db)
    session = svc.resolve_session(api_key, "stream-cache")

    sse = "\n".join(
        [
            "event: message_start",
            'data: {"type":"message_start","message":{"model":"claude-sonnet-5-5","usage":'
            '{"input_tokens":20,"output_tokens":1,"cache_read_input_tokens":10000,'
            '"cache_creation_input_tokens":1000,"cache_creation":'
            '{"ephemeral_5m_input_tokens":1000,"ephemeral_1h_input_tokens":0}}}}',
            "",
            "event: ping",
            'data: {"type":"ping"}',
            "",
            "event: content_block_delta",
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi"}}',
            "",
            "event: message_delta",
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
            '"usage":{"output_tokens":100}}',
            "",
            "event: message_stop",
            'data: {"type":"message_stop"}',
            "",
        ]
    )
    _drive_stream(svc, api_key, session, "claude-sonnet-5-5", "anthropic", sse)

    step = _logged_llm_step(db, session.run_id)
    # Input total = 20 uncached + 10,000 read + 1,000 written.
    assert step.metadata_json["input_tokens"] == 11_020
    assert step.metadata_json["output_tokens"] == 100
    # 20 x $2 + 10,000 x $2 x 0.05 + 1,000 x $2 x 1.25 + 100 x $10
    # = 40 + 1,000 + 2,500 + 1,000 = 4,540 / 1M. The old code charged $0.00104.
    assert step.cost_usd == pytest.approx(0.00454)


def test_anthropic_stream_is_cut_mid_response_before_the_final_usage_arrives():
    """Anthropic reports output only at the end; the running estimate lets the
    cost stop fire while the response is still streaming."""
    db = _make_db()
    api_key = _make_api_key(max_cost_usd=0.001)
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    svc = GatewayService(db)
    session = svc.resolve_session(api_key, "stream-cut-claude")

    long_text = "word " * 2_000  # ~2,500 estimated tokens x $10/M = $0.025 > $0.001
    sse = "\n".join(
        [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":5,"output_tokens":1}}}',
            "",
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"'
            + long_text
            + '"}}',
            "",
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"MORE"}}',
            "",
            'data: {"type":"message_delta","usage":{"output_tokens":5000}}',
            "",
        ]
    )
    body = _drive_stream(svc, api_key, session, "claude-sonnet-5-5", "anthropic", sse)

    assert "cost_limit_exceeded" in body
    assert "MORE" not in body
    step = _logged_llm_step(db, session.run_id)
    assert step.status == "terminated"
    assert step.cost_usd >= 0.001  # what was produced still counts


def test_non_streaming_claude_call_bills_prompt_cache_tokens(monkeypatch):
    import json as _json

    from fastapi.testclient import TestClient

    from api.app.db.database import get_db
    from api.app.main import app
    from api.app.models.api_key import hash_api_key

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    key = _make_api_key()
    key.key_hash = hash_api_key("sk_sp_route_test")
    db.add(key)
    db.commit()

    body = _json.dumps(
        {
            "id": "msg_1",
            "type": "message",
            "model": "claude-opus-4-6",
            "content": [{"type": "text", "text": "done"}],
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 1_000,
                "cache_read_input_tokens": 100_000,
                "cache_creation_input_tokens": 0,
            },
        }
    ).encode()
    real_client = httpx.AsyncClient

    def make_client(**kwargs):
        def handler(_request):
            return httpx.Response(200, content=body)

        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).post(
            "/gateway/v1/chat/completions",
            headers={"Authorization": "Bearer sk_sp_route_test", "X-LLM-API-Key": "sk-ant-x"},
            json={"model": "claude-opus-4-6", "messages": [{"role": "user", "content": "hi"}]},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    usage = response.json()["usage"]
    assert usage["prompt_tokens"] == 100_100
    assert usage["completion_tokens"] == 1_000
    # 100 x $5 + 100,000 x $0.50 + 1,000 x $25 = $0.0755 (was $0.0255).
    assert response.json()["steerplane"]["cost_usd"] == pytest.approx(0.0755)
