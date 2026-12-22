"""Token counting: exact tiktoken when available, clearly-labelled estimate otherwise."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

_O200K_PREFIXES = ("gpt-4o", "gpt-4.1", "gpt-4.5", "gpt-5", "gpt-6", "o1", "o3", "o4", "chatgpt-4o", "codex")
_CL100K_PREFIXES = ("gpt-4", "gpt-3.5", "text-embedding-3", "text-embedding-ada")

_FALLBACK_RE = re.compile(r"\w+|[^\w\s]|\s+", re.UNICODE)


def encoding_for_model(model: str | None, default: str = "o200k_base") -> str:
    m = (model or "").lower().split("/")[-1]
    if m.startswith(_O200K_PREFIXES):
        return "o200k_base"
    if m.startswith(_CL100K_PREFIXES):
        return "cl100k_base"
    return default


@dataclass(frozen=True)
class TokenCounter:
    encoding_name: str
    exact: bool
    _enc: Any = None

    @property
    def backend(self) -> str:
        return f"tiktoken:{self.encoding_name}" if self.exact else "estimate:chars-and-words"

    def count(self, text: str) -> int:
        if not text:
            return 0
        if self._enc is not None:
            return len(self._enc.encode(text, disallowed_special=()))
        return _estimate(text)

    def count_messages(self, messages: Iterable[dict]) -> int:
        """OpenAI chat overhead: ~3 tokens per message plus 3 for the reply primer."""
        total = 3
        for msg in messages:
            total += 3 + self.count(message_text(msg))
            if msg.get("name"):
                total += 1
        return total


def _estimate(text: str) -> int:
    # Words of 1-4 chars are usually one token, longer words ~ len/4; punctuation ~1 each;
    # whitespace runs mostly merge into neighbours. Good to roughly +/-15% on code and logs.
    total = 0
    for piece in _FALLBACK_RE.findall(text):
        if piece.isspace():
            total += 0 if len(piece) == 1 else math.ceil(len(piece) / 8)
        elif piece[0].isalnum() or piece[0] == "_":
            total += max(1, math.ceil(len(piece) / 4))
        else:
            total += 1
    return total


@lru_cache(maxsize=8)
def get_counter(encoding: str = "o200k_base") -> TokenCounter:
    try:
        import tiktoken

        return TokenCounter(encoding, True, tiktoken.get_encoding(encoding))
    except Exception:  # not installed, offline first run, unknown encoding
        return TokenCounter(encoding, False, None)


def count_tokens(text: str, model: str | None = None, encoding: str | None = None) -> int:
    return get_counter(encoding or encoding_for_model(model)).count(text)


def message_text(msg: dict) -> str:
    """Flatten the text parts of an OpenAI / Anthropic / Responses-API message."""
    content = msg.get("content")
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if isinstance(block.get("text"), str):
                    parts.append(block["text"])
                inner = block.get("content")
                if isinstance(inner, str):
                    parts.append(inner)
                elif isinstance(inner, list):
                    parts.append(message_text({"content": inner}))
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        parts.append(str(fn.get("name", "")) + str(fn.get("arguments", "")))
    if isinstance(msg.get("output"), str):
        parts.append(msg["output"])
    return "\n".join(parts)
