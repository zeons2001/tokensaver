"""ANSI escape codes, carriage-return spinners, blank-line runs and ASCII banners."""

from __future__ import annotations

import re

from .base import Output

ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"          # CSI: colours, cursor moves
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC: titles, hyperlinks
    r"|\x1b[@-Z\\-_]"                    # other 2-byte escapes
)
# Lines made only of decoration, e.g. "==========" or "- - - - -" or "*********".
BANNER_RE = re.compile(r"^\s*(?:([=\-*#~_+.:|/\\<>])\s?)(?:\1\s?){19,}\s*$")
_SPINNER_ONLY = re.compile(r"^[\s|/\\\-.oO0*⠁-⣿]*$")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def resolve_carriage_returns(text: str) -> str:
    """Terminals overwrite a line on \\r; keep only what would be visible at the end."""
    out = []
    for line in text.split("\n"):
        if "\r" in line:
            segments = [s for s in line.split("\r") if s and not _SPINNER_ONLY.match(s)]
            line = segments[-1] if segments else ""
        out.append(line)
    return "\n".join(out)


def clean_terminal(text: str, keep_trailing_ws: bool = False) -> Output:
    cleaned = strip_ansi(text.replace("\r\n", "\n"))
    cleaned = resolve_carriage_returns(cleaned)
    if not keep_trailing_ws:
        cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    # Raw text removed here is pure noise; nothing to declare.
    return Output(cleaned)


def finalize(text: str, strip_banners: bool = True, max_blank: int = 1) -> Output:
    """Drop decorative banner lines and squeeze blank-line runs."""
    dropped: list[str] = []
    out: list[str] = []
    blank_run = 0
    for line in text.split("\n"):
        if strip_banners and BANNER_RE.match(line):
            dropped.append(line)
            continue
        if not line.strip():
            blank_run += 1
            if blank_run > max_blank:
                continue
        else:
            blank_run = 0
        out.append(line)
    return Output("\n".join(out).strip("\n") + ("\n" if text.endswith("\n") else ""), dropped)
