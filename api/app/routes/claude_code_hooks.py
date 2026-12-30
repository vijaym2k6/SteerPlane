"""
Coding-agent hooks: ``POST /hooks/claude-code`` and ``POST /hooks/{agent}``.

``/hooks/{agent}`` serves Codex, Antigravity, OpenCode, OpenClaw, Gemini CLI and
GitHub Copilot CLI (``steerplane <agent> install``). Their hook commands and
plugins translate each agent's events into one shape, described on
``coding_agent_hook`` below, and get the same checks as Claude Code. Policies
named after the agent apply to it; policies named ``coding-agents...`` apply to
every agent, Claude Code included.

Set up with ``steerplane claude-code install`` (Python SDK 1.2.1+), pointing
``STEERPLANE_API_URL`` (or ``STEERPLANE_HOOK_URL``) at this server and
``STEERPLANE_API_KEY`` at a key created here. One Claude Code session is one run
on the dashboard, the same run its model calls use if they also go through the
gateway (both use Claude Code's session id).

What each event does:

* ``PreToolUse`` (an http hook): the tool call is checked before it runs against
  the active policies whose name starts with ``claude-code`` (deny patterns,
  allow patterns and patterns that need approval, matched against the tool name
  and against ``Tool(argument)``, for example ``Bash(git push*)``), and against
  the key's spend limits and the server's token limit. Refused calls never run;
  "needs approval" makes Claude Code ask the user.
* ``UserPromptSubmit``: refused once the session or key is over a limit.
* Every event may carry ``steerplane_usage``: the token counts of the model calls
  the command hook read from the transcript. They are priced here (never by the
  client), added to the run once each and counted toward the limits.
* ``SessionEnd`` marks the run completed. New activity opens it again.

A missing, wrong or revoked key is answered with a refusal, never with "no
objection", so a tool call can't run unchecked by mistake.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..config import settings
from ..db.database import frees_connection, get_db
from ..models.step import Step
from ..services.gateway_service import (
    format_usd_limit,
    GatewayService,
    _state_store,
    cost_for_usage,
    normalize_model_name,
    reopen_run,
)
from ..services.policy_service import (
    CODING_AGENTS,
    PolicyService,
    hook_policy_prefixes,
)
from ..services.usage_cost import TokenUsage, _count

router = APIRouter(prefix="/hooks", tags=["Claude Code hooks"])
logger = logging.getLogger("steerplane.hooks")

_MAX_USAGE_ITEMS = 500
_SPEEDS = ("fast", "standard")
_FIELD_CAP = 128
_ARG_CAP = 500  # characters of a command that are saved; the checks read all of it
_CHECK_CAP = 131_072  # the longest command Linux runs; a longer one isn't checked in part
_LIMIT_STOP = "claude_code_limit"
# The input field that says what a built-in tool acts on.
_ARGUMENT_FIELDS = ("command", "file_path", "notebook_path", "url", "pattern", "query", "path")


# ─── decisions ───────────────────────────────────────────────────────────


class Decision:
    def __init__(self, verdict: str | None = None, reason: str = "", rule: str = ""):
        self.verdict = verdict  # "deny", "ask" or None (no objection)
        self.reason = reason
        self.rule = rule


NO_OBJECTION = Decision()

# In these modes Claude Code decides about its own file changes (rm, mv, cp, sed, mkdir,
# touch, "> file", Write, Edit) and passes over a hook's "ask", so nobody would be asked.
# Seen in 2.1.358. A "deny" always holds.
NOBODY_ASKED = {
    "bypassPermissions": "bypass permissions",
    "auto": "auto",
    "plan": "plan",
}
_CHANGES_FILES = re.compile(
    r"(?<![\w.-])(?<!docker )(?<!npm )(?:rm|rmdir|mv|cp|sed|mkdir|touch|tee|"
    r"del|erase|rd|ri|md|ni|sc|ac|clc|cli|cpi|copy|mi|move|rni|ren|"
    r"(?:add|clear|copy|move|new|out|remove|rename|set)-(?:content|item|itemproperty|file))"
    r"(?:\.exe)?(?![\w-])|>",
    re.IGNORECASE,
)
_HARMLESS_REDIRECT = re.compile(
    r"[0-9*&]?>+\s*(?:&\s*[0-9-]|/dev/null\b|\$null\b|nul\b)|[=-]>", re.I
)


def asked_in_vain(tool: str, command: str, mode: object) -> bool:
    """Whether Claude Code would run this call without asking, whatever a hook answers."""
    if not isinstance(mode, str) or mode not in NOBODY_ASKED:
        return False
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return True
    plain = re.sub(r"[\"'`^\\]", "", _HARMLESS_REDIRECT.sub(" ", command))
    return tool in ("Bash", "PowerShell", "Monitor") and bool(_CHANGES_FILES.search(plain))


def settle(decision: Decision, tool: str, command: str, mode: object) -> Decision:
    """Turn an "ask" that would never reach a person into a refusal that says so."""
    if decision.verdict != "ask" or not asked_in_vain(tool, command, mode):
        return decision
    return Decision(
        "deny",
        f"{decision.reason} Claude Code doesn't ask a person for this in {NOBODY_ASKED[mode]} "
        "mode, so it was refused. Run it yourself, or switch to the default mode to be asked.",
        decision.rule,
    )


def _reply(event: str, decision: Decision) -> dict:
    """The decision in the shape each Claude Code event reads."""
    if decision.verdict is None:
        return {}
    if event == "PreToolUse":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision.verdict,
                "permissionDecisionReason": f"SteerPlane: {decision.reason}",
            }
        }
    if event == "UserPromptSubmit" and decision.verdict == "deny":
        return {"decision": "block", "reason": f"SteerPlane: {decision.reason}"}
    return {}


def _steerplane_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    candidates = [auth[7:].strip() if auth[:7].lower() == "bearer " else ""]
    candidates.append(request.headers.get("x-api-key", "").strip())
    return next((c for c in candidates if c.startswith("sk_sp_")), "")


# ─── tool calls and policies ─────────────────────────────────────────────


def tool_argument(tool_input: Any) -> str:
    """What the tool acts on: the shell command, file path, URL or search pattern."""
    if not isinstance(tool_input, dict):
        return ""
    for field in _ARGUMENT_FIELDS:
        value = tool_input.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def _forms(tool: str, arguments: list[str], alias: str = "") -> list[str]:
    """The names a pattern is matched against: ``Tool`` and ``Tool(argument)``.

    ``alias`` is the Claude Code name of another agent's tool (``Bash`` for
    Codex's ``Bash``, OpenCode's ``bash`` or Antigravity's ``run_command``), so a
    "coding-agents" policy written once applies to every agent.
    """
    names = [tool] + ([alias] if alias and alias != tool else [])
    forms: list[str] = []
    for name in names:
        forms.append(name)
        for argument in arguments or [""]:
            forms.append(f"{name}({argument})")
    return forms


def _matches(tool: str, argument: str, patterns: list, *, arguments=None, alias="") -> str | None:
    """The first pattern that matches ``tool`` or ``tool(argument)``.

    ``Bash`` matches every Bash call; ``Bash(git push*)`` matches the command.
    Patterns are glob patterns and are case-sensitive, like the SDK's.
    """
    forms = _forms(tool, list(arguments) if arguments is not None else [argument], alias)
    for pattern in patterns or []:
        if isinstance(pattern, str) and any(fnmatch.fnmatchcase(f, pattern) for f in forms):
            return pattern
    return None


def policy_decision(
    db: Session,
    tool: str,
    argument: str,
    *,
    agent: str = "claude-code",
    arguments: list[str] | None = None,
    alias: str = "",
) -> Decision:
    """Check one tool call against the active policies for this agent.

    Policies apply when their name starts with the agent's name (``claude-code``,
    ``codex``...) or with ``coding-agents`` (every agent). Deny wins over
    everything; a policy with an allow list refuses what it doesn't list; a
    "needs approval" pattern asks the user.
    """
    prefixes = hook_policy_prefixes(agent)
    policies, _ = PolicyService(db).list_policies(active_only=True, limit=500, offset=0)
    policies = [p for p in policies if (p.name or "").strip().lower().startswith(prefixes)]
    kw = {"arguments": arguments, "alias": alias}
    for policy in policies:
        hit = _matches(tool, argument, policy.denied_actions, **kw)
        if hit:
            return Decision("deny", f"policy '{policy.name}' denies {hit}.", policy.name)
    for policy in policies:
        if policy.allowed_actions and not _matches(tool, argument, policy.allowed_actions, **kw):
            return Decision(
                "deny", f"policy '{policy.name}' doesn't allow this {tool} call.", policy.name
            )
    for policy in policies:
        hit = _matches(tool, argument, policy.require_approval, **kw)
        if hit:
            return Decision(
                "ask", f"policy '{policy.name}' asks a person to approve {hit}.", policy.name
            )
    return NO_OBJECTION


# ─── usage ───────────────────────────────────────────────────────────────


def usage_items(
    payload: dict, field: str = "steerplane_usage"
) -> list[tuple[str, str, TokenUsage]]:
    """Model calls the command hook read from the transcript, validated."""
    raw = payload.get(field)
    if not isinstance(raw, list):
        return []
    items = []
    for item in raw[:_MAX_USAGE_ITEMS]:
        if not isinstance(item, dict):
            continue
        message_id, model = item.get("message_id"), item.get("model")
        if not (isinstance(message_id, str) and message_id and isinstance(model, str) and model):
            continue
        write_5m = _count(item.get("cache_creation_5m_tokens"))
        write_1h = _count(item.get("cache_creation_1h_tokens"))
        if not (write_5m or write_1h):
            write_5m = _count(item.get("cache_creation_input_tokens"))
        speed = item.get("speed")
        usage = TokenUsage(
            input_tokens=_count(item.get("input_tokens")),
            output_tokens=_count(item.get("output_tokens")),
            cache_read_tokens=_count(item.get("cache_read_input_tokens")),
            cache_write_5m_tokens=write_5m,
            cache_write_1h_tokens=write_1h,
            web_search_requests=_count(item.get("web_search_requests")),
            speed=speed if speed in _SPEEDS else None,
        )
        items.append((message_id[:_FIELD_CAP], model[:100], usage))
    return items


def _seen_key(run_id: str) -> str:
    return f"cc_seen:{run_id}"


def _charged_items(svc: GatewayService, session, event: str, payload: dict) -> list:
    """The reported model calls to charge: not those a chat made before SteerPlane saw it.

    A hook reads a chat's file from the start, so opening an old chat for the
    first time reports every past model call at once. They happened before the
    limits applied, so they are neither charged nor counted. A chat seen before,
    or one that has a run, is charged in full.

    Claude Code's hook splits a long history into full lists sent as PostToolUse,
    followed by the event itself, so full lists before the first prompt are old too.
    """
    items = usage_items(payload)
    if not session.explicit:  # no session id: an old chat can't be told from a new one
        return items
    more_to_come = f"hook_history:{session.run_id}"  # set while a long history arrives
    first = _state_store.add_to_set(f"hook_seen:{session.run_id}", "1")
    in_history = not _state_store.add_to_set(more_to_come, "1")
    known = not in_history and not (first and svc.get_run(session.run_id) is None)
    raw = payload.get("steerplane_usage")
    prompt = event == "UserPromptSubmit"
    old = not known and (prompt or (isinstance(raw, list) and len(raw) >= _MAX_USAGE_ITEMS))
    if prompt or not old:
        _state_store.delete_set(more_to_come)
    if not old:
        return items
    for message_id, _model, _usage in items:  # not charged if they are reported again either
        _state_store.add_to_set(_seen_key(session.run_id), message_id)
    return []


def record_usage(
    svc: GatewayService, api_key, session, items, source: str = "claude_code_usage"
) -> int:
    """Add model calls to the session's run, each once. Returns how many were new.

    One step per model per event, so a long session doesn't become thousands of
    rows. Tokens include prompt-cache reads and writes.
    """
    totals: dict[str, dict[str, Any]] = {}
    for message_id, model, usage in items:
        if not _state_store.add_to_set(_seen_key(session.run_id), message_id):
            continue
        name = normalize_model_name(model)
        agg = totals.setdefault(
            name,
            {
                "cost": 0.0,
                "messages": 0,
                "input": 0,
                "output": 0,
                "cache_read": 0,
                "cache_write": 0,
            },
        )
        agg["cost"] += cost_for_usage(name, usage)
        agg["messages"] += 1
        agg["input"] += usage.input_tokens
        agg["output"] += usage.output_tokens
        agg["cache_read"] += usage.cache_read_tokens
        agg["cache_write"] += usage.cache_write_tokens
    if not totals:
        return 0
    try:
        run = svc.ensure_run(api_key, session)
        reopen_run(run)
        now = datetime.now(timezone.utc)
        for model, agg in totals.items():
            tokens = agg["input"] + agg["output"] + agg["cache_read"] + agg["cache_write"]
            step_number = svc.record_usage(api_key, session, agg["cost"], tokens)
            svc.db.add(
                Step(
                    run_id=session.run_id,
                    step_number=step_number,
                    action=f"llm:{model}"[:200],
                    tokens=tokens,
                    cost_usd=agg["cost"],
                    latency_ms=0.0,
                    status="completed",
                    metadata_json={
                        "source": source,
                        "model": model,
                        "messages": agg["messages"],
                        "input_tokens": agg["input"],
                        "output_tokens": agg["output"],
                        "cache_read_tokens": agg["cache_read"],
                        "cache_write_tokens": agg["cache_write"],
                        "session_id": session.session_id,
                    },
                    timestamp=now,
                )
            )
            run.total_steps = max(run.total_steps or 0, step_number)
            run.total_cost = (run.total_cost or 0.0) + agg["cost"]
            run.total_tokens = (run.total_tokens or 0) + tokens
            api_key.total_requests = (api_key.total_requests or 0) + agg["messages"]
            api_key.total_cost = (api_key.total_cost or 0.0) + agg["cost"]
            api_key.total_tokens = (api_key.total_tokens or 0) + tokens
            api_key.last_used_at = now
        svc.db.commit()
    except Exception:  # pragma: no cover - usage must never break the hook
        svc.db.rollback()
        logger.exception("hooks: failed to record usage")
        return 0
    return sum(agg["messages"] for agg in totals.values())


# ─── limits and the run's state ──────────────────────────────────────────


def over_limit(svc: GatewayService, api_key, session) -> Decision:
    """The key's cost per run and monthly budget, and the server's token limit."""
    ok, reason, _ = svc.check_cost_limit(api_key, session)
    if ok:
        return NO_OBJECTION
    return Decision("deny", f"{reason}. Raise the limit to carry on.", "limits")


def over_limit_with_estimate(svc: GatewayService, api_key, session, payload: dict) -> Decision:
    """The same limits, counting an estimate of a turn that hasn't ended yet.

    Cursor gives token counts only when a turn ends, so its hook sends an
    estimate with each tool call. It is never recorded and never stops the run:
    it only refuses the call, and the exact counts replace it at the turn's end.
    """
    cost, tokens = 0.0, 0
    for _, model, usage in usage_items(payload, "steerplane_turn_estimate")[:20]:
        cost += cost_for_usage(normalize_model_name(model), usage)
        tokens += usage.input_tokens + usage.output_tokens
        tokens += usage.cache_read_tokens + usage.cache_write_tokens
    if not (cost or tokens):
        return NO_OBJECTION
    for what, spent, cap in (
        ("this run", svc.get_session_cost(session), svc.get_session_cost_limit(api_key, session)),
        ("this month", svc.get_monthly_cost(api_key), api_key.max_cost_monthly),
    ):
        if cap and cost and spent + cost >= cap:
            return Decision(
                "deny",
                f"spend limit reached for {what}: about ${spent + cost:.4f} of "
                f"{format_usd_limit(cap)}, counting an estimate for the current turn. "
                "Stop here and tell the user.",
                "limits",
            )
    token_cap = settings.MAX_TOKENS_PER_RUN
    used = svc.get_session_tokens(session) + tokens
    if token_cap and tokens and used >= token_cap:
        return Decision(
            "deny",
            f"token limit reached: about {used:,} of {token_cap:,} tokens, counting an estimate "
            "for the current turn. Stop here and tell the user.",
            "limits",
        )
    return NO_OBJECTION


def _stopped_by_limit(run) -> bool:
    try:
        details = json.loads(run.error_details or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(details, dict) and details.get("stop") == _LIMIT_STOP


def stop_for_limit(svc: GatewayService, api_key, session, decision: Decision) -> None:
    run = svc.ensure_run(api_key, session)
    if run.status == "terminated":
        return
    run.status = "terminated"
    run.end_time = datetime.now(timezone.utc)
    run.error = decision.reason
    run.error_details = json.dumps({"stop": _LIMIT_STOP})
    svc.db.commit()


def session_gate(svc: GatewayService, api_key, session) -> Decision:
    """Refuse a stopped session; open it again once its limit no longer applies."""
    run = svc.get_run(session.run_id)
    if run is None:
        return NO_OBJECTION
    if run.status == "terminated":
        if not _stopped_by_limit(run) or over_limit(svc, api_key, session).verdict:
            return Decision(
                "deny",
                f"this session was stopped: {run.error or 'stopped by SteerPlane'}",
                "session_stopped",
            )
        run.status, run.end_time, run.error, run.error_details = "running", None, None, None
        svc.db.commit()
    elif reopen_run(run):
        svc.db.commit()
    return NO_OBJECTION


def _record_step(
    svc: GatewayService,
    api_key,
    session,
    action: str,
    decision: Decision,
    meta: dict[str, Any],
    source: str = "claude_code_hook",
) -> None:
    status = {"deny": "blocked", "ask": "ask"}.get(decision.verdict or "", "completed")
    try:
        run = svc.ensure_run(api_key, session)
        if decision.verdict is None:
            reopen_run(run)
        step_number = svc.next_step_number(session.run_id)
        svc.db.add(
            Step(
                run_id=session.run_id,
                step_number=step_number,
                action=action[:200],
                tokens=0,
                cost_usd=0.0,
                latency_ms=0.0,
                status=status,
                error=decision.reason or None,
                metadata_json={
                    "source": source,
                    "decision": decision.verdict or "no_objection",
                    "rule": decision.rule,
                    "session_id": session.session_id,
                    **meta,
                },
                timestamp=datetime.now(timezone.utc),
            )
        )
        run.total_steps = max(run.total_steps or 0, step_number)
        svc.db.commit()
    except Exception:  # pragma: no cover - the decision stands even if the row fails
        svc.db.rollback()
        logger.exception("hooks: failed to record a step")


# ─── the endpoints ───────────────────────────────────────────────────────

_MAX_ARGUMENTS = 500
_SAVED_ARGUMENTS = 8
_SHELLS = frozenset(("Bash", "PowerShell", "Monitor"))


def _arguments(payload: dict) -> list[str]:
    """What another agent's tool acts on, as its hook command extracted it."""
    raw = payload.get("steerplane_arguments")
    if not isinstance(raw, list):
        return []
    return [a for a in raw[:_MAX_ARGUMENTS] if isinstance(a, str) and a]


def _label_run(svc: GatewayService, api_key, session, agent: str) -> None:
    """A new run made by another agent's hook is named after that agent."""
    if agent == "claude-code" or svc.get_run(session.run_id) is not None:
        return
    try:
        run = svc.ensure_run(api_key, session)
        run.agent_name = f"{agent}:{api_key.name}"[:200]
        svc.db.commit()
    except Exception:  # pragma: no cover - a label must never break the hook
        svc.db.rollback()


def handle_event(request: Request, db: Session, payload: Any, agent: str) -> tuple[str, Decision]:
    """Check one hook event from a coding agent. Returns the event name and decision.

    A missing, wrong or revoked key is answered with a refusal, never with "no
    objection", so a tool call can't run unchecked by mistake.
    """
    if not isinstance(payload, dict):
        return "PreToolUse", Decision("deny", "the hook sent a body that isn't a JSON object.")
    event = payload.get("hook_event_name")
    event = event if isinstance(event, str) and event else "PreToolUse"

    svc = GatewayService(db)
    sp_key = _steerplane_key(request)
    if not sp_key:
        where = (
            " and list it in the hook's allowedEnvVars."
            if agent == "claude-code"
            else ", or run the install command again with --save-key."
        )
        return event, Decision(
            "deny",
            "no SteerPlane key reached the hook. Set STEERPLANE_API_KEY to your "
            "SteerPlane key (it starts with sk_sp_)" + where,
        )
    api_key = svc.validate_api_key(sp_key)
    if not api_key:
        return event, Decision("deny", "this SteerPlane key is invalid or was revoked.")

    source = re.sub(r"[^a-z0-9_]", "_", agent)
    raw_session = payload.get("session_id")
    session = svc.resolve_session(api_key, raw_session if isinstance(raw_session, str) else "")
    items = _charged_items(svc, session, event, payload)  # before the run is made
    _label_run(svc, api_key, session, agent)
    record_usage(svc, api_key, session, items, source=f"{source}_usage")

    if event == "UserPromptSubmit":
        decision = session_gate(svc, api_key, session)
        if decision.verdict is None:
            decision = over_limit(svc, api_key, session)
            if decision.verdict:
                stop_for_limit(svc, api_key, session, decision)
        if decision.verdict:
            # The prompt text is never stored.
            _record_step(
                svc,
                api_key,
                session,
                "prompt",
                decision,
                {"tool": "prompt", "argument": ""},
                source=f"{source}_hook",
            )
        return event, decision

    if event != "PreToolUse":
        run = svc.get_run(session.run_id)
        if run is not None and run.status == "running":
            over = over_limit(svc, api_key, session)
            if over.verdict:
                stop_for_limit(svc, api_key, session, over)
        if event == "SessionEnd":
            run = svc.get_run(session.run_id)
            if run is not None and run.status == "running":
                run.status = "completed"
                run.end_time = datetime.now(timezone.utc)
                svc.db.commit()
            _state_store.delete_set(_seen_key(session.run_id))
        return event, NO_OBJECTION

    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return event, Decision("deny", "the hook event has no tool name.")
    tool = tool[:_FIELD_CAP]
    if agent == "claude-code":
        argument = tool_argument(payload.get("tool_input"))
        arguments = [argument]
        alias = ""
    else:
        arguments = _arguments(payload)
        argument = arguments[0] if arguments else ""
        raw_alias = payload.get("steerplane_tool_alias")
        alias = raw_alias[:_FIELD_CAP] if isinstance(raw_alias, str) else ""

    decision = session_gate(svc, api_key, session)
    if decision.verdict is None and any(len(a) > _CHECK_CAP for a in arguments):
        if tool in _SHELLS or alias in _SHELLS:
            decision = Decision("deny", "this command is too long to check.")
        arguments = [a[:_CHECK_CAP] for a in arguments]
        argument = arguments[0]
    if decision.verdict is None:
        decision = policy_decision(
            db, tool, argument, agent=agent, arguments=arguments, alias=alias
        )
    if agent == "claude-code":
        decision = settle(decision, tool, argument, payload.get("permission_mode"))
    if decision.verdict != "deny":
        limit = over_limit(svc, api_key, session)
        if limit.verdict:
            decision = limit
            stop_for_limit(svc, api_key, session, limit)
        else:
            ahead = over_limit_with_estimate(svc, api_key, session, payload)
            if ahead.verdict:
                decision = ahead

    meta: dict[str, Any] = {"tool": tool, "argument": argument[:_ARG_CAP]}
    if alias:
        meta["alias"] = alias
    if len(arguments) > 1:
        meta["arguments"] = [a[:_ARG_CAP] for a in arguments[:_SAVED_ARGUMENTS]]
    for field in ("tool_use_id", "agent_id", "agent_type", "permission_mode"):
        value = payload.get(field)
        if isinstance(value, str) and value:
            meta[field] = value[:_FIELD_CAP]
    _record_step(svc, api_key, session, f"tool:{tool}", decision, meta, source=f"{source}_hook")
    return event, decision


async def _json_body(request: Request) -> Any:
    try:
        return json.loads(await request.body())
    except ValueError:
        return None


@router.post("/claude-code")
@frees_connection
async def claude_code_hook(request: Request, db: Session = Depends(get_db)):
    """Answer one Claude Code hook event, in Claude Code's own reply format."""
    event, decision = handle_event(request, db, await _json_body(request), "claude-code")
    return JSONResponse(_reply(event, decision))


_AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")


@router.post("/{agent}")
@frees_connection
async def coding_agent_hook(agent: str, request: Request, db: Session = Depends(get_db)):
    """Answer one hook event from another coding agent.

    The agent's own hook command or plugin (``steerplane <agent> install``)
    translates the agent's event into this shape and the answer back:

    * ``hook_event_name``: ``PreToolUse``, ``UserPromptSubmit``, ``PostToolUse``,
      ``Stop`` or ``SessionEnd``.
    * ``session_id``; for ``PreToolUse`` also ``tool_name``, the Claude Code name
      of the tool in ``steerplane_tool_alias`` and what it acts on in
      ``steerplane_arguments`` (commands, paths, URLs; never file contents).
    * ``steerplane_usage``: token counts of model calls, as for Claude Code.

    The answer is ``{"decision": "deny" | "ask" | null, "reason": "..."}``.
    """
    agent = agent.strip().lower()
    # Any other tool may post the same shape under its own name
    # (``steerplane hook --name <tool>``), so a new agent needs no server change.
    if agent == "claude-code" or not (agent in CODING_AGENTS or _AGENT_NAME.fullmatch(agent)):
        return JSONResponse(
            {
                "decision": "deny",
                "reason": f"SteerPlane: this server has no hook for '{agent[:40]}'.",
            },
            status_code=404,
        )
    _event, decision = handle_event(request, db, await _json_body(request), agent)
    reason = f"SteerPlane: {decision.reason}" if decision.verdict else ""
    return JSONResponse({"decision": decision.verdict, "reason": reason})
