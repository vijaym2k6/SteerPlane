"""No route may keep a database connection while a model is answering.

Thirty slow calls would otherwise use up the server's connections and stop
every customer's calls.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

from api.app.db.base import Base
from api.app.db.database import get_db
from api.app.main import app
from api.app.models.api_key import APIKey, hash_api_key
from api.app.models.step import Step
from api.app.services import gateway_service as gs

RAW = "sk_sp_" + "r" * 40
TOOLS = [{"type": "function", "function": {"name": "send_email", "parameters": {}}}]


@pytest.fixture
def env(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pool.db'}",
        connect_args={"check_same_thread": False},
        poolclass=QueuePool,
        pool_size=5,
    )
    Base.metadata.create_all(bind=engine)
    make = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with make() as db:
        db.add(
            APIKey(
                name="k",
                key_hash=hash_api_key(RAW),
                key_prefix=RAW[:14],
                is_active=True,
                max_cost_usd=5,
                max_cost_monthly=50,
                max_requests_per_min=500,
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    held: list[int] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request):
        held.append(engine.pool.checkedout())
        body = json.loads(request.content or b"{}")
        path = request.url.path
        if path.endswith("/v1/messages"):
            if body.get("stream"):
                events = [
                    {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
                    {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "a"}},
                    {"type": "message_delta", "usage": {"output_tokens": 3}},
                    {"type": "message_stop"},
                ]
                text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
                return httpx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=text.encode()
                )
            return httpx.Response(
                200,
                json={
                    "id": "m",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "hi"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 5, "output_tokens": 3},
                },
            )
        if path.endswith("/count_tokens"):
            return httpx.Response(200, json={"input_tokens": 5})
        if path.endswith("/responses"):
            return httpx.Response(200, json={"id": "r", "output": [], "usage": {}})
        if path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [], "usage": {"prompt_tokens": 3}})
        if body.get("stream"):
            piece = json.dumps({"choices": [{"index": 0, "delta": {"content": "a"}}]})
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=(f"data: {piece}\n\n" * 5 + "data: [DONE]\n\n").encode(),
            )
        message = {"role": "assistant", "content": "hi"}
        if body.get("tools"):
            call = {"name": "send_email", "arguments": "{}"}
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "c1", "type": "function", "function": call}],
            }
        return httpx.Response(
            200,
            json={
                "id": "x",
                "choices": [{"message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            },
        )

    def make_client(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    def db_session():
        db = make()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    app.dependency_overrides[get_db] = db_session
    gs.reset_gateway_state()
    yield TestClient(app), make, engine, held
    app.dependency_overrides.clear()
    engine.dispose()


CHAT = {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]}
CLAUDE = {**CHAT, "model": "claude-haiku-4-5", "max_tokens": 9}


@pytest.mark.parametrize(
    "path,body",
    [
        ("/chat/completions", CHAT),
        ("/chat/completions", {**CHAT, "stream": True}),
        ("/chat/completions", {**CHAT, "tools": TOOLS}),
        ("/chat/completions", CLAUDE),
        ("/messages", CLAUDE),
        ("/messages", {**CLAUDE, "stream": True}),
        ("/messages/count_tokens", CLAUDE),
    ],
)
def test_no_connection_is_held_while_the_model_answers(env, path, body):
    client, make, engine, held = env
    resp = client.post(
        f"/gateway/v1{path}",
        headers={"Authorization": f"Bearer {RAW}", "X-LLM-API-Key": "sk-ant-x"},
        json=body,
    )
    assert resp.status_code == 200, resp.text
    assert held == [0]
    assert engine.pool.checkedout() == 0
    if "count_tokens" not in path:
        with make() as db:
            assert db.query(Step).count() == 1  # and the call is still on record


def test_many_calls_finishing_together_never_run_out(env):
    """Forty calls, five connections: replying and saving must not block each other."""
    import asyncio

    client, make, engine, _ = env
    # The fixture replaced httpx.AsyncClient with the stand-in for the provider.
    from httpx._client import AsyncClient as real

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with real(transport=transport, base_url="http://t", timeout=60) as c:
            return await asyncio.gather(
                *[
                    c.post(
                        "/gateway/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {RAW}",
                            "X-LLM-API-Key": "sk-x",
                            "X-SteerPlane-Session-ID": f"s{i}",
                        },
                        json=CHAT,
                    )
                    for i in range(40)
                ]
            )

    replies = asyncio.run(go())
    assert [r.status_code for r in replies] == [200] * 40
    assert engine.pool.checkedout() == 0
    with make() as db:
        assert db.query(Step).count() == 40
