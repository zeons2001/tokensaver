"""Detect content type, run the right compressors, verify with the guard, fall back if needed."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from ..config import Config, get_config
from ..guardrails import GuardResult, check
from ..tokenizer import get_counter
from .ansi import clean_terminal, finalize
from .base import Output
from .git_diff import compress_git_diff, compress_git_status
from .json_payload import compress_json
from .logs import compress_build_log, compress_jest, compress_pytest, compress_traceback
from .prompt_text import compress_prompt

CONTENT_TYPES = ("pytest", "jest", "traceback", "build_log", "git_diff", "git_status", "json", "text")


def detect_content_type(text: str) -> str:
    sample = text[:200_000]
    stripped = sample.lstrip()
    if stripped[:1] in "{[":
        try:
            json.loads(text)
            return "json"
        except (json.JSONDecodeError, ValueError):
            pass
    if re.search(r"(?m)^diff --git a/", sample) or (
        re.search(r"(?m)^--- a/", sample) and re.search(r"(?m)^\+\+\+ b/", sample) and re.search(r"(?m)^@@ ", sample)
    ):
        return "git_diff"
    if re.search(r"(?m)^On branch \S+|^Changes (not staged|to be committed)|^Untracked files:", sample):
        return "git_status"
    if re.search(r"=+ test session starts =+|^\S+::\S+ (PASSED|FAILED)|=+ \d+ (passed|failed).* in [\d.]+s", sample, re.M):
        return "pytest"
    if re.search(r"(?m)^\s*(PASS|FAIL)\s+\S+\.(test|spec)\.[jt]sx?|^Test Suites: |^\s*(✓|√|✕|×)\s", sample):
        return "jest"
    noisy = len(re.findall(
        r"(?im)^\s*(npm (WARN|ERR!)|Collecting |Downloading |Requirement already|Compiling |error(\[E\d+\])?:|warning:|"
        r"ERROR in|webpack|> \S+@\S+ |Building |\[\d+/\d+\])", sample))
    if noisy >= 3:
        return "build_log"
    if "Traceback (most recent call last)" in sample:
        return "traceback"
    return "text"


@dataclass
class PipelineResult:
    text: str
    original: str
    content_type: str
    preset: str
    raw_tokens: int
    compressed_tokens: int
    compression_ms: float
    guardrail_triggered: bool = False
    guard: GuardResult | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def tokens_saved(self) -> int:
        return self.raw_tokens - self.compressed_tokens

    @property
    def pct_saved(self) -> float:
        return 0.0 if self.raw_tokens == 0 else 100.0 * self.tokens_saved / self.raw_tokens


_SPECIALISED = {
    "pytest": compress_pytest,
    "jest": compress_jest,
    "traceback": compress_traceback,
    "build_log": compress_build_log,
    "git_diff": compress_git_diff,
    "git_status": compress_git_status,
    "json": compress_json,
    "text": compress_prompt,
}


def compress(
    text: str,
    preset: str | None = None,
    content_type: str | None = None,
    config: Config | None = None,
    count_tokens: bool = True,
) -> PipelineResult:
    cfg = config or get_config()
    counter = get_counter(cfg.get("tokenizer.encoding", "o200k_base"))
    started = time.perf_counter()
    preset_name = (preset or cfg.default_preset).lower()

    def result(out_text: str, ctype: str, guard: GuardResult | None = None, fell_back: bool = False,
               notes: list[str] | None = None) -> PipelineResult:
        elapsed = (time.perf_counter() - started) * 1000  # compression only, not token counting
        raw_t = counter.count(text) if count_tokens else 0
        comp_t = counter.count(out_text) if count_tokens else 0
        return PipelineResult(
            text=out_text, original=text, content_type=ctype, preset=preset_name,
            raw_tokens=raw_t, compressed_tokens=comp_t,
            compression_ms=elapsed,
            guardrail_triggered=fell_back, guard=guard, notes=notes or [],
        )

    if preset_name == "off" or len(text) < int(cfg.get("guardrails.min_chars", 400)):
        return result(text, content_type or "text")

    p = cfg.preset(preset_name)
    ctype = content_type or detect_content_type(text)
    is_diff = ctype == "git_diff"

    dropped: list[str] = []
    stage: Output = clean_terminal(text, keep_trailing_ws=is_diff)
    if ctype == "json":
        stage = Output(text)  # JSON strings may legitimately contain escape characters
    stage = _SPECIALISED[ctype](stage.text, p)
    dropped.extend(stage.dropped)
    if ctype not in ("git_diff", "json"):
        fin = finalize(stage.text, strip_banners=True)
        dropped.extend(fin.dropped)
        out_text = fin.text
    else:
        out_text = stage.text

    # A compressor must never make things bigger.
    if len(out_text) >= len(text):
        return result(text, ctype, notes=["no gain, raw text kept"])

    guard = check(
        text if ctype == "json" else clean_terminal(text, keep_trailing_ws=is_diff).text,  # noqa: E501
        out_text,
        dropped,
        content_type=ctype,
        max_drop_ratio=float(cfg.get("guardrails.max_drop_ratio_non_log", 0.92)),
    )
    if not guard.ok:
        return result(text, ctype, guard=guard, fell_back=True, notes=["guardrail_fallback"] + guard.reasons)
    return result(out_text, ctype, guard=guard)


_FENCE = re.compile(r"(```[^\n]*\n)(.*?)(```)", re.S)
_COMPRESSIBLE_IN_FENCE = {"pytest", "jest", "traceback", "build_log", "git_diff", "git_status", "json"}


def compress_message_text(
    text: str,
    preset: str | None = None,
    config: Config | None = None,
    results: list[PipelineResult] | None = None,
) -> str:
    """Compress one chat message that may mix prose, code and pasted output.

    Fenced blocks are handled one by one: logs, diffs and JSON get compressed,
    source code is left exactly as it is. The prose around them goes through the
    prompt normalizer. Messages without fences go through the normal pipeline.
    """
    cfg = config or get_config()
    if "```" not in text:
        r = compress(text, preset, config=cfg, count_tokens=False)
        if results is not None:
            results.append(r)
        return r.text

    pieces: list[str] = []
    last = 0
    for m in _FENCE.finditer(text):
        prose = text[last : m.start()]
        pieces.append(_compress_prose(prose, preset, cfg, results))
        opener, body, closer = m.group(1), m.group(2), m.group(3)
        ctype = detect_content_type(body)
        if ctype in _COMPRESSIBLE_IN_FENCE:
            r = compress(body, preset, content_type=ctype, config=cfg, count_tokens=False)
            if results is not None:
                results.append(r)
            new_body = r.text if r.text.endswith("\n") or not body.endswith("\n") else r.text + "\n"
            pieces.append(opener + new_body + closer)
        else:
            pieces.append(m.group(0))
        last = m.end()
    pieces.append(_compress_prose(text[last:], preset, cfg, results))
    return "".join(pieces)


def _compress_prose(prose: str, preset: str | None, cfg: Config, results: list[PipelineResult] | None) -> str:
    if len(prose.strip()) < 40:
        return prose
    lead = prose[: len(prose) - len(prose.lstrip())]
    trail = prose[len(prose.rstrip()) :]
    r = compress(prose.strip(), preset, content_type="text", config=cfg, count_tokens=False)
    if results is not None and r.text != prose.strip():
        results.append(r)
    return lead + r.text + trail
