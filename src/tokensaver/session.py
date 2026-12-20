"""The request transform shared by the proxy and the benchmark: one place, one behaviour."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from .compressors.pipeline import PipelineResult, compress_message_text
from .config import Config, get_config
from .dedup import build_ledger, cache_prefix_length, compress_messages, dedup_messages, prefix_fingerprint
from .output_control import apply_output_control
from .router import RouteDecision, route
from .tokenizer import get_counter


@dataclass
class TransformResult:
    messages: list[dict]
    raw_tokens: int
    compressed_tokens: int
    compression_ms: float
    preset: str
    content_types: list[str] = field(default_factory=list)
    guardrail_triggered: bool = False
    dedup_blocks: int = 0
    route: RouteDecision | None = None
    prefix_hash: str = ""
    events: list[str] = field(default_factory=list)
    spans_total: int = 0        # protected spans seen in compressed blocks
    spans_required: int = 0     # ...that had to survive (not declared-dropped noise)
    spans_missing: int = 0      # ...that did not (any > 0 means that block fell back to raw)

    @property
    def span_retention_pct(self) -> float:
        return 100.0 if not self.spans_required else 100.0 * (self.spans_required - self.spans_missing) / self.spans_required


def transform_messages(
    messages: list[dict],
    preset: str | None = None,
    cfg: Config | None = None,
    tools: Any = None,
    model: str | None = None,
    force_model: str | None = None,
    strict_quality: bool = False,
) -> TransformResult:
    cfg = cfg or get_config()
    started = time.perf_counter()
    counter = get_counter(cfg.get("tokenizer.encoding", "o200k_base"))
    preset_name = (preset or cfg.default_preset).lower()
    raw_tokens = counter.count_messages(messages)
    events: list[str] = []
    out = messages
    results: list[PipelineResult] = []
    dedup_blocks = 0

    if preset_name != "off":
        if cfg.get("dedup.enabled", True):
            out, stats = dedup_messages(out, cfg)
            dedup_blocks = stats.blocks_replaced
            if dedup_blocks:
                events.append(f"dedup:{dedup_blocks}")
        out = compress_messages(out, lambda t: compress_message_text(t, preset_name, cfg, results), cfg)
        if cfg.get("ledger.enabled", False) and len(out) >= int(cfg.get("ledger.min_messages", 14)):
            ledger = build_ledger(messages)
            idx = len(out) - 1
            out = out[:idx] + [{"role": "user", "content": "[tokensaver session ledger] " + ledger.to_json()}] + out[idx:]
            events.append("ledger")
        out = apply_output_control(out, cfg)

    decision = None
    if force_model:
        events.append(f"force_model:{force_model}")
    elif cfg.get("router.enabled", False) and model == cfg.get("router.auto_model", "tokensaver-auto"):
        decision = route(out, cfg, strict_quality=strict_quality)
        events.append(f"route:{decision.tier}:{decision.model}")

    fell_back = any(r.guardrail_triggered for r in results)
    if fell_back:
        events.append("guardrail_fallback")
    return TransformResult(
        messages=out,
        raw_tokens=raw_tokens,
        compressed_tokens=counter.count_messages(out),
        compression_ms=(time.perf_counter() - started) * 1000,
        preset=preset_name,
        content_types=sorted({r.content_type for r in results if r.text != r.original}),
        guardrail_triggered=fell_back,
        dedup_blocks=dedup_blocks,
        route=decision,
        prefix_hash=prefix_fingerprint(messages, tools, cfg),
        events=events,
        spans_total=sum(r.guard.total_spans for r in results if r.guard),
        spans_required=sum(r.guard.required_spans for r in results if r.guard),
        spans_missing=sum(len(r.guard.missing) for r in results if r.guard),
    )


def prefix_unchanged(before: list[dict], after: list[dict], cfg: Config | None = None) -> bool:
    """True if the cached prefix is byte-identical. Used by tests and the proxy as a hard check."""
    k = cache_prefix_length(before, cfg)
    return json.dumps(before[:k], sort_keys=True) == json.dumps(after[:k], sort_keys=True)
