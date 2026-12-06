"""
Find secrets and personal data in what a coding agent is about to write.

The coding-agent hooks never send file contents to the SteerPlane server. They
run this scan on the user's machine and send only the names of the rules that
matched (for example ``aws_access_key``). The server then applies the key's
secret and personal-data guard to those names.

Secret formats follow gitleaks (MIT); personal-data formats follow Presidio
(MIT). Rule names match the server's.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable

_END = r"(?=[`'\"\s;]|\\[nr]|$)"
_MAX_SCAN_CHARS = 2_000_000
_MAX_STRINGS = 2_000


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = ord(ch) - 48
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card(value: str) -> bool:
    digits = re.sub(r"[ -]", "", value)
    n = len(digits)
    if not 13 <= n <= 19 or len(set(digits)) == 1 or not digits.isdigit():
        return False
    p2, p3, p4, p6 = int(digits[:2]), int(digits[:3]), int(digits[:4]), int(digits[:6])
    ok = (
        (digits[0] == "4" and n in (13, 16, 19))
        or ((51 <= p2 <= 55 or 2221 <= p4 <= 2720) and n == 16)
        or (p2 in (34, 37) and n == 15)
        or ((300 <= p3 <= 305 or p2 in (36, 38, 39)) and 14 <= n <= 19)
        or (3528 <= p4 <= 3589 and 16 <= n <= 19)
        or (
            (p4 == 6011 or 644 <= p3 <= 649 or p2 == 65 or 622126 <= p6 <= 622925) and 16 <= n <= 19
        )
        or (p2 == 62 and 16 <= n <= 19)
        or ((p2 in (60, 81, 82) or p3 == 508) and n == 16)
        or (p4 in (5018, 5020, 5038, 5893, 6304, 6759, 6761, 6762, 6763))
    )
    return ok and _luhn(digits)


VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _aadhaar(value: str) -> bool:
    digits = re.sub(r"[ -]", "", value)
    if len(digits) != 12 or digits[0] not in "23456789" or digits == digits[::-1]:
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = VERHOEFF_D[c][VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def _iban(value: str) -> bool:
    iban = re.sub(r"\s", "", value).upper()
    if not 15 <= len(iban) <= 34:
        return False
    moved = iban[4:] + iban[:4]
    return int("".join(str(int(ch, 36)) for ch in moved)) % 97 == 1


def _random_looking(value: str) -> bool:
    if len(value) < 16 or "/" in value:
        return False
    counts = Counter(value)
    entropy = -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())
    return (
        entropy >= 3.5 and any(ch.isdigit() for ch in value) and any(ch.isalpha() for ch in value)
    )


def _ssn(value: str) -> bool:
    area, group, serial = value.split("-")
    return area not in ("000", "666") and area[0] != "9" and group != "00" and serial != "0000"


_Rule = tuple[str, "re.Pattern[str]", "Callable[[str], bool] | None", int, tuple[str, ...]]


def _r(name, regex, validate=None, flags=0, value_group=0, hints=()) -> _Rule:
    return (name, re.compile(regex, flags), validate, value_group, tuple(hints))


RULES: list[_Rule] = [
    _r(
        "anthropic_api_key",
        r"\bsk-ant-(?:api03|admin01)-[A-Za-z0-9_\-]{93}AA" + _END,
        hints=("sk-ant-",),
    ),
    _r(
        "openai_api_key",
        r"\bsk-(?:proj|svcacct|admin)-(?:[A-Za-z0-9_-]{74}|[A-Za-z0-9_-]{58})T3BlbkFJ"
        r"(?:[A-Za-z0-9_-]{74}|[A-Za-z0-9_-]{58})\b|\bsk-[a-zA-Z0-9]{20}T3BlbkFJ[a-zA-Z0-9]{20}"
        + _END,
        hints=("sk-",),
    ),
    _r("openrouter_api_key", r"\bsk-or-v1-[0-9a-f]{64}\b", hints=("sk-or-v1-",)),
    _r(
        "aws_access_key",
        r"\b(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b",
        hints=("a3t", "akia", "asia", "abia", "acca"),
    ),
    _r(
        "github_token",
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[0-9a-zA-Z]{36}\b|\bgithub_pat_\w{82}",
        hints=("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
    ),
    _r("gitlab_token", r"\bglpat-[\w-]{20}\b", hints=("glpat-",)),
    _r(
        "slack_token",
        r"\bxoxb-[0-9]{10,13}-[0-9]{10,13}[a-zA-Z0-9-]*|\bxox[pe](?:-[0-9]{10,13}){3}-[a-zA-Z0-9-]{28,34}"
        r"|\bxapp-\d-[A-Z0-9]+-\d+-[a-z0-9]+",
        hints=("xox", "xapp-"),
    ),
    _r(
        "stripe_key",
        r"\b(?:sk|rk)_(?:test|live|prod)_[a-zA-Z0-9]{10,99}" + _END,
        hints=("_test_", "_live_", "_prod_"),
    ),
    _r("google_api_key", r"\bAIza[\w-]{35}" + _END, hints=("aiza",)),
    _r("huggingface_token", r"\bhf_[a-zA-Z]{34}" + _END, hints=("hf_",)),
    _r("sendgrid_key", r"\bSG\.[A-Za-z0-9=_\-.]{66}" + _END, hints=("sg.",)),
    _r("npm_token", r"\bnpm_[A-Za-z0-9]{36}" + _END, hints=("npm_",)),
    _r("steerplane_key", r"\bsk_sp_[0-9a-f]{48}\b", hints=("sk_sp_",)),
    _r(
        "private_key",
        r"-----BEGIN[ A-Z0-9_-]{0,100}PRIVATE KEY(?: BLOCK)?-----",
        flags=re.I,
        hints=("private key",),
    ),
    _r(
        "jwt",
        r"\bey[a-zA-Z0-9]{17,}\.ey[a-zA-Z0-9/\\_-]{17,}\.(?:[a-zA-Z0-9/\\_-]{10,}={0,2})?" + _END,
        hints=("ey",),
    ),
    _r(
        "generic_secret",
        r"(?i)(?:api[_-]?key|secret|token|passw(?:or)?d|access[_-]?key|credential)"
        r"[\w.-]{0,20}[\s'\"]{0,3}(?:=|:|=>)[\s'\"`]{0,5}([A-Za-z0-9_\-.=+]{16,150})" + _END,
        _random_looking,
        value_group=1,
        hints=("key", "secret", "token", "passw", "credential"),
    ),
    _r(
        "email",
        r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b",
        hints=("@",),
    ),
    _r("payment_card", r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])", _card),
    _r("us_ssn", r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])", _ssn),
    _r("iban", r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b", _iban),
    _r("phone_international", r"(?<![\w+])\+[1-9](?:[ -]?\d){7,14}(?![\d])", hints=("+",)),
    _r("aadhaar", r"(?<![\d-])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d-])", _aadhaar),
    _r("india_pan", r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b"),
    _r(
        "india_gstin",
        r"\b(?:0[1-9]|[1-2]\d|3[0-7])[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b",
    ),
    _r(
        "destructive_sql",
        r"\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA)|TRUNCATE\s+TABLE|DELETE\s+FROM\s+\w+\s*(?:;|$))",
        flags=re.I | re.M,
        hints=("drop", "truncate", "delete"),
    ),
    _r("fork_bomb", r":\(\)\s*\{\s*:\|:&\s*\}\s*;", hints=(":(",)),
]


def scan_text(text: str) -> list[str]:
    """Names of the rules that match ``text``, in rule order."""
    if not text:
        return []
    lowered = text.lower()
    found = []
    for name, pattern, validate, value_group, hints in RULES:
        if hints and not any(h in lowered for h in hints):
            continue
        for match in pattern.finditer(text):
            value = match.group(value_group) or ""
            if validate is None or validate(value):
                found.append(name)
                break
    return found


def _strings(value: Any, out: list[str], budget: list[int]) -> None:
    if budget[0] <= 0 or len(out) >= _MAX_STRINGS:
        return
    if isinstance(value, str):
        out.append(value[: budget[0]])
        budget[0] -= len(value)
    elif isinstance(value, dict):
        for v in value.values():
            _strings(v, out, budget)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _strings(v, out, budget)


def content_findings(tool_input: Any) -> list[str]:
    """Names of the rules that match anywhere in one tool call's input.

    Only names leave this function; the matched text never does. The scan
    reads at most about 2 MB of a call.
    """
    texts: list[str] = []
    _strings(tool_input, texts, [_MAX_SCAN_CHARS])
    return list(dict.fromkeys(name for text in texts for name in scan_text(text)))


_CHECK_NAMES = {
    _card: "card",
    _aadhaar: "aadhaar",
    _iban: "iban",
    _random_looking: "random",
    _ssn: "ssn",
}


def js_rules() -> list[list]:
    """The rules for the JavaScript plugins: [name, source, flags, check, group, hints]."""
    out = []
    for name, pattern, validate, value_group, hints in RULES:
        source, flags = pattern.pattern, ""
        if source.startswith("(?i)"):
            source, flags = source[4:], "i"
        if pattern.flags & re.I:
            flags = "i"
        if pattern.flags & re.M:
            flags += "m"
        check = _CHECK_NAMES.get(validate) if validate else None
        out.append([name, source, flags, check, value_group, list(hints)])
    return out
