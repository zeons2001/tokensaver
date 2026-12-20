import json
import sys
from pathlib import Path

from typer.testing import CliRunner

from tokensaver.cli import app

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def test_cli_compress_stdin_and_gain():
    log = (ROOT / "benchmarks/fixtures/01_pytest_traceback.txt").read_bytes().decode()
    r = runner.invoke(app, ["compress", "-p", "balanced", "--no-stats"], input=log)
    assert r.exit_code == 0, r.output
    assert "src/auth/tokens.py:142" in r.stdout and "test_login_ok PASSED" not in r.stdout
    g = runner.invoke(app, ["gain", "--format", "json"])
    data = json.loads(g.stdout)
    assert data["total"]["n"] == 1 and data["total"]["saved"] > 1000


def test_cli_wrap_keeps_exit_code():
    code = "import sys\nfor i in range(50): print(f'Collecting pkg{i}')\nprint('ERROR: boom happened here')\nsys.exit(4)"
    r = runner.invoke(app, ["wrap", "--", sys.executable, "-c", code])
    assert r.exit_code == 4
    assert "ERROR: boom happened here" in r.stdout


def test_cli_rejects_bad_preset():
    r = runner.invoke(app, ["compress", "-p", "extreme"], input="x")
    assert r.exit_code != 0


def test_offline_benchmark_gate(tmp_path):
    sys.path.insert(0, str(ROOT / "benchmarks"))
    import compare_providers

    rc = compare_providers.main(["--out", str(tmp_path), "--env-file", str(tmp_path / "none.env")])
    from tokensaver.telemetry import Telemetry

    tele = Telemetry()
    assert tele.gain()["total"]["n"] == 0  # bench runs don't inflate your real savings
    assert tele.gain(include_bench=True)["total"]["n"] == 15  # 5 fixtures x 3 presets
    report = json.loads((tmp_path / "comparison_report.json").read_text(encoding="utf-8"))
    rows = [r for r in report["offline"] if r["preset"] != "raw"]
    assert rc == 0
    assert all(r["verdict"] in ("PASS", "WARN") for r in rows)
    assert all(r["span_retention_pct"] == 100.0 for r in rows)
    assert all(r["prefix_intact"] for r in rows)
    assert all(r["est_cost_after_usd"] < r["est_cost_before_usd"] for r in rows if r["pct_saved"] > 0)
    assert report["live"] == []  # nothing invented without keys
    assert (tmp_path / "comparison_report.md").read_text(encoding="utf-8").startswith("# tokensaver benchmark")


def test_live_harness_with_fake_provider(tmp_path, monkeypatch):
    """Exercises --live end to end without a network: real compression, fake model."""
    sys.path.insert(0, str(ROOT / "benchmarks"))
    import compare_providers

    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    for k in ("GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    sent = []

    def fake_call(provider, model, messages, max_tokens, timeout=180.0):
        sent.append(messages)
        answer = "src/auth/tokens.py:142 raises KeyError 'exp'. proration.py:88 uses ROUND_DOWN, use ROUND_HALF_UP."
        tokens = sum(len(compare_providers.message_text(m)) for m in messages) // 4
        return {"choices": [{"message": {"content": answer}}], "usage": {"prompt_tokens": tokens, "completion_tokens": 30}}, 12.0

    monkeypatch.setattr(compare_providers, "call_chat", fake_call)
    rc = compare_providers.main(["--live", "--fixtures", "01_pytest_traceback", "--out", str(tmp_path),
                                 "--env-file", str(tmp_path / "none.env")])
    report = json.loads((tmp_path / "comparison_report.json").read_text(encoding="utf-8"))
    assert rc == 0
    assert len(report["live"]) == 4  # raw + 3 presets
    assert all(r["answer_checks"]["critical_failed"] == [] for r in report["live"])
    assert "gemini (no GEMINI_API_KEY)" in report["live_skipped"]
    raw_prompt = next(r for r in report["live"] if r["preset"] == "raw")["prompt_tokens"]
    bal_prompt = next(r for r in report["live"] if r["preset"] == "balanced")["prompt_tokens"]
    assert bal_prompt < raw_prompt
    md = (tmp_path / "comparison_report.md").read_text(encoding="utf-8")
    assert "| openai/gpt-6-luna | 01_pytest_traceback | balanced |" in md and "| PASS |" in md
