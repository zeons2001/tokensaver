"""Zero-latency complexity scoring and model / reasoning-effort routing.

Only applies when the client asks for the configured auto model name (default
"tokensaver-auto"), so it never silently downgrades a model you picked.
X-TokenSaver-Force-Model and strict_quality always win.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Config, get_config
from .tokenizer import get_counter, message_text

_HEAVY = re.compile(
    r"(?i)\b(refactor|architect\w*|design|migrat\w+|race condition|deadlock|concurren\w+|memory leak|"
    r"security|vulnerab\w+|performance|optimi[sz]e|root cause|debug\w*|why (is|does|did)|prove|algorithm)\b"
)
_LIGHT = re.compile(
    r"(?i)\b(commit message|rename|typo|format|reformat|summari[sz]e|translate|tl;?dr|one[- ]liner|"
    r"spell|docstring|changelog|title|regex for|what is the (command|flag))\b"
)
_TRACE = re.compile(r"Traceback \(most recent call last\)|^\s+at .+:\d+:\d+\)?$|^E\s{2,}\w+(Error|Exception)", re.M)
_DIFF_FILE = re.compile(r"^diff --git ", re.M)


@dataclass
class RouteDecision:
    tier: str
    model: str
    reasoning_effort: str | None
    score: int
    reasons: list[str] = field(default_factory=list)


def score_request(messages: list[dict], cfg: Config | None = None) -> tuple[int, list[str]]:
    cfg = cfg or get_config()
    counter = get_counter(cfg.get("tokenizer.encoding", "o200k_base"))
    text = "\n".join(message_text(m) for m in messages if m.get("role") != "system")
    last_user = next((message_text(m) for m in reversed(messages) if m.get("role") == "user"), "")
    score, reasons = 0, []
    tokens = counter.count(text)
    if tokens > 30_000:
        score += 3
        reasons.append(f"{tokens} input tokens")
    elif tokens > 8_000:
        score += 2
        reasons.append(f"{tokens} input tokens")
    elif tokens > 2_000:
        score += 1
        reasons.append(f"{tokens} input tokens")
    files = len(_DIFF_FILE.findall(text))
    if files >= 3:
        score += 2
        reasons.append(f"{files}-file diff")
    elif files:
        score += 1
        reasons.append("diff")
    if _TRACE.search(text):
        score += 2
        reasons.append("stack trace")
    heavy = set(m.group(0).lower() for m in _HEAVY.finditer(last_user))
    if heavy:
        score += min(3, len(heavy) + 1)
        reasons.append("keywords: " + ", ".join(sorted(heavy)[:4]))
    if _LIGHT.search(last_user) and not heavy:
        score -= 2
        reasons.append("simple task")
    if len(last_user) < 200 and not heavy and files == 0:
        score -= 1
        reasons.append("short question")
    return score, reasons


def route(messages: list[dict], cfg: Config | None = None, strict_quality: bool = False) -> RouteDecision:
    cfg = cfg or get_config()
    tiers = cfg.get("router.tiers", {}) or {}
    score, reasons = score_request(messages, cfg)
    if strict_quality:
        tier = "flagship"
        reasons.append("strict quality")
    elif score >= int(cfg.get("router.thresholds.flagship_score", 6)):
        tier = "flagship"
    elif score >= int(cfg.get("router.thresholds.balanced_score", 3)):
        tier = "balanced"
    else:
        tier = "fast"
    t = tiers.get(tier, {})
    return RouteDecision(tier=tier, model=t.get("model", ""), reasoning_effort=t.get("reasoning_effort"),
                         score=score, reasons=reasons)
