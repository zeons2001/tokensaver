"""Before/after benchmark: tokenizer + guardrails offline, real API calls when keys exist.

    python benchmarks/compare_providers.py                 # offline: real tokenizer, no API calls
    python benchmarks/compare_providers.py --live          # + every provider with a key in .env / env
    python benchmarks/compare_providers.py --live --judge  # + LLM-as-judge on before vs after answers

Live mode never invents a number: a provider without a key is skipped and listed as skipped.

Env / .env:
    OPENAI_API_KEY      BENCH_OPENAI_MODEL      (default gpt-6-luna; try gpt-6.3-astra)
    GEMINI_API_KEY      BENCH_GEMINI_MODEL      (default gemini-2.5-flash)
    OPENROUTER_API_KEY  BENCH_OPENROUTER_MODELS (comma separated, default deepseek/deepseek-chat)
    BENCH_JUDGE_PROVIDER / BENCH_JUDGE_MODEL    (default: first live provider / its model)
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))

import httpx  # noqa: E402
from assertions import FIXTURES, SYSTEM_PROMPT, FixtureSpec, run_checks  # noqa: E402

from tokensaver.config import get_config  # noqa: E402
from tokensaver.session import prefix_unchanged, transform_messages  # noqa: E402
from tokensaver.tokenizer import get_counter, message_text  # noqa: E402

PRESETS = ["raw", "safe", "balanced", "aggressive"]

PROVIDERS = {
    "openai": {"base_url": "https://api.openai.com/v1", "key": "OPENAI_API_KEY",
               "models_env": "BENCH_OPENAI_MODEL", "default": "gpt-6-luna"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key": "GEMINI_API_KEY",
               "models_env": "BENCH_GEMINI_MODEL", "default": "gemini-2.5-flash"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY",
                   "models_env": "BENCH_OPENROUTER_MODELS", "default": "deepseek/deepseek-chat"},
}


# --------------------------------------------------------------------------- helpers
def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def read_fixture(path: Path) -> str:
    return path.read_bytes().decode("utf-8")  # keep \r: progress spinners are part of the noise


def build_messages(spec: FixtureSpec, fixtures_dir: Path) -> list[dict]:
    raw = read_fixture(fixtures_dir / spec.file)
    if spec.kind == "chat":
        return json.loads(raw)["messages"]
    if not spec.task:
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": raw}]
    body = raw if raw.endswith("\n") else raw + "\n"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"{spec.task}\n\n```{spec.fence_lang}\n{body}```"},
    ]


def all_text(messages: list[dict]) -> str:
    return "\n".join(message_text(m) for m in messages)


def verdict(input_ok: bool, savings_pct: float, answer: dict | None = None, judge_delta: float | None = None) -> str:
    if not input_ok:
        return "FAIL"
    if answer is not None and answer.get("after_critical_failed") and not answer.get("before_critical_failed"):
        return "FAIL"
    if judge_delta is not None and judge_delta > 0.3:
        return "WARN"
    if answer is not None and answer.get("after_critical_failed"):
        return "WARN"  # the model missed it with AND without compression: not our regression
    return "PASS" if savings_pct >= 25 else "WARN"


# --------------------------------------------------------------------------- offline
@dataclass
class OfflineRow:
    fixture: str
    preset: str
    raw_tokens: int
    compressed_tokens: int
    pct_saved: float
    compression_ms: float
    guardrail_fallback: bool
    span_retention_pct: float
    spans_total: int
    spans_dropped_on_purpose: int
    checks_passed: int
    checks_total: int
    failed_checks: list[str]
    prefix_intact: bool
    verdict: str
    est_cost_before_usd: float | None = None
    est_cost_after_usd: float | None = None
    messages: list[dict] = field(default_factory=list, repr=False)


def run_offline(fixtures_dir: Path, presets: list[str], names: list[str], repeats: int = 5,
                cost_model: str = "gpt-6.3-astra") -> list[OfflineRow]:
    cfg = get_config()
    price = cfg.price(cost_model)
    counter = get_counter(cfg.get("tokenizer.encoding", "o200k_base"))
    rows: list[OfflineRow] = []
    for name in names:
        spec = FIXTURES[name]
        messages = build_messages(spec, fixtures_dir)
        raw_tokens = counter.count_messages(messages)
        for preset in presets:
            if preset == "raw":
                out, ms, fallback = messages, 0.0, False
            else:
                timings = []
                for _ in range(repeats):  # median of N runs; first run also pays tokenizer warm-up
                    t0 = time.perf_counter()
                    tr = transform_messages(messages, preset=preset, cfg=cfg)
                    timings.append((time.perf_counter() - t0) * 1000)
                out, ms, fallback = tr.messages, statistics.median(timings), tr.guardrail_triggered
            text_out = all_text(out)
            spans = (0, 0, 0) if preset == "raw" else (tr.spans_total, tr.spans_required, tr.spans_missing)
            retention = 100.0 if not spans[1] else 100.0 * (spans[1] - spans[2]) / spans[1]
            applicable = [c for c in spec.input_checks if not (preset == "raw" and c.name.startswith("compression:"))]
            checks = run_checks(applicable, text_out)
            comp_tokens = counter.count_messages(out)
            pct = 100.0 * (raw_tokens - comp_tokens) / raw_tokens if raw_tokens else 0.0
            ok = not checks["critical_failed"] and not fallback
            rows.append(OfflineRow(
                fixture=name, preset=preset, raw_tokens=raw_tokens, compressed_tokens=comp_tokens,
                pct_saved=round(pct, 1), compression_ms=round(ms, 2), guardrail_fallback=fallback,
                span_retention_pct=round(retention, 1), spans_total=spans[0],
                spans_dropped_on_purpose=spans[0] - spans[1], checks_passed=checks["passed"],
                checks_total=checks["total"], failed_checks=checks["failed"],
                prefix_intact=prefix_unchanged(messages, out, cfg),
                verdict="BASELINE" if preset == "raw" else verdict(ok and prefix_unchanged(messages, out, cfg), pct),
                est_cost_before_usd=raw_tokens * price["input"] / 1e6 if price else None,
                est_cost_after_usd=comp_tokens * price["input"] / 1e6 if price else None,
                messages=out,
            ))
    return rows


# --------------------------------------------------------------------------- live
@dataclass
class LiveResult:
    provider: str
    model: str
    fixture: str
    preset: str
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None
    latency_ms: float
    answer: str
    error: str | None = None
    answer_checks: dict | None = None
    cost_usd: float | None = None


def call_chat(provider: str, model: str, messages: list[dict], max_tokens: int, timeout: float = 180.0) -> tuple[dict, float]:
    p = PROVIDERS[provider]
    headers = {"Authorization": f"Bearer {os.environ[p['key']]}", "Content-Type": "application/json"}
    if provider == "openrouter":
        headers["X-Title"] = "tokensaver-benchmark"
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": 0}
    body["max_completion_tokens" if provider == "openai" else "max_tokens"] = max_tokens
    t0 = time.perf_counter()
    with httpx.Client(timeout=timeout) as client:
        for _ in range(3):
            r = client.post(f"{p['base_url']}/chat/completions", headers=headers, json=body)
            if r.status_code == 400 and "temperature" in r.text and "temperature" in body:
                body.pop("temperature")  # reasoning models only accept the default
                continue
            if r.status_code in (429, 500, 502, 503, 529):
                time.sleep(5)
                continue
            break
    ms = (time.perf_counter() - t0) * 1000
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json(), ms


def parse_response(data: dict) -> tuple[str, int | None, int | None, int | None]:
    choice = (data.get("choices") or [{}])[0]
    answer = (choice.get("message") or {}).get("content") or ""
    u = data.get("usage") or {}
    cached = ((u.get("prompt_tokens_details") or {}).get("cached_tokens"))
    return answer, u.get("prompt_tokens"), u.get("completion_tokens"), cached


def judge(provider: str, model: str, task_messages: list[dict], before: str, after: str) -> dict | None:
    question = message_text(task_messages[-1])[:6000]
    prompt = (
        "You compare two answers to the same engineering question. Score each from 1 to 5 on correctness, "
        "completeness, actionability and conciseness. Reply with JSON only: "
        '{"A":{"correctness":n,"completeness":n,"actionability":n,"conciseness":n},"B":{...}}\n\n'
        f"QUESTION (may be truncated):\n{question}\n\nANSWER A:\n{before}\n\nANSWER B:\n{after}"
    )
    try:
        data, _ = call_chat(provider, model, [{"role": "user", "content": prompt}], 400)
        text = parse_response(data)[0]
        text = text[text.find("{"): text.rfind("}") + 1]
        scores = json.loads(text)
        mean = lambda d: sum(d.values()) / len(d)  # noqa: E731
        return {"before": scores["A"], "after": scores["B"], "delta": round(mean(scores["A"]) - mean(scores["B"]), 2)}
    except Exception as exc:  # judge is optional; never fail the run on it
        return {"error": str(exc)[:200]}


def run_live(offline: list[OfflineRow], fixtures_dir: Path, presets: list[str], max_tokens: int, use_judge: bool,
             providers: list[str] | None = None) -> tuple[list[LiveResult], list[str], dict]:
    cfg = get_config()
    targets: list[tuple[str, str]] = []
    skipped: list[str] = []
    for prov, p in PROVIDERS.items():
        if providers and prov not in providers:
            continue
        if not os.environ.get(p["key"]):
            skipped.append(f"{prov} (no {p['key']})")
            continue
        for model in (os.environ.get(p["models_env"]) or p["default"]).split(","):
            targets.append((prov, model.strip()))
    results: list[LiveResult] = []
    judgements: dict[str, Any] = {}
    by_key = {(r.fixture, r.preset): r for r in offline}
    for prov, model in targets:
        for name, spec in FIXTURES.items():
            if not any((name, ps) in by_key for ps in presets):
                continue
            answers: dict[str, str] = {}
            for preset in presets:
                row = by_key.get((name, preset))
                if row is None:
                    continue
                try:
                    data, ms = call_chat(prov, model, row.messages, max_tokens)
                    answer, pt, ct, cached = parse_response(data)
                    res = LiveResult(prov, model, name, preset, pt, ct, cached, round(ms), answer)
                    res.answer_checks = run_checks(spec.answer_checks, answer)
                    price = cfg.price(model)
                    if price and pt is not None:
                        cached_n = cached or 0
                        res.cost_usd = ((pt - cached_n) * price["input"] + cached_n * price["cached_input"]
                                        + (ct or 0) * price["output"]) / 1e6
                    answers[preset] = answer
                except Exception as exc:
                    res = LiveResult(prov, model, name, preset, None, None, None, 0, "", error=str(exc)[:300])
                results.append(res)
                print(f"  {prov}/{model} {name} {preset}: {res.prompt_tokens} prompt tokens, {res.error or 'ok'}")
            if use_judge and "raw" in answers:
                jp = os.environ.get("BENCH_JUDGE_PROVIDER", prov)
                jm = os.environ.get("BENCH_JUDGE_MODEL", model)
                for preset, ans in answers.items():
                    if preset != "raw":
                        judgements[f"{prov}/{model}/{name}/{preset}"] = judge(
                            jp, jm, by_key[(name, "raw")].messages, answers["raw"], ans)
    return results, skipped, judgements


# --------------------------------------------------------------------------- reports
def write_reports(out_dir: Path, offline: list[OfflineRow], live: list[LiveResult], skipped: list[str], judgements: dict,
                  backend: str, live_requested: bool, cost_model: str = "gpt-6.3-astra") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    data = {
        "generated_at": stamp,
        "tokenizer": backend,
        "cost_reference_model": cost_model,
        "offline": [{k: v for k, v in r.__dict__.items() if k != "messages"} for r in offline],
        "live": [r.__dict__ for r in live],
        "live_skipped": skipped,
        "judge": judgements,
    }
    (out_dir / "comparison_report.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    md = ["# tokensaver benchmark", "", f"Generated {stamp}. Tokenizer: `{backend}`.", ""]
    md += ["## Offline: compression and fact retention (no API calls)", "",
           "| Fixture | Preset | Tokens before | Tokens after | Saved | Required-span retention | Input checks "
           "| Prefix intact | Fallback | Median ms | Verdict |",
           "|---|---|---:|---:|---:|---:|---:|:-:|:-:|---:|:-:|"]
    for r in offline:
        md.append(f"| {r.fixture} | {r.preset} | {r.raw_tokens:,} | {r.compressed_tokens:,} | {r.pct_saved:.1f}% | "
                  f"{r.span_retention_pct:.1f}% | {r.checks_passed}/{r.checks_total} | {'yes' if r.prefix_intact else 'NO'} | "
                  f"{'yes' if r.guardrail_fallback else 'no'} | {r.compression_ms:.1f} | {r.verdict} |")
    totals: dict[str, list[int]] = {}
    for r in offline:
        t = totals.setdefault(r.preset, [0, 0])
        t[0] += r.raw_tokens
        t[1] += r.compressed_tokens
    price = get_config().price(cost_model)
    md += ["", f"| Preset | Total before | Total after | Saved | Input cost per run at {cost_model} prices |",
           "|---|---:|---:|---:|---:|"]
    for p, (a, b) in totals.items():
        cost = f"${a * price['input'] / 1e6:.4f} -> ${b * price['input'] / 1e6:.4f}" if price else "n/a (no price set)"
        md.append(f"| {p} | {a:,} | {b:,} | {100 * (a - b) / a:.1f}% | {cost} |")
    failed = [r for r in offline if r.failed_checks]
    if failed:
        md += ["", "Failed input checks:", ""] + [f"- {r.fixture} / {r.preset}: {', '.join(r.failed_checks)}" for r in failed]

    md += ["", "## Live provider runs", ""]
    if not live:
        md.append("No live calls were made" + (" (no API keys found)." if live_requested else " (run with --live)."))
    else:
        md += ["| Provider / model | Fixture | Preset | Prompt tokens | Cached | Output tokens | Latency ms "
               "| Answer checks | Cost USD | Verdict |",
               "|---|---|---|---:|---:|---:|---:|---:|---:|:-:|"]
        raw_by = {(r.provider, r.model, r.fixture): r for r in live if r.preset == "raw"}
        off_by = {(r.fixture, r.preset): r for r in offline}
        for r in live:
            ac = r.answer_checks or {"passed": 0, "total": 0, "critical_failed": []}
            base = raw_by.get((r.provider, r.model, r.fixture))
            v = "BASELINE" if r.preset == "raw" else ("ERROR" if r.error else verdict(
                off_by[(r.fixture, r.preset)].verdict != "FAIL",
                off_by[(r.fixture, r.preset)].pct_saved,
                {"after_critical_failed": ac["critical_failed"],
                 "before_critical_failed":
                     (base.answer_checks or {}).get("critical_failed") if base and base.answer_checks else []},
                (judgements.get(f"{r.provider}/{r.model}/{r.fixture}/{r.preset}") or {}).get("delta"),
            ))
            cost = f"{r.cost_usd:.5f}" if r.cost_usd is not None else "n/a"
            md.append(f"| {r.provider}/{r.model} | {r.fixture} | {r.preset} | {r.prompt_tokens or '-'} "
                      f"| {r.cached_tokens or 0} | "
                      f"{r.completion_tokens or '-'} | {r.latency_ms} | {ac['passed']}/{ac['total']} | {cost} | {v} |")
        md += ["", "### Answer excerpts", ""]
        for r in live:
            if r.preset in ("raw", "balanced") and r.answer:
                excerpt = r.answer.strip().replace("\n", " ")[:400]
                md.append(f"- **{r.provider}/{r.model} {r.fixture} {r.preset}**: {excerpt}")
    if skipped:
        md += ["", "Skipped providers: " + ", ".join(skipped)]
    if judgements:
        md += ["", "## Judge", "", "| Run | Delta (before - after, 1-5 scale) |", "|---|---:|"]
        md += [f"| {k} | {v.get('delta', v.get('error'))} |" for k, v in judgements.items()]
    md += ["", "Verdict rules: PASS = all critical checks pass, cached prefix intact, no fallback, >= 25% saved "
           "(and judge delta <= 0.3 when used). WARN = checks pass but savings < 25%, or the model misses the fact "
           "with and without compression. FAIL = a critical fact lost, or the model gets it right before and wrong after."]
    (out_dir / "comparison_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def log_bench(rows: list[OfflineRow], cost_model: str) -> None:
    """Record benchmark runs as mode=bench. `tokensaver gain` ignores them unless --include-bench."""
    try:
        from tokensaver.telemetry import RequestRecord, Telemetry

        tele = Telemetry()
        for r in rows:
            if r.preset == "raw":
                continue
            tele.log(RequestRecord(
                mode="bench", provider="offline", model=cost_model, preset=r.preset,
                raw_input_tokens=r.raw_tokens, compressed_input_tokens=r.compressed_tokens,
                compression_ms=r.compression_ms, guardrail_triggered=r.guardrail_fallback,
                content_types=[r.fixture], events=[f"verdict:{r.verdict}"],
            ))
    except Exception as exc:  # never fail a benchmark over telemetry
        print(f"telemetry skipped: {exc}", file=sys.stderr)


def print_table(offline: list[OfflineRow]) -> None:
    try:
        from rich.console import Console
        from rich.table import Table
    except ImportError:  # pragma: no cover
        for r in offline:
            print(r.fixture, r.preset, r.raw_tokens, r.compressed_tokens, f"{r.pct_saved}%", r.verdict)
        return
    t = Table(title="tokensaver: before vs after (offline, real tokenizer)")
    for col in ("fixture", "preset", "before", "after", "saved", "retention", "checks", "ms", "verdict"):
        t.add_column(col, justify="right" if col in ("before", "after", "saved", "retention", "ms") else "left")
    for r in offline:
        style = {"PASS": "green", "WARN": "yellow", "FAIL": "red"}.get(r.verdict, "dim")
        t.add_row(r.fixture, r.preset, f"{r.raw_tokens:,}", f"{r.compressed_tokens:,}", f"{r.pct_saved:.1f}%",
                  f"{r.span_retention_pct:.1f}%", f"{r.checks_passed}/{r.checks_total}", f"{r.compression_ms:.1f}",
                  f"[{style}]{r.verdict}[/{style}]")
    Console().print(t)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="call every provider that has an API key")
    ap.add_argument("--judge", action="store_true", help="LLM-as-judge on before vs after answers (live only)")
    ap.add_argument("--presets", default=",".join(PRESETS))
    ap.add_argument("--fixtures", default=",".join(FIXTURES), help="comma separated fixture names")
    ap.add_argument("--fixtures-dir", default=str(HERE / "fixtures"))
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--max-tokens", type=int, default=700)
    ap.add_argument("--env-file", default=str(ROOT / ".env"))
    ap.add_argument("--providers", default="", help="comma separated subset of: " + ",".join(PROVIDERS))
    ap.add_argument("--cost-model", default="gpt-6.3-astra", help="model whose pricing is used for offline cost estimates")
    ap.add_argument("--no-telemetry", action="store_true", help="don't log runs to ~/.tokensaver (mode=bench)")
    args = ap.parse_args(argv)

    load_dotenv(Path(args.env_file))
    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    if "raw" not in presets:
        presets.insert(0, "raw")
    names = [n.strip() for n in args.fixtures.split(",") if n.strip()]
    backend = get_counter(get_config().get("tokenizer.encoding", "o200k_base")).backend
    if not backend.startswith("tiktoken"):
        print("WARNING: tiktoken encodings unavailable, token counts are estimates.", file=sys.stderr)

    offline = run_offline(Path(args.fixtures_dir), presets, names, cost_model=args.cost_model)
    print_table(offline)
    if not args.no_telemetry:
        log_bench(offline, args.cost_model)
    live: list[LiveResult] = []
    skipped: list[str] = []
    judgements: dict = {}
    if args.live:
        wanted = [p.strip() for p in args.providers.split(",") if p.strip()] or None
        live, skipped, judgements = run_live(offline, Path(args.fixtures_dir), presets, args.max_tokens, args.judge, wanted)
        if skipped:
            print("skipped:", ", ".join(skipped))
    write_reports(Path(args.out), offline, live, skipped, judgements, backend, args.live, args.cost_model)
    print(f"reports written to {Path(args.out) / 'comparison_report.md'} and .json")
    return 1 if any(r.verdict == "FAIL" for r in offline) else 0


if __name__ == "__main__":
    sys.exit(main())
