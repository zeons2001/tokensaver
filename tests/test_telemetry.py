import sqlite3

from tokensaver.config import load_config
from tokensaver.telemetry import MODES, CacheWatch, RequestRecord, Telemetry, estimate_cost

from .conftest import make_cfg


def test_default_db_location_is_under_home(monkeypatch, tmp_path):
    monkeypatch.delenv("TOKENSAVER_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows
    path = load_config().telemetry_path()
    assert path.name == "telemetry.db" and path.parent.name == ".tokensaver"


def test_schema_has_every_required_column(tmp_path):
    Telemetry(path=tmp_path / "t.db", cfg=load_config())
    cols = {r[1] for r in sqlite3.connect(tmp_path / "t.db").execute("PRAGMA table_info(requests)")}
    required = {"id", "timestamp", "mode", "provider", "model", "preset", "raw_input_tokens", "compressed_input_tokens",
                "output_tokens", "cached_tokens", "tokens_saved", "pct_saved", "compression_ms", "upstream_ms",
                "est_cost_raw_usd", "est_cost_actual_usd", "guardrail_triggered", "content_types_json"}
    assert required <= cols
    assert MODES == ("proxy", "wrap", "compress", "bench")


def test_privacy_costs_and_quota(tmp_path):
    cfg = make_cfg(**{"quota.five_hour_tokens": 1000})
    tele = Telemetry(path=tmp_path / "t.db", cfg=cfg)
    tele.log(RequestRecord(mode="proxy", model="gpt-6.3-astra", raw_input_tokens=1000, compressed_input_tokens=400,
                           output_tokens=100, cached_tokens=100, payload_raw="SECRET PROMPT", content_types=["pytest"]))
    row = sqlite3.connect(tmp_path / "t.db").execute(
        "SELECT payload_raw, est_cost_raw_usd, est_cost_actual_usd FROM requests").fetchone()
    assert row[0] is None  # raw text is never stored by default
    # gpt-6.3-astra: $8 in, $0.40 cached, $40 out per 1M
    assert abs(row[1] - (1000 * 8 + 100 * 40) / 1e6) < 1e-12
    assert abs(row[2] - (300 * 8 + 100 * 0.40 + 100 * 40) / 1e6) < 1e-12
    g = tele.gain()["total"]
    assert g["saved"] == 600 and g["pct_saved"] == 60.0 and g["five_hour_windows_saved"] == 0.6
    assert g["usd_saved"] > 0


def test_payloads_stored_only_when_debug_enabled(tmp_path):
    cfg = make_cfg(**{"telemetry.debug_store_payloads": True})
    tele = Telemetry(path=tmp_path / "t.db", cfg=cfg)
    tele.log(RequestRecord(mode="wrap", payload_raw="raw text", payload_compressed="short"))
    assert sqlite3.connect(tmp_path / "t.db").execute("SELECT payload_raw FROM requests").fetchone()[0] == "raw text"


def test_breakdowns_and_bench_exclusion(tmp_path):
    tele = Telemetry(path=tmp_path / "t.db", cfg=load_config())
    tele.log(RequestRecord(mode="wrap", raw_input_tokens=1000, compressed_input_tokens=200, content_types=["pytest"]))
    tele.log(RequestRecord(mode="proxy", raw_input_tokens=500, compressed_input_tokens=400, content_types=["json", "text"]))
    tele.log(RequestRecord(mode="bench", raw_input_tokens=9999, compressed_input_tokens=1, content_types=["x"]))
    assert tele.gain()["total"]["n"] == 2
    assert tele.gain(include_bench=True)["total"]["n"] == 3
    types = {r["type"]: r for r in tele.by_type()}
    assert types["pytest"]["saved"] == 800 and types["json"]["saved"] == 50 and "x" not in types
    day = tele.daily()[0]
    assert day["n"] == 2 and day["saved"] == 900
    export = tele.export_json()
    assert set(export) == {"total", "today", "daily", "by_type"}


def test_unknown_model_cost_is_none_not_invented():
    assert estimate_cost(load_config(), "some-new-model", 1000, 10) is None
    assert load_config().price("gemini-2.5-flash") == {"input": 0.30, "output": 2.50, "cached_input": 0.03}


def test_cache_watch_flags_regression():
    w = CacheWatch()
    assert w.observe("p1", 1000) is None
    assert w.observe("p1", 900) is None
    assert "cache_regression" in w.observe("p1", 10)
