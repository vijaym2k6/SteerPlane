"""
Gateway checks on what a model asks to do.

Action rules: when a reply asks for tool calls, each tool name is checked
against the active policies (the same set the SDKs load from ``/sdk/policy``),
in the SDK's order: deny list, allow list, rate limits, approval. A refused
reply is never delivered, so the agent never receives the tool call. Rules
match tool names with glob patterns, like the SDK.
"""

from __future__ import annotations

import fnmatch
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from .policy_service import PolicyService, is_hook_policy
from .state_store import StateStore

# ─── Action rules ────────────────────────────────────────────────────────


@dataclass
class Refusal:
    code: str  # policy_violation | approval_required | rate_limited
    message: str
    tool: str = ""
    rule: str = ""
    policy: str = ""

    def payload(self, session_id: str) -> dict:
        return {
            "error": {
                "type": "steerplane_enforcement",
                "code": self.code,
                "message": f"SteerPlane: {self.message}",
                "tool": self.tool or None,
                "rule": self.rule or None,
                "policy": self.policy or None,
                "session_id": session_id,
            }
        }


def _policies(db: Session) -> list:
    policies, _ = PolicyService(db).list_policies(active_only=True, limit=500, offset=0)
    return [p for p in policies if not is_hook_policy(p)]


def _match(name: str, patterns) -> str | None:
    for pattern in patterns or []:
        if isinstance(pattern, str) and fnmatch.fnmatchcase(name, pattern):
            return pattern
    return None


def _rate_specs(policy) -> list[tuple[str, int, float]]:
    out = []
    for spec in policy.rate_limits or []:
        if not isinstance(spec, dict):
            continue
        pattern = spec.get("pattern") or spec.get("action")
        count = spec.get("max_count", spec.get("max_calls"))
        window = spec.get("window_seconds")
        try:
            if pattern and count is not None and window:
                out.append((str(pattern), int(count), float(window)))
        except (TypeError, ValueError):
            continue
    return out


class ToolGate:
    """Checks the tool calls in one reply. Policies load only if there are calls."""

    def __init__(self, db: Session, store: StateStore, key_hash: str):
        self._db = db
        self._store = store
        self._key = key_hash
        self._loaded: list | None = None

    @property
    def policies(self) -> list:
        if self._loaded is None:
            self._loaded = _policies(self._db)
        return self._loaded

    def check(self, names: list[str]) -> Refusal | None:
        names = [n for n in names if isinstance(n, str) and n]
        if not names or not self.policies:
            return None
        for name in names:
            refusal = self._check_one(name)
            if refusal:
                return refusal
        return None

    def _check_one(self, name: str) -> Refusal | None:
        for p in self.policies:
            hit = _match(name, p.denied_actions)
            if hit:
                return Refusal(
                    "policy_violation",
                    f"policy '{p.name}' denies {name} (rule {hit}). The tool call was not delivered.",
                    name,
                    f"deny:{hit}",
                    p.name,
                )
        for p in self.policies:
            if p.allowed_actions and not _match(name, p.allowed_actions):
                return Refusal(
                    "policy_violation",
                    f"policy '{p.name}' doesn't allow {name}. The tool call was not delivered.",
                    name,
                    "allow_list",
                    p.name,
                )
        now = time.time()
        for p in self.policies:
            for pattern, max_count, window in _rate_specs(p):
                if not fnmatch.fnmatchcase(name, pattern):
                    continue
                key = f"gw_tool_rate:{self._key}:{p.id}:{pattern}"
                history = self._store.append_loop(key, repr(now), max(max_count + 1, 2))
                recent = [t for t in history if _float(t) >= now - window]
                if len(recent) > max_count:
                    return Refusal(
                        "rate_limited",
                        f"policy '{p.name}' allows {max_count} {pattern} calls per "
                        f"{window:g}s. The tool call was not delivered.",
                        name,
                        f"rate:{pattern}",
                        p.name,
                    )
        for p in self.policies:
            hit = _match(name, p.require_approval)
            if hit:
                return Refusal(
                    "approval_required",
                    f"policy '{p.name}' needs a person to approve {name} (rule {hit}). "
                    "This self-hosted gateway has no approval service, so the tool call "
                    "was not delivered.",
                    name,
                    f"approval:{hit}",
                    p.name,
                )
        return None


def _float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def openai_tool_names(response: dict) -> list[str]:
    names = []
    for choice in response.get("choices") or []:
        message = (choice or {}).get("message") or {}
        for call in message.get("tool_calls") or []:
            name = ((call or {}).get("function") or {}).get("name")
            if name:
                names.append(name)
        legacy = message.get("function_call")
        if isinstance(legacy, dict) and legacy.get("name"):
            names.append(legacy["name"])
    return names


def anthropic_tool_names(response: dict) -> list[str]:
    return [
        b.get("name")
        for b in (response.get("content") or [])
        if isinstance(b, dict)
        and b.get("type") in ("tool_use", "server_tool_use", "mcp_tool_use")
        and b.get("name")
    ]


class OpenAIStreamGate:
    """Holds back streamed tool-call chunks until each tool name is checked.

    Text streams through untouched. A tool call is checked as soon as its name
    arrives; an allowed call's chunks are sent on as they come, a refused one is
    never sent and the stream ends with an error event.
    """

    def __init__(self, gate: ToolGate):
        self.gate = gate
        self.checked: set[int] = set()
        self.refusal: Refusal | None = None

    def filter(self, chunk: dict) -> bool:
        """Return False if the stream must stop (``self.refusal`` says why)."""
        for choice in chunk.get("choices") or []:
            delta = (choice or {}).get("delta") or {}
            for call in delta.get("tool_calls") or []:
                idx = int((call or {}).get("index", 0) or 0)
                name = ((call or {}).get("function") or {}).get("name")
                if name and idx not in self.checked:
                    self.checked.add(idx)
                    self.refusal = self.gate.check([name])
                    if self.refusal:
                        return False
            legacy = delta.get("function_call")
            if isinstance(legacy, dict) and legacy.get("name") and -1 not in self.checked:
                self.checked.add(-1)
                self.refusal = self.gate.check([legacy["name"]])
                if self.refusal:
                    return False
        return True


class AnthropicStreamGate:
    """Same, for Anthropic events: checked at ``content_block_start``."""

    def __init__(self, gate: ToolGate):
        self.gate = gate
        self.refusal: Refusal | None = None

    def allow(self, payload: Any) -> bool:
        if not isinstance(payload, dict) or payload.get("type") != "content_block_start":
            return True
        block = payload.get("content_block") or {}
        if block.get("type") in ("tool_use", "server_tool_use", "mcp_tool_use") and block.get(
            "name"
        ):
            self.refusal = self.gate.check([block["name"]])
            return self.refusal is None
        return True
