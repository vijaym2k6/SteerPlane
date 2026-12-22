"""Cross-language pricing consistency (#10).

The canonical model pricing lives in sdk/steerplane/model_pricing.json. The API
gateway and the TypeScript SDK ship mirrors; this test fails if any of the three
drift, and asserts the Python SDK and the gateway resolve identical USD costs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

# Repo root = three levels up from this file (api/tests/<file>).
_REPO_ROOT = Path(__file__).resolve().parents[2]
_SDK_JSON = _REPO_ROOT / "sdk" / "steerplane" / "model_pricing.json"
_API_JSON = _REPO_ROOT / "api" / "app" / "services" / "model_pricing.json"
_TS_FILE = _REPO_ROOT / "sdk-ts" / "src" / "model-pricing.ts"
_DASHBOARD_MODELS = _REPO_ROOT / "dashboard" / "src" / "services" / "model-names.ts"


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def _parse_ts_pricing(path: Path) -> dict:
    """Extract the MODEL_PRICING object literal from the TS mirror as JSON."""
    text = path.read_text("utf-8")
    match = re.search(r"MODEL_PRICING[^=]*=\s*(\{.*?\})\s*;", text, re.DOTALL)
    assert match, "Could not find MODEL_PRICING object in the TS mirror"
    return json.loads(match.group(1))


def test_sdk_api_and_ts_pricing_are_identical():
    sdk = _load_json(_SDK_JSON)
    api = _load_json(_API_JSON)
    ts = _parse_ts_pricing(_TS_FILE)

    assert sdk == api, "SDK and API pricing tables differ"
    assert sdk == ts, "SDK and TS pricing tables differ"
    assert "default" in sdk


def test_dashboard_model_list_matches_pricing_table():
    """The API key form warns about unknown models using its own copy of the ids."""
    text = _DASHBOARD_MODELS.read_text("utf-8")
    match = re.search(r"KNOWN_MODELS[^=]*=\s*(\[.*?\])\s*;", text, re.DOTALL)
    assert match, "Could not find KNOWN_MODELS array in the dashboard"
    dashboard = json.loads(match.group(1))

    canonical = [name for name in _load_json(_SDK_JSON) if name != "default"]
    assert dashboard == canonical, "Dashboard model list differs from the pricing table"


def _canonical_cost(pricing: dict, model: str, input_tokens: int, output_tokens: int) -> float:
    """Reference cost from the canonical table (mirrors the shared formula)."""
    rates = pricing.get(model, pricing["default"])
    return round((input_tokens * rates["input"] + output_tokens * rates["output"]) / 1_000_000, 8)


@pytest.mark.parametrize(
    "model,input_tokens,output_tokens",
    [
        ("gpt-4o", 1000, 500),
        ("claude-3-opus", 2000, 1200),
        ("gemini-1.5-flash", 333, 777),
        ("llama-3-70b", 10_000, 0),
        ("an-unknown-model", 1000, 1000),  # falls back to "default"
    ],
)
def test_gateway_resolves_canonical_cost(model, input_tokens, output_tokens):
    # The SDK is exercised against the same canonical formula in
    # sdk/tests/test_pricing.py (where the steerplane package is installed); here
    # we assert the gateway resolves the canonical cost without importing the SDK.
    from api.app.services.gateway_service import (
        calculate_cost as gw_cost,
        normalize_model_name as gw_norm,
    )

    canonical = _load_json(_SDK_JSON)
    gateway = gw_cost(gw_norm(model), input_tokens, output_tokens)
    expected = _canonical_cost(canonical, gw_norm(model), input_tokens, output_tokens)
    assert gateway == pytest.approx(expected, abs=1e-9)


def test_gateway_prices_a_routed_model_name_by_its_last_segment():
    from api.app.services.gateway_service import normalize_model_name

    assert normalize_model_name("openai/gpt-4o-mini") == "gpt-4o-mini"
    assert normalize_model_name("gpt-4o-mini-2024-07-18") == "gpt-4o-mini"
    assert normalize_model_name("not-a-real-model") == "not-a-real-model"


# --------------------------------------------------------------------------- #
# Shared cost code (usage_cost.py): one file, two copies.
# --------------------------------------------------------------------------- #

_SDK_COST = _REPO_ROOT / "sdk" / "steerplane" / "usage_cost.py"
_API_COST = _REPO_ROOT / "api" / "app" / "services" / "usage_cost.py"


def test_family_prices_are_the_same_in_typescript():
    from api.app.services.usage_cost import FAMILY_RATES

    text = _TS_FILE.read_text("utf-8")
    match = re.search(r"FAMILY_RATES[^=]*=\s*(\{.*?\})\s*;", text, re.DOTALL)
    assert match and json.loads(match.group(1)) == FAMILY_RATES


def test_sdk_and_api_cost_code_is_byte_identical():
    assert _SDK_COST.read_bytes().replace(b"\r\n", b"\n") == _API_COST.read_bytes().replace(
        b"\r\n", b"\n"
    ), "sdk/steerplane/usage_cost.py and api/app/services/usage_cost.py differ"


def test_gateway_prices_prompt_cache_tokens():
    from api.app.services.gateway_service import cost_for_usage, normalize_model_name
    from api.app.services.usage_cost import TokenUsage

    # Sonnet 5.5, worked by hand: 1,000 x 2 + 2,000 x 2 x 1.25 + 1,000 x 2 x 2
    # + 10,000 x 2 x 0.05 + 500 x 10 = 17,000 / 1M.
    usage = TokenUsage(
        input_tokens=1_000,
        cache_write_5m_tokens=2_000,
        cache_write_1h_tokens=1_000,
        cache_read_tokens=10_000,
        output_tokens=500,
    )
    assert cost_for_usage(normalize_model_name("claude-sonnet-5-5"), usage) == pytest.approx(0.017)
    # A dated or routed name resolves to the same row.
    assert normalize_model_name("anthropic/claude-sonnet-5.5") == "claude-sonnet-5-5"
    assert normalize_model_name("claude-fable-5-2-20261101") == "claude-fable-5-2"
