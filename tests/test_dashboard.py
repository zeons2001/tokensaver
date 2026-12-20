from datetime import date

import httpx
from fastapi.testclient import TestClient

from tokensaver.dashboard import _fill_days, create_dashboard_app, dashboard_html
from tokensaver.proxy import create_app
from tokensaver.telemetry import RequestRecord, Telemetry


def seeded(cfg, tmp_path):
    tele = Telemetry(path=tmp_path / "t.db", cfg=cfg)
    tele.log(RequestRecord(mode="wrap", raw_input_tokens=4000, compressed_input_tokens=1200, content_types=["pytest"]))
    tele.log(RequestRecord(mode="proxy", model="gpt-6.3-astra", raw_input_tokens=10000, compressed_input_tokens=5000,
                           cached_tokens=2000, content_types=["json"], guardrail_triggered=True))
    tele.log(RequestRecord(mode="bench", raw_input_tokens=99999, compressed_input_tokens=1))
    return tele


def test_dashboard_page_and_data(cfg, tmp_path):
    client = TestClient(create_dashboard_app(cfg, seeded(cfg, tmp_path)))
    page = client.get("/dashboard")
    assert page.status_code == 200 and "tokensaver dashboard" in page.text
    assert "http://" not in page.text.replace("http://www.w3.org/2000/svg", "")  # no external requests
    d = client.get("/dashboard/data?days=7").json()
    assert d["enabled"] and d["days"] == 7 and len(d["daily"]) == 7
    assert d["total"]["n"] == 2 and d["total"]["saved"] == 2800 + 5000  # bench left out
    assert d["daily"][-1]["saved"] == 7800 and d["daily"][-1]["fallbacks"] == 1
    assert d["cache"] == {"n": 1, "cached": 2000, "sent": 5000, "hit_rate_pct": 40.0}
    assert [r["mode"] for r in d["recent"]] == ["proxy", "wrap"]
    assert d["recent"][0]["fallback"] is True and d["recent"][0]["content_types"] == ["json"]
    assert {t["type"] for t in d["by_type"]} == {"pytest", "json"}
    with_bench = client.get("/dashboard/data?days=7&include_bench=true").json()
    assert with_bench["total"]["n"] == 3
    assert client.get("/dashboard/data?days=0").status_code == 422


def test_proxy_serves_the_dashboard_too(cfg, tmp_path):
    app = create_app(cfg, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                     telemetry=seeded(cfg, tmp_path))
    client = TestClient(app)
    assert client.get("/dashboard").status_code == 200
    assert client.get("/dashboard/data").json()["total"]["n"] == 2


def test_fill_days_has_one_row_per_day():
    rows = _fill_days([{"day": "2026-12-20", "n": 2, "raw": 10, "comp": 4, "saved": 6, "cached": 0, "fallbacks": 0}],
                      3, today=date(2026, 12, 21))
    assert [r["day"] for r in rows] == ["2026-12-19", "2026-12-20", "2026-12-21"]
    assert [r["saved"] for r in rows] == [0, 6, 0]


def test_disabled_telemetry(tmp_path):
    from tests.conftest import make_cfg

    cfg = make_cfg(**{"telemetry.enabled": False})
    client = TestClient(create_dashboard_app(cfg))
    assert client.get("/dashboard/data").json() == {"enabled": False}
    assert "<svg" not in dashboard_html()  # charts are drawn at runtime from the data
