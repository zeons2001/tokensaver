"""Multi-turn context handling: cache-safe prefix boundary, dedup, state ledger.

Three rules keep provider prompt caches warm:

1. Messages in the cached prefix (leading system/developer messages, anything up to
   the last cache_control marker, plus `static_prefix_messages`) are never touched.
2. Compression is deterministic and per-message. The same message compresses to the
   same bytes on every request, so the prefix the provider saw last turn is the
   prefix it sees this turn.
3. Deduplication keeps the FIRST copy and replaces LATER copies with a pointer.
   Replacing the older copy would rewrite history the provider already cached.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .config import Config, get_config
from .guardrails import PATTERNS, is_third_party
from .tokenizer import message_text

_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_SOURCE_HINT = re.compile(r"^\s*(?:#|//)\s*([\w./\\-]+\.\w+)\s*$", re.M)


def cache_prefix_length(messages: list[dict], cfg: Config | None = None) -> int:
    """Number of leading messages that must stay byte-identical."""
    cfg = cfg or get_config()
    n = 0
    while n < len(messages) and messages[n].get("role") in ("system", "developer"):
        n += 1
    for i, msg in enumerate(messages):
        content = msg.get("content")
        marked = isinstance(content, list) and any(isinstance(b, dict) and b.get("cache_control") for b in content)
        if marked or msg.get("cache_control"):
            n = max(n, i + 1)
    n += int(cfg.get("cache.static_prefix_messages", 0) or 0)
    return min(n, len(messages))


def prefix_fingerprint(messages: list[dict], tools: Any = None, cfg: Config | None = None) -> str:
    k = cache_prefix_length(messages, cfg)
    blob = json.dumps({"m": messages[:k], "t": tools}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:8]


@dataclass
class DedupStats:
    blocks_replaced: int = 0


def _map_text(msg: dict, fn: Callable[[str], str]) -> dict:
    """Apply fn to every text part of a message, keeping its structure."""
    out = copy.deepcopy(msg)
    content = out.get("content")
    if isinstance(content, str):
        out["content"] = fn(content)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if isinstance(block.get("text"), str):
                block["text"] = fn(block["text"])
            if isinstance(block.get("content"), str):  # anthropic tool_result
                block["content"] = fn(block["content"])
            elif isinstance(block.get("content"), list):
                for inner in block["content"]:
                    if isinstance(inner, dict) and isinstance(inner.get("text"), str):
                        inner["text"] = fn(inner["text"])
    if isinstance(out.get("output"), str):  # responses API function_call_output
        out["output"] = fn(out["output"])
    return out


def dedup_messages(messages: list[dict], cfg: Config | None = None) -> tuple[list[dict], DedupStats]:
    """Replace repeated large blocks (fenced code, tool outputs) with pointers to their first copy."""
    cfg = cfg or get_config()
    min_tokens = int(cfg.get("dedup.min_tokens", 150))
    start = cache_prefix_length(messages, cfg)
    seen: dict[str, tuple[int, str]] = {}
    stats = DedupStats()
    result: list[dict] = list(messages[:start])

    # Register prefix content too, so later copies of it can point back.
    for turn, msg in enumerate(messages[:start]):
        for body in _blocks(message_text(msg)):
            seen.setdefault(_digest(body), (turn, _source_of(body)))

    for turn, msg in enumerate(messages[start:], start=start):
        def replace(text: str, _turn: int = turn, _role: str | None = msg.get("role")) -> str:
            def sub_block(m: re.Match[str]) -> str:
                body = m.group(1)
                if len(body) < min_tokens * 3:  # ~3-4 chars per token; exactness doesn't matter here
                    return m.group(0)
                key = _digest(body)
                if key in seen:
                    first_turn, source = seen[key]
                    stats.blocks_replaced += 1
                    lines = body.count("\n") + 1
                    return (f"[DEDUP ref={key} source={source} lines=1-{lines} - identical content "
                            f"already provided in turn {first_turn}]")
                seen[key] = (_turn, _source_of(body))
                return m.group(0)

            new = _BLOCK_RE.sub(sub_block, text)
            # A whole tool output repeated verbatim (no fences) also counts.
            if new == text and len(text) >= min_tokens * 3 and _role in ("tool", "function"):
                key = _digest(text)
                if key in seen:
                    stats.blocks_replaced += 1
                    first_turn, source = seen[key]
                    return f"[DEDUP ref={key} source={source} - identical tool output already provided in turn {first_turn}]"
                seen[key] = (_turn, "tool-output")
            return new

        result.append(_map_text(msg, replace))
    return result, stats


def _blocks(text: str) -> list[str]:
    return [m.group(1) for m in _BLOCK_RE.finditer(text)]


def _source_of(body: str) -> str:
    m = _SOURCE_HINT.search(body[:300])
    return m.group(1) if m else "block"


def compress_messages(
    messages: list[dict],
    compress_text: Callable[[str], str],
    cfg: Config | None = None,
    roles: tuple[str, ...] = ("user", "tool", "function"),
) -> list[dict]:
    """Run the per-text compressor over the volatile tail only."""
    cfg = cfg or get_config()
    start = cache_prefix_length(messages, cfg)
    out = list(messages[:start])
    for msg in messages[start:]:
        if msg.get("role") in roles or msg.get("type") == "function_call_output":
            out.append(_map_text(msg, compress_text))
        else:
            out.append(msg)
    return out


# --------------------------------------------------------------------- state ledger

_CONSTRAINT_SENT = re.compile(
    r"[^.!?\n]*\b(must|never|always|do not|don't|only|at most|at least|without|no more than)\b[^.!?\n]*[.!?]?", re.I
)
_FILE_IN_DIFF = re.compile(r"^\+\+\+ b/(\S+)|^\s*(?:#|//)\s*([\w./-]+\.\w+)\s*$", re.M)
_ERROR_LINE = re.compile(
    r"^(?:FAILED .+|E\s+\w+(?:Error|Exception)\b.*|.*\b\w+(?:Error|Exception): .+|.+:\d+: error: .+)$", re.M
)


@dataclass
class Ledger:
    active_goal: str = ""
    constraints: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    open_errors: list[str] = field(default_factory=list)
    confirmed_decisions: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False, separators=(",", ":"))


def build_ledger(messages: list[dict]) -> Ledger:
    """Deterministic, no LLM call. Cheap enough to run on every request."""
    ledger = Ledger()
    users = [m for m in messages if m.get("role") == "user"]
    if users:
        last = re.sub(r"```.*?```", " ", message_text(users[-1]), flags=re.S)
        sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", last) if s.strip()]
        questions = [s for s in sentences if s.endswith("?")]
        ledger.active_goal = (questions[-1] if questions else (sentences[0] if sentences else ""))[:300]
    seen_c: set[str] = set()
    for m in messages:
        if m.get("role") not in ("system", "user", "developer"):
            continue
        prose = re.sub(r"```.*?```", " ", message_text(m), flags=re.S)
        for c in _CONSTRAINT_SENT.finditer(prose):
            s = c.group(0).strip()
            if 8 < len(s) < 220 and s.lower() not in seen_c:
                seen_c.add(s.lower())
                ledger.constraints.append(s)
    files: list[str] = []
    for m in messages:
        text = message_text(m)
        for a, b in _FILE_IN_DIFF.findall(text):
            path = a or b
            if path and not is_third_party(path) and path not in files:
                files.append(path)
        for call in m.get("tool_calls") or []:
            args = (call.get("function") or {}).get("arguments") or ""
            for p in PATTERNS["file_path"].findall(args):
                if p not in files:
                    files.append(p)
    ledger.modified_files = files[:30]
    # Errors from the most recent message that reports any.
    for m in reversed(messages):
        errs = list(dict.fromkeys(e.strip() for e in _ERROR_LINE.findall(message_text(m))))
        if errs:
            ledger.open_errors = errs[:10]
            break
    for m in messages:
        if m.get("role") == "assistant":
            for line in message_text(m).splitlines():
                if re.match(r"^\s*(decision|decided|we will|going with|agreed)\b", line, re.I):
                    ledger.confirmed_decisions.append(line.strip()[:200])
    return ledger


def should_llm_summarize(tokens_saved: int, summary_call_tokens: int, min_ratio: float = 3.0) -> bool:
    """Only worth paying for an LLM summary if it saves min_ratio times what it costs."""
    return summary_call_tokens > 0 and tokens_saved >= min_ratio * summary_call_tokens
