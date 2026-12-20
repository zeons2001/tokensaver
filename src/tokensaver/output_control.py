"""Output token control: ask for patches and no filler, outside the cached prefix."""

from __future__ import annotations

import re

from .config import Config, get_config
from .tokenizer import message_text

DIRECTIVE_TAG = "[tokensaver output rules]"

_WANTS_FULL = re.compile(
    r"(?i)\b(full (file|code|source|version)|entire file|whole file|complete (file|code)|from scratch|"
    r"essay|story|poem|blog post|article|draft|cover letter|explain in detail|step[- ]by[- ]step tutorial)\b"
)


def build_directive(cfg: Config | None = None, patch_only: bool = True) -> str:
    cfg = cfg or get_config()
    rules = []
    if patch_only and cfg.get("output_control.patch_only", True):
        rules.append("For code edits, reply with a unified diff or search/replace blocks, not whole files.")
    if cfg.get("output_control.no_filler", True):
        rules.append("No intro or outro, no restating the question. Be concise and structured.")
    return f"{DIRECTIVE_TAG} " + " ".join(rules) if rules else ""


def apply_output_control(messages: list[dict], cfg: Config | None = None) -> list[dict]:
    """Append the directive to the LAST user message (volatile tail, never the cached prefix).

    Patch-only mode switches itself off when the user asks for a full file, an essay,
    a draft or similar.
    """
    cfg = cfg or get_config()
    if not cfg.get("output_control.enabled", False):
        return messages
    idx = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
    if idx is None:
        return messages
    text = message_text(messages[idx])
    if DIRECTIVE_TAG in text:
        return messages
    directive = build_directive(cfg, patch_only=not _WANTS_FULL.search(text))
    if not directive:
        return messages
    msg = dict(messages[idx])
    content = msg.get("content")
    if isinstance(content, str):
        msg["content"] = f"{content}\n\n{directive}"
    elif isinstance(content, list):
        msg["content"] = list(content) + [{"type": "text", "text": directive}]
    else:
        return messages
    return messages[:idx] + [msg] + messages[idx + 1 :]
