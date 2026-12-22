"""
OpenAI-compatible gateway routes.
"""

import json
import logging
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..config import settings
from ..db.database import frees_connection, get_db
from ..services.gateway_actions import OpenAIStreamGate, ToolGate, openai_tool_names
from ..services.gateway_service import (
    GatewayService,
    GatewaySession,
    MODEL_PRICING,
    calculate_cost,
    cost_for_usage,
    format_usd_limit,
    gateway_state_store,
    normalize_model_name,
    persist_gateway_request,
)
from ..services.anthropic_translate import (
    StreamTranslator,
    TranslationError,
    anthropic_to_openai,
    openai_to_anthropic,
)
from ..services.stream_usage import AnthropicStreamUsage
from ..services.usage_cost import anthropic_usage


router = APIRouter(prefix="/gateway/v1", tags=["Gateway"])
logger = logging.getLogger("steerplane.gateway")

UPSTREAM_TIMEOUT_SEC = 120.0


def build_upstream_client() -> httpx.AsyncClient:
    """The pooled client the app opens at startup and shares across gateway calls."""
    return httpx.AsyncClient(
        timeout=UPSTREAM_TIMEOUT_SEC,
        limits=httpx.Limits(
            max_connections=200, max_keepalive_connections=100, keepalive_expiry=60.0
        ),
    )


def _persist_after_response(bind, *args, **kwargs) -> None:
    """Write the request to the database after the response has been sent.

    Enforcement counters were already updated before the response, so a slow
    or failed write never lets a request past a limit; it only delays or loses
    the dashboard row.
    """
    try:
        with Session(bind=bind, autoflush=False) as db:
            persist_gateway_request(db, *args, **kwargs)
    except Exception:  # pragma: no cover - logged, never raised to the client
        logger.exception("gateway: failed to persist request telemetry")


PROVIDER_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


def _detect_provider(model: str) -> str:
    if model.lower().startswith("claude"):
        return "anthropic"
    return "openai"


def _get_provider_url(provider: str) -> str:
    return PROVIDER_URLS.get(provider, PROVIDER_URLS["openai"])


def _provider_error_payload(resp: httpx.Response) -> dict:
    try:
        payload = resp.json()
    except ValueError:
        payload = {"error": resp.text}
    return payload


@router.post("/chat/completions")
@frees_connection
async def chat_completions(request: Request, db: Session = Depends(get_db)):
    """Proxy chat completions through SteerPlane enforcement."""
    svc = GatewayService(db)

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing Authorization header with SteerPlane API key",
        )

    sp_key = auth_header.replace("Bearer ", "").strip()
    if not sp_key.startswith("sk_sp_"):
        raise HTTPException(
            status_code=401,
            detail="Invalid SteerPlane API key format. Expected sk_sp_...",
        )

    api_key = svc.validate_api_key(sp_key)
    if not api_key:
        raise HTTPException(status_code=401, detail="Invalid or inactive API key")

    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    model = body.get("model", "gpt-4o")
    messages = body.get("messages", [])
    is_streaming = body.get("stream", False)
    requested_session_id = request.headers.get("X-SteerPlane-Session-ID", "")

    if not messages:
        raise HTTPException(status_code=400, detail="'messages' field is required")

    decision = svc.pre_request_checks(
        api_key,
        model,
        messages,
        requested_session_id,
    )
    session = decision.session
    if decision.decision != "allow":
        svc.log_blocked_request(api_key, session, model, decision.reason)
        raise HTTPException(
            status_code=429,
            detail={
                "error": "request_blocked",
                "message": decision.reason,
                "type": "steerplane_enforcement",
                "session_id": session.session_id,
            },
        )

    llm_api_key = svc.resolve_provider_key(api_key, request.headers.get("X-LLM-API-Key", ""))
    if not llm_api_key:
        raise HTTPException(
            status_code=400,
            detail="No provider key available: send the X-LLM-API-Key header",
        )

    custom_url = request.headers.get("X-Provider-URL", "")
    if custom_url:
        provider_url = custom_url.rstrip("/")
        if provider_url not in settings.ALLOWED_PROVIDER_URLS:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Custom provider URLs are disabled for this deployment. "
                    "Set STEERPLANE_ALLOWED_PROVIDER_URLS to allow specific upstreams."
                ),
            )
        provider = "openai"
    else:
        provider = _detect_provider(model)
        provider_url = _get_provider_url(provider)

    start_time = time.time()

    if provider == "anthropic":
        forward_headers = {
            "x-api-key": llm_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        # Messages, system prompt, tools, tool calls and tool results are all
        # translated, so an OpenAI client's tool loop works against Claude.
        try:
            proxy_body = openai_to_anthropic(body, model)
        except TranslationError as exc:
            raise HTTPException(
                status_code=400, detail=f"Can't send this to Claude: {exc}"
            ) from exc

        target_url = f"{provider_url}/v1/messages"
    else:
        forward_headers = {
            "Authorization": f"Bearer {llm_api_key}",
            "Content-Type": "application/json",
        }
        target_url = f"{provider_url}/chat/completions"
        proxy_body = body

    # The app's pooled client when it is running with its lifespan; a one-off
    # client otherwise (e.g. a TestClient used without `with`).
    client = getattr(request.app.state, "upstream_client", None)
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SEC)

    try:
        if is_streaming:
            # The stream outlives this call, so _handle_streaming decides when a
            # one-off client may close: after the last chunk, never before.
            return await _handle_streaming(
                client=client,
                target_url=target_url,
                headers=forward_headers,
                body=proxy_body,
                svc=svc,
                api_key=api_key,
                session=session,
                model=model,
                start_time=start_time,
                provider=provider,
                owns_client=owns_client,
                include_usage=bool((body.get("stream_options") or {}).get("include_usage")),
            )
        svc.release_db()
        try:
            if provider == "anthropic":
                resp = await client.post(target_url, headers=forward_headers, json=proxy_body)
            else:
                # The OpenAI body is forwarded unchanged: send the bytes we received
                # instead of re-encoding them.
                resp = await client.post(target_url, headers=forward_headers, content=raw_body)
        finally:
            if owns_client:
                await client.aclose()
    except httpx.TimeoutException as exc:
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
        )
        raise HTTPException(status_code=504, detail="LLM provider request timed out") from exc
    except httpx.ConnectError as exc:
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
        )
        raise HTTPException(
            status_code=502,
            detail=f"Failed to connect to LLM provider: {exc}",
        ) from exc

    latency_ms = (time.time() - start_time) * 1000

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
        )
        return JSONResponse(
            status_code=resp.status_code,
            content=_provider_error_payload(resp),
            headers={"X-SteerPlane-Session-ID": session.session_id},
        )

    response_data = resp.json()

    call_usage = None
    if provider == "anthropic":
        # input_tokens excludes prompt-cache reads and writes; they are priced
        # separately and counted in the input total (usage_cost.py).
        call_usage = anthropic_usage(response_data.get("usage"))
        input_tokens = call_usage.prompt_tokens if call_usage else 0
        output_tokens = call_usage.output_tokens if call_usage else 0

        response_data = anthropic_to_openai(response_data, model, input_tokens, output_tokens)
    else:
        usage = response_data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0)
        output_tokens = usage.get("completion_tokens", 0)

    normalized_model = normalize_model_name(model)
    if call_usage is not None:
        cost = cost_for_usage(normalized_model, call_usage)
    else:
        cost = calculate_cost(normalized_model, input_tokens, output_tokens)

    # Action rules: a reply asking for a refused tool is never delivered.
    refusal = ToolGate(db, gateway_state_store(), api_key.key_hash).check(
        openai_tool_names(response_data)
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
            extra_metadata={"refused_tool": refusal.tool, "rule": refusal.rule},
        )
        return JSONResponse(
            status_code=429 if refusal.code == "rate_limited" else 403,
            content=refusal.payload(session.session_id),
            headers={"X-SteerPlane-Session-ID": session.session_id},
        )

    # Limits see this request now; the database row is written after the response.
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
    )

    session_cost = svc.get_session_cost(session)
    response_data["steerplane"] = {
        "cost_usd": cost,
        "session_cost_usd": session_cost,
        "cost_limit_usd": svc.get_session_cost_limit(api_key, session),
        "monthly_cost_usd": svc.get_monthly_cost(api_key),
        "monthly_cost_limit_usd": api_key.max_cost_monthly,
        "request_number": (api_key.total_requests or 0) + 1,
        "session_id": session.session_id,
    }

    return JSONResponse(
        content=response_data,
        headers={
            "X-SteerPlane-Session-ID": session.session_id,
            "X-SteerPlane-Session-Cost": str(session_cost),
        },
        background=persist,
    )


async def _handle_streaming(
    client: httpx.AsyncClient,
    target_url: str,
    headers: dict,
    body: dict,
    svc: GatewayService,
    api_key,
    session: GatewaySession,
    model: str,
    start_time: float,
    provider: str = "openai",
    owns_client: bool = True,
    include_usage: bool = False,
):
    """
    Handle streaming LLM responses with real-time chunk forwarding.

    Key behaviors:
    - Every SSE chunk is forwarded to the client immediately as it arrives
    - Token counts are accumulated during the stream
    - If cost ceiling is exceeded mid-stream, the stream is killed and a
      termination event is injected
    - Works with OpenAI and Anthropic upstreams; Claude's events are converted
      to OpenAI ``chat.completion.chunk`` lines for the client
    """
    import json as _json

    if provider != "anthropic":
        body.setdefault("stream_options", {})
        body["stream_options"]["include_usage"] = True
    else:
        body["stream"] = True

    req = client.build_request(
        "POST",
        target_url,
        headers=headers,
        json=body,
    )
    svc.release_db()
    try:
        resp = await client.send(req, stream=True)
    except BaseException:
        if owns_client:
            await client.aclose()
        raise

    if resp.status_code != 200:
        content = await resp.aread()
        await resp.aclose()
        if owns_client:
            await client.aclose()
        return JSONResponse(
            status_code=resp.status_code,
            content={"error": content.decode()},
            headers={"X-SteerPlane-Session-ID": session.session_id},
        )

    # Mutable accumulator shared between generator and finally block
    stream_state = {
        "input_tokens": 0,
        "output_tokens": 0,
        "terminated_mid_stream": False,
        "chunks_forwarded": 0,
    }
    anthropic_meter = AnthropicStreamUsage() if provider == "anthropic" else None
    translator = StreamTranslator(model, include_usage) if provider == "anthropic" else None

    tool_gate = OpenAIStreamGate(ToolGate(svc.db, gateway_state_store(), api_key.key_hash))

    # Pre-compute cost ceiling for mid-stream check
    cost_limit = svc.get_session_cost_limit(api_key, session)
    session_cost_before = svc.get_session_cost(session)

    async def stream_generator():
        svc.release_db()
        try:
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue

                # --- Parse usage, branching on provider FIRST ---
                # Both OpenAI and Anthropic emit `data: ` lines, so the provider
                # check must come before the `data:` check — otherwise Anthropic
                # chunks fall into the OpenAI parser, usage is never extracted,
                # and the mid-stream cost kill (below) can never fire for Claude.
                out_lines = [line]
                if provider == "anthropic":
                    # `event:` lines are dropped: the client gets OpenAI chunks.
                    out_lines = []
                    if line.startswith("data: "):
                        try:
                            event = _json.loads(line[6:])
                        except ValueError:
                            event = None
                        if isinstance(event, dict):
                            anthropic_meter.observe(event)
                            current = anthropic_meter.usage
                            stream_state["input_tokens"] = current.prompt_tokens
                            stream_state["output_tokens"] = current.output_tokens
                            out_lines = [
                                f"data: {_json.dumps(c)}"
                                for c in translator.feed(event, anthropic_meter.usage)
                            ]
                else:
                    # --- OpenAI SSE format ---
                    if line.startswith("data: "):
                        data = line[6:]
                        if data.strip() == "[DONE]":
                            yield "data: [DONE]\n\n"
                            break

                        try:
                            chunk = _json.loads(data)

                            # Authoritative usage from the final chunk (stream_options)
                            if "usage" in chunk and chunk["usage"]:
                                stream_state["input_tokens"] = chunk["usage"].get(
                                    "prompt_tokens", stream_state["input_tokens"]
                                )
                                stream_state["output_tokens"] = chunk["usage"].get(
                                    "completion_tokens", stream_state["output_tokens"]
                                )

                            # Estimate output tokens from delta content length
                            choices = chunk.get("choices", [])
                            if choices:
                                delta = choices[0].get("delta", {})
                                content = delta.get("content", "")
                                if content:
                                    # Rough estimate: ~4 chars per token
                                    stream_state["output_tokens"] += max(1, len(content) // 4)

                        except (ValueError, KeyError):
                            pass

                # --- Mid-stream cost enforcement ---
                normalized = normalize_model_name(model)
                if anthropic_meter is not None:
                    running_cost = cost_for_usage(normalized, anthropic_meter.usage)
                else:
                    running_cost = calculate_cost(
                        normalized,
                        stream_state["input_tokens"],
                        stream_state["output_tokens"],
                    )
                total_session_cost = session_cost_before + running_cost

                if cost_limit and total_session_cost >= cost_limit:
                    # Kill the stream — inject termination event
                    termination_event = {
                        "error": {
                            "type": "steerplane_enforcement",
                            "message": (
                                f"Stream terminated: session cost ${total_session_cost:.4f} "
                                f"exceeded ceiling {format_usd_limit(cost_limit)}"
                            ),
                            "code": "cost_limit_exceeded",
                            "session_id": session.session_id,
                        }
                    }
                    yield f"data: {_json.dumps(termination_event)}\n\n"
                    yield "data: [DONE]\n\n"
                    stream_state["terminated_mid_stream"] = True
                    break

                # Action rules: a refused tool call is never forwarded.
                for out in out_lines:
                    if not out.startswith("data: ") or out[6:].strip() == "[DONE]":
                        continue
                    try:
                        parsed = _json.loads(out[6:])
                    except ValueError:
                        continue
                    if isinstance(parsed, dict) and not tool_gate.filter(parsed):
                        break
                if tool_gate.refusal is not None:
                    yield f"data: {_json.dumps(tool_gate.refusal.payload(session.session_id))}\n\n"
                    yield "data: [DONE]\n\n"
                    stream_state["refused"] = True
                    break

                # Forward the chunk immediately
                svc.release_db()
                for out in out_lines:
                    stream_state["chunks_forwarded"] += 1
                    yield f"{out}\n\n"

            if (
                translator is not None
                and not stream_state["terminated_mid_stream"]
                and not stream_state.get("refused")
            ):
                yield "data: [DONE]\n\n"

        finally:
            # Log the completed (or terminated) stream. Before the awaits below: a
            # client that disconnects cancels this task at the first await, and
            # that spend must still count against the limit.
            latency_ms = (time.time() - start_time) * 1000
            normalized = normalize_model_name(model)
            if anthropic_meter is not None:
                cost = cost_for_usage(normalized, anthropic_meter.usage)
            else:
                cost = calculate_cost(
                    normalized,
                    stream_state["input_tokens"],
                    stream_state["output_tokens"],
                )
            status = "terminated" if stream_state["terminated_mid_stream"] else None
            error_msg = (
                "Mid-stream cost ceiling exceeded"
                if stream_state["terminated_mid_stream"]
                else None
            )
            if stream_state.get("refused") and tool_gate.refusal is not None:
                status, error_msg = "blocked", tool_gate.refusal.message

            svc.log_request(
                api_key,
                session,
                model,
                stream_state["input_tokens"],
                stream_state["output_tokens"],
                cost,
                latency_ms,
                status,
                error_msg,
            )

            try:
                await resp.aclose()
            finally:
                if owns_client:
                    await client.aclose()

    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-SteerPlane-Session-ID": session.session_id,
            "X-SteerPlane-Session-Cost": str(session_cost_before),
        },
    )


@router.get("/models")
async def list_models(
    request: Request,
    db: Session = Depends(get_db),
    limit: int | None = None,
    after_id: str | None = None,
):
    """List priced models, readable by OpenAI and Anthropic clients alike.

    Each entry has the OpenAI fields (``id``, ``object``) and the Anthropic
    ones (``type``, ``display_name``, ``created_at``), and the page carries
    Anthropic's ``has_more`` / ``first_id`` / ``last_id``. Claude Code's model
    discovery calls ``GET /v1/models?limit=1000`` with a 3-second timeout and
    treats a redirect as failure, so this answers directly. The key may come in
    ``Authorization: Bearer`` or ``x-api-key``.
    """
    svc = GatewayService(db)

    auth_header = request.headers.get("Authorization", "")
    candidates = [
        auth_header[7:].strip() if auth_header[:7].lower() == "bearer " else "",
        request.headers.get("x-api-key", "").strip(),
    ]
    sp_key = next((value for value in candidates if value.startswith("sk_sp_")), "")
    if sp_key and not svc.validate_api_key(sp_key):
        raise HTTPException(status_code=401, detail="Invalid API key")

    models = []
    for model_id, pricing in MODEL_PRICING.items():
        if model_id == "default" or (model_id.startswith("claude-") and "-latest" in model_id):
            continue  # "claude-opus-latest" is OpenRouter's name; Anthropic has no such id
        models.append(
            {
                "id": model_id,
                "object": "model",
                "type": "model",
                "display_name": model_id,
                # Release dates aren't tracked; Anthropic's API uses the epoch
                # when a date is unknown.
                "created_at": "1970-01-01T00:00:00Z",
                "pricing": {
                    "input_per_1m": pricing["input"],
                    "output_per_1m": pricing["output"],
                },
            }
        )

    if after_id:
        ids = [m["id"] for m in models]
        models = models[ids.index(after_id) + 1 :] if after_id in ids else []
    has_more = False
    if limit is not None and limit >= 1 and len(models) > limit:
        models, has_more = models[:limit], True

    return {
        "object": "list",
        "data": models,
        "has_more": has_more,
        "first_id": models[0]["id"] if models else None,
        "last_id": models[-1]["id"] if models else None,
    }
