"""Multi-turn behaviour: cache-safe prefix, dedup, ledger, router, output control."""

import json
from pathlib import Path

from tokensaver.dedup import build_ledger, cache_prefix_length, dedup_messages, should_llm_summarize
from tokensaver.output_control import DIRECTIVE_TAG, apply_output_control
from tokensaver.router import route
from tokensaver.session import prefix_unchanged, transform_messages

from .conftest import make_cfg

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures"
BIG = "\n".join(f"def handler_{i}(request):\n    return process(request, flag={i})" for i in range(60))


def chat():
    return json.loads((FIXTURES / "04_multiturn_coding_chat.json").read_bytes().decode())["messages"]


def test_prefix_length_system_and_cache_control(cfg):
    msgs = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": [{"type": "text", "text": "project docs", "cache_control": {"type": "ephemeral"}}]},
        {"role": "user", "content": "question"},
    ]
    assert cache_prefix_length(msgs, cfg) == 2
    assert cache_prefix_length([{"role": "user", "content": "x"}], cfg) == 0


def test_static_prefix_messages_setting():
    cfg = make_cfg(**{"cache.static_prefix_messages": 1})
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "rules"}, {"role": "user", "content": "q"}]
    assert cache_prefix_length(msgs, cfg) == 2


def test_dedup_keeps_first_copy_and_points_later_ones(cfg):
    block = f"```python\n# src/handlers.py\n{BIG}\n```"
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": f"review this\n{block}"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": f"again\n{block}"},
    ]
    out, stats = dedup_messages(msgs, cfg)
    assert stats.blocks_replaced == 1
    assert out[1] == msgs[1]  # first copy untouched: earlier history never changes
    assert "[DEDUP ref=" in out[3]["content"] and "source=src/handlers.py" in out[3]["content"]
    assert "already provided in turn 1" in out[3]["content"]


def test_cached_prefix_is_byte_identical_for_every_preset(cfg):
    msgs = chat()
    for preset in ("safe", "balanced", "aggressive"):
        tr = transform_messages(msgs, preset=preset, cfg=cfg)
        assert prefix_unchanged(msgs, tr.messages, cfg)
        assert json.dumps(tr.messages[0]) == json.dumps(msgs[0])


def test_compression_is_stable_across_turns(cfg):
    """Turn N's compressed history must be a byte-prefix of turn N+1's: that's what keeps provider caches warm."""
    msgs = chat()
    for k in range(2, len(msgs)):
        shorter = transform_messages(msgs[:k], preset="balanced", cfg=cfg).messages
        longer = transform_messages(msgs[: k + 1], preset="balanced", cfg=cfg).messages
        assert json.dumps(longer[: len(shorter)]) == json.dumps(shorter), f"history rewritten at turn {k}"


def test_multiturn_savings_and_facts(cfg):
    msgs = chat()
    tr = transform_messages(msgs, preset="balanced", cfg=cfg)
    text = json.dumps(tr.messages)
    assert tr.dedup_blocks >= 3
    assert tr.compressed_tokens < tr.raw_tokens * 0.6
    assert "tests/services/test_cache.py:48" in text
    assert not tr.guardrail_triggered


def test_preset_off_is_identity(cfg):
    msgs = chat()
    assert transform_messages(msgs, preset="off", cfg=cfg).messages == msgs


def test_ledger_is_deterministic():
    msgs = chat()
    a, b = build_ledger(msgs), build_ledger(msgs)
    assert a == b
    assert "src/services/cache.py" in a.modified_files
    assert any("test_ttl_is_applied" in e for e in a.open_errors)
    assert any("Never suggest disabling type checks" in c for c in a.constraints)
    assert a.active_goal.endswith("?")


def test_llm_summary_rule():
    assert should_llm_summarize(tokens_saved=3000, summary_call_tokens=1000)
    assert not should_llm_summarize(tokens_saved=2999, summary_call_tokens=1000)


def test_router_tiers():
    cfg = make_cfg(**{"router.enabled": True})
    simple = [{"role": "user", "content": "write a commit message for: fix typo in README"}]
    hard = [{"role": "user", "content": "Find the root cause of this race condition and refactor the design.\n" +
             "Traceback (most recent call last):\n  File \"a.py\", line 1\n" + "diff --git a/a b/a\n" * 3 + "x" * 40000}]
    assert route(simple, cfg).tier == "fast"
    assert route(hard, cfg).tier == "flagship"
    assert route(simple, cfg, strict_quality=True).tier == "flagship"


def test_router_only_applies_to_auto_model():
    cfg = make_cfg(**{"router.enabled": True})
    msgs = [{"role": "user", "content": "commit message please"}]
    assert transform_messages(msgs, cfg=cfg, model="gpt-4.1").route is None
    assert transform_messages(msgs, cfg=cfg, model="tokensaver-auto").route.tier == "fast"


def test_output_control_targets_last_user_and_respects_full_file_requests():
    cfg = make_cfg(**{"output_control.enabled": True})
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "fix the bug in parse()"}]
    out = apply_output_control(msgs, cfg)
    assert out[0] == msgs[0]
    assert DIRECTIVE_TAG in out[1]["content"] and "unified diff" in out[1]["content"]
    full = apply_output_control([{"role": "user", "content": "give me the full file please"}], cfg)
    assert "unified diff" not in full[0]["content"]
    assert apply_output_control(msgs, make_cfg()) == msgs  # disabled by default
