"""
Anthropic Messages gateway: ``POST /gateway/v1/messages`` and
``POST /gateway/v1/messages/count_tokens``.

Point Claude Code, or any Anthropic SDK, at SteerPlane with:

    ANTHROPIC_BASE_URL=https://<your-steerplane-host>/gateway
    ANTHROPIC_AUTH_TOKEN=sk_sp_...        (or ANTHROPIC_API_KEY=sk_sp_...)

and give the gateway the Anthropic key in the ``X-LLM-API-Key`` header (for
Claude Code: ``ANTHROPIC_CUSTOM_HEADERS="X-LLM-API-Key: sk-ant-..."``).

The route follows Anthropic's "Claude Code gateway compatibility guide":

* The request body and every ``anthropic-*`` header go upstream unchanged.
  The body is read, never rewritten, so beta fields, ``cache_control``
  markers and the order of the ``system`` array all survive.
* Streams are relayed event by event as they arrive, ``ping`` events
  included, through the final ``message_delta`` and ``message_stop``.
* Upstream error bodies, status codes and retry headers pass through
  unchanged, because Claude Code's recovery logic matches on their wording.
* SteerPlane's own refusals are Anthropic-format errors. Limit refusals carry
  ``x-should-retry: false``; a stream stopped by a spend limit ends with an
  ``error`` event, which Anthropic's SDKs never retry.

Cost uses the full usage block, prompt-cache tokens included (usage_cost.py).
claude.ai subscription logins are not supported: the gateway needs a
SteerPlane key, and spend limits only mean something on per-token billing.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..db.database import frees_connection, get_db
from ..services.gateway_actions import AnthropicStreamGate, ToolGate, anthropic_tool_names
from ..services.gateway_service import (
    gateway_state_store,
    GatewayService,
    cost_for_usage,
    format_usd_limit,
    normalize_model_name,
)
from ..services.stream_usage import AnthropicStreamUsage
from ..services.usage_cost import anthropic_usage
from .gateway import PROVIDER_URLS, UPSTREAM_TIMEOUT_SEC, _persist_after_response

router = APIRouter(prefix="/gateway/v1", tags=["Gateway (Anthropic format)"])
logger = logging.getLogger("steerplane.gateway.anthropic")

# Upstream response headers that describe this hop's transfer, not the message.
# httpx has already decoded the body, so its encoding and length no longer hold.
_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "content-encoding",
        "content-length",
        "content-type",
        "set-cookie",
        "date",
        "server",
    }
)

# Claude Code request headers recorded on each step (the guide says a gateway
# may consume them). Values are capped so a caller can't bloat the step row.
_CLAUDE_CODE_HEADERS = {
    "x-claude-code-agent-id": "claude_code_agent_id",
    "x-claude-code-parent-agent-id": "claude_code_parent_agent_id",
    "x-claude-code-request-class": "claude_code_request_class",
}
_HEADER_VALUE_CAP = 128

_EVENT_END = re.compile(rb"\r?\n\r?\n")
_FINAL_EVENTS = frozenset({"message_delta", "message_stop"})


def anthropic_error(
    status: int,
    error_type: str,
    message: str,
    *,
    retry: bool = False,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """An error in the Anthropic API's own shape."""
    out = dict(headers or {})
    if not retry:
        out["x-should-retry"] = "false"
    return JSONResponse(
        status_code=status,
        content={"type": "error", "error": {"type": error_type, "message": message}},
        headers=out,
    )


def _steerplane_key(request: Request) -> str:
    """The SteerPlane key from ``Authorization: Bearer`` or ``x-api-key``.

    Claude Code sends ``ANTHROPIC_AUTH_TOKEN`` as a bearer token,
    ``ANTHROPIC_API_KEY`` as ``x-api-key``, and an ``apiKeyHelper`` value in
    both, so either header may hold it.
    """
    candidates = []
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        candidates.append(auth[7:].strip())
    candidates.append(request.headers.get("x-api-key", "").strip())
    for value in candidates:
        if value.startswith("sk_sp_"):
            return value
    return ""


def _upstream_headers(request: Request, provider_key: str) -> dict[str, str]:
    """Every ``anthropic-*`` header verbatim, plus the provider key."""
    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower().startswith("anthropic-")
    }
    if not any(name.lower() == "anthropic-version" for name in headers):
        headers["anthropic-version"] = "2023-06-01"
    headers["x-api-key"] = provider_key
    headers["content-type"] = "application/json"
    return headers


def _passthrough_headers(resp: httpx.Response) -> dict[str, str]:
    """Upstream response headers worth keeping (request-id, retry-after,
    x-should-retry, anthropic-ratelimit-*, ...)."""
    return {name: value for name, value in resp.headers.items() if name.lower() not in _HOP_HEADERS}


def _upstream_url(path: str, request: Request) -> str:
    url = f"{PROVIDER_URLS['anthropic']}{path}"
    query = request.url.query
    return f"{url}?{query}" if query else url


def _claude_code_metadata(request: Request) -> dict[str, Any]:
    meta: dict[str, Any] = {"api_format": "anthropic"}
    for header, field in _CLAUDE_CODE_HEADERS.items():
        value = request.headers.get(header, "").strip()
        if value:
            meta[field] = value[:_HEADER_VALUE_CAP]
    return meta


def _usage_metadata(usage) -> dict[str, Any]:
    if usage is None:
        return {}
    return {
        "uncached_input_tokens": usage.input_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
    }


def _sse_payloads(event: bytes) -> list[Any]:
    """Decoded JSON ``data:`` payloads of one SSE event (usually one)."""
    data_lines = []
    for line in event.splitlines():
        if line.startswith(b"data:"):
            data_lines.append(line[5:].lstrip())
    if not data_lines:
        return []
    try:
        return [json.loads(b"\n".join(data_lines))]
    except ValueError:
        return []


def _stop_event(message: str) -> bytes:
    payload = {"type": "error", "error": {"type": "permission_error", "message": message}}
    return f"event: error\ndata: {json.dumps(payload)}\n\n".encode()


async def _authenticate(request: Request, svc: GatewayService):
    """Return (api_key, provider_key, error_response)."""
    sp_key = _steerplane_key(request)
    if not sp_key:
        return (
            None,
            "",
            anthropic_error(
                401,
                "authentication_error",
                "SteerPlane: send your sk_sp_ key as a bearer token "
                "(ANTHROPIC_AUTH_TOKEN) or in x-api-key (ANTHROPIC_API_KEY).",
            ),
        )
    api_key = svc.validate_api_key(sp_key)
    if not api_key:
        return (
            None,
            "",
            anthropic_error(
                401, "authentication_error", "SteerPlane: invalid or inactive API key."
            ),
        )
    if request.headers.get("X-Provider-URL"):
        return (
            None,
            "",
            anthropic_error(
                400,
                "invalid_request_error",
                "SteerPlane: X-Provider-URL isn't supported on /messages; "
                "this route forwards to Anthropic directly.",
            ),
        )
    provider_key = svc.resolve_provider_key(api_key, request.headers.get("X-LLM-API-Key", ""))
    if not provider_key:
        return (
            None,
            "",
            anthropic_error(
                400,
                "invalid_request_error",
                "SteerPlane: no Anthropic key for this request. Send it in the "
                "X-LLM-API-Key header (Claude Code: ANTHROPIC_CUSTOM_HEADERS).",
            ),
        )
    return api_key, provider_key, None


def _client_for(request: Request) -> tuple[httpx.AsyncClient, bool]:
    """The app's pooled upstream client, or a one-off one (owned by the caller)."""
    client = getattr(request.app.state, "upstream_client", None)
    if client is None:
        return httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SEC), True
    return client, False


@router.post("/messages")
@frees_connection
async def create_message(request: Request, db: Session = Depends(get_db)):
    """Proxy an Anthropic Messages request through SteerPlane's limits."""
    svc = GatewayService(db)
    api_key, provider_key, error = await _authenticate(request, svc)
    if error is not None:
        return error

    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except ValueError:
        return anthropic_error(400, "invalid_request_error", "SteerPlane: body is not valid JSON.")
    if not isinstance(body, dict):
        return anthropic_error(400, "invalid_request_error", "SteerPlane: body must be an object.")
    model = body.get("model")
    if not isinstance(model, str) or not model:
        return anthropic_error(400, "invalid_request_error", "model: Field required")
    messages = body.get("messages") if isinstance(body.get("messages"), list) else []

    requested_session = request.headers.get("X-SteerPlane-Session-ID") or request.headers.get(
        "x-claude-code-session-id", ""
    )
    decision = svc.pre_request_checks(api_key, model, messages, requested_session, check_loop=False)
    session = decision.session
    session_header = {"X-SteerPlane-Session-ID": session.session_id}
    if decision.decision != "allow":
        svc.log_blocked_request(api_key, session, model, decision.reason)
        if decision.code == "rate_limit":
            return anthropic_error(
                429,
                "rate_limit_error",
                f"SteerPlane: {decision.reason}",
                retry=True,
                headers={**session_header, "retry-after": "60"},
            )
        return anthropic_error(
            403, "permission_error", f"SteerPlane: {decision.reason}", headers=session_header
        )

    metadata = _claude_code_metadata(request)
    inference_geo = (
        body.get("inference_geo") if isinstance(body.get("inference_geo"), str) else None
    )
    headers = _upstream_headers(request, provider_key)
    target_url = _upstream_url("/v1/messages", request)
    start_time = time.time()
    client, owns_client = _client_for(request)

    if body.get("stream") is True:
        return await _relay_stream(
            client=client,
            owns_client=owns_client,
            target_url=target_url,
            headers=headers,
            raw_body=raw_body,
            svc=svc,
            api_key=api_key,
            session=session,
            model=model,
            inference_geo=inference_geo,
            metadata=metadata,
            start_time=start_time,
        )

    svc.release_db()
    try:
        resp = await client.post(target_url, headers=headers, content=raw_body)
    except httpx.TimeoutException:
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            (time.time() - start_time) * 1000,
            "timeout",
            "LLM request timed out",
            extra_metadata=metadata,
        )
        return anthropic_error(
            504, "timeout_error", "SteerPlane: Anthropic did not answer in time.", retry=True
        )
    except httpx.TransportError as exc:
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            (time.time() - start_time) * 1000,
            "error",
            str(exc),
            extra_metadata=metadata,
        )
        return anthropic_error(
            502, "api_error", "SteerPlane: could not reach Anthropic.", retry=True
        )
    finally:
        if owns_client:
            await client.aclose()

    latency_ms = (time.time() - start_time) * 1000
    out_headers = {**_passthrough_headers(resp), **session_header}
    media_type = resp.headers.get("content-type", "application/json")

    if resp.status_code != 200:
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            latency_ms,
            "error",
            f"Provider returned {resp.status_code}",
            extra_metadata=metadata,
        )
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=out_headers,
            media_type=media_type,
        )

    try:
        payload = resp.json()
    except ValueError:
        payload = {}
    usage = anthropic_usage(payload.get("usage") if isinstance(payload, dict) else None)
    if usage is not None:
        usage = usage.with_geo(inference_geo)
        cost = cost_for_usage(normalize_model_name(model), usage)
        input_tokens, output_tokens = usage.prompt_tokens, usage.output_tokens
    else:
        cost, input_tokens, output_tokens = 0.0, 0, 0

    # Action rules: a reply asking for a refused tool is never delivered.
    refusal = ToolGate(db, gateway_state_store(), api_key.key_hash).check(
        anthropic_tool_names(payload) if isinstance(payload, dict) else []
    )
    if refusal is not None:
        svc.log_request(
            api_key,
            session,
            model,
            input_tokens,
            output_tokens,
            cost,
            latency_ms,
            "blocked",
            refusal.message,
            extra_metadata={**metadata, "refused_tool": refusal.tool, "rule": refusal.rule},
        )
        return anthropic_error(
            429 if refusal.code == "rate_limited" else 403,
            "rate_limit_error" if refusal.code == "rate_limited" else "permission_error",
            f"SteerPlane: {refusal.message}",
        )

    step_number = svc.record_usage(api_key, session, cost, input_tokens + output_tokens)
    persist = BackgroundTask(
        _persist_after_response,
        db.get_bind(),
        api_key.id,
        session,
        model,
        input_tokens,
        output_tokens,
        cost,
        latency_ms,
        step_number,
        agent_name=f"gateway:{api_key.name}",
        max_cost_usd=api_key.max_cost_usd,
        extra_metadata={**metadata, **_usage_metadata(usage)},
    )
    out_headers["X-SteerPlane-Request-Cost"] = str(cost)
    out_headers["X-SteerPlane-Session-Cost"] = str(svc.get_session_cost(session))
    return Response(
        content=resp.content,
        status_code=200,
        headers=out_headers,
        media_type=media_type,
        background=persist,
    )


async def _relay_stream(
    *,
    client: httpx.AsyncClient,
    owns_client: bool,
    target_url: str,
    headers: dict[str, str],
    raw_body: bytes,
    svc: GatewayService,
    api_key,
    session,
    model: str,
    inference_geo: str | None,
    metadata: dict[str, Any],
    start_time: float,
):
    """Relay an Anthropic SSE stream event by event, metering it as it goes."""
    session_header = {"X-SteerPlane-Session-ID": session.session_id}
    req = client.build_request("POST", target_url, headers=headers, content=raw_body)
    svc.release_db()
    try:
        resp = await client.send(req, stream=True)
    except httpx.TimeoutException:
        if owns_client:
            await client.aclose()
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            (time.time() - start_time) * 1000,
            "timeout",
            "LLM request timed out",
            extra_metadata=metadata,
        )
        return anthropic_error(
            504, "timeout_error", "SteerPlane: Anthropic did not answer in time.", retry=True
        )
    except httpx.TransportError as exc:
        if owns_client:
            await client.aclose()
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            (time.time() - start_time) * 1000,
            "error",
            str(exc),
            extra_metadata=metadata,
        )
        return anthropic_error(
            502, "api_error", "SteerPlane: could not reach Anthropic.", retry=True
        )

    if resp.status_code != 200:
        content = await resp.aread()
        await resp.aclose()
        if owns_client:
            await client.aclose()
        svc.log_request(
            api_key,
            session,
            model,
            0,
            0,
            0.0,
            (time.time() - start_time) * 1000,
            "error",
            f"Provider returned {resp.status_code}",
            extra_metadata=metadata,
        )
        return Response(
            content=content,
            status_code=resp.status_code,
            headers={**_passthrough_headers(resp), **session_header},
            media_type=resp.headers.get("content-type", "application/json"),
        )

    normalized = normalize_model_name(model)
    meter = AnthropicStreamUsage(inference_geo=inference_geo)
    cost_limit = svc.get_session_cost_limit(api_key, session)
    session_cost_before = svc.get_session_cost(session)
    state = {"terminated": False, "refused": False}
    tool_gate = AnthropicStreamGate(ToolGate(svc.db, gateway_state_store(), api_key.key_hash))

    def handle(event: bytes) -> bytes:
        """Meter one event; return the bytes to send (the event or a stop)."""
        kinds = set()
        for payload in _sse_payloads(event):
            meter.observe(payload)
            if isinstance(payload, dict):
                kinds.add(payload.get("type"))
            if not tool_gate.allow(payload):
                state["terminated"] = state["refused"] = True
                return _stop_event(f"SteerPlane: {tool_gate.refusal.message}")
        if cost_limit and not (kinds & _FINAL_EVENTS):
            total = session_cost_before + cost_for_usage(normalized, meter.usage)
            if total >= cost_limit:
                state["terminated"] = True
                return _stop_event(
                    f"SteerPlane: stream stopped, session cost ${total:.4f} "
                    f"reached the limit of {format_usd_limit(cost_limit)}."
                )
        return event

    async def relay():
        buffer = b""
        try:
            async for chunk in resp.aiter_bytes():
                buffer += chunk
                while True:
                    match = _EVENT_END.search(buffer)
                    if match is None:
                        break
                    event, buffer = buffer[: match.end()], buffer[match.end() :]
                    out = handle(event)
                    svc.release_db()
                    yield out
                    if state["terminated"]:
                        return
            if buffer.strip():
                yield handle(buffer)
        finally:
            # Count the spend before any await: a client that disconnects
            # cancels this generator at its next await.
            usage = meter.usage
            svc.log_request(
                api_key,
                session,
                model,
                usage.prompt_tokens,
                usage.output_tokens,
                cost_for_usage(normalized, usage),
                (time.time() - start_time) * 1000,
                "blocked"
                if state["refused"]
                else ("terminated" if state["terminated"] else "completed"),
                (
                    tool_gate.refusal.message
                    if state["refused"]
                    else "Mid-stream cost ceiling exceeded"
                )
                if state["terminated"]
                else None,
                extra_metadata={**metadata, **_usage_metadata(usage), "streamed": True},
            )
            try:
                await resp.aclose()
            finally:
                if owns_client:
                    await client.aclose()

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={
            **_passthrough_headers(resp),
            **session_header,
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-SteerPlane-Session-Cost": str(session_cost_before),
        },
    )


@router.post("/messages/count_tokens")
@frees_connection
async def count_tokens(request: Request, db: Session = Depends(get_db)):
    """Forward a token count to Anthropic. Needs a valid key; isn't a billed step."""
    svc = GatewayService(db)
    _api_key, provider_key, error = await _authenticate(request, svc)
    if error is not None:
        return error

    raw_body = await request.body()
    client, owns_client = _client_for(request)
    svc.release_db()
    try:
        resp = await client.post(
            _upstream_url("/v1/messages/count_tokens", request),
            headers=_upstream_headers(request, provider_key),
            content=raw_body,
        )
    except httpx.TimeoutException:
        return anthropic_error(
            504, "timeout_error", "SteerPlane: Anthropic did not answer in time.", retry=True
        )
    except httpx.TransportError:
        return anthropic_error(
            502, "api_error", "SteerPlane: could not reach Anthropic.", retry=True
        )
    finally:
        if owns_client:
            await client.aclose()
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=_passthrough_headers(resp),
        media_type=resp.headers.get("content-type", "application/json"),
    )
