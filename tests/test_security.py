"""Things that keep a local tool local: bind address, optional proxy token, telemetry retention."""

import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tokensaver.cli import app
from tokensaver.config import is_loopback
from tokensaver.proxy import create_app
from tokensaver.telemetry import RequestRecord, Telemetry

from .conftest import make_cfg

runner = CliRunner()


@pytest.mark.parametrize("host,expected", [
    ("127.0.0.1", True), ("127.0.0.53", True), ("localhost", True), ("::1", True), ("[::1]", True),
    ("0.0.0.0", False), ("::", False), ("192.168.1.20", False), ("example.com", False), ("", False),
])
def test_is_loopback(host, expected):
    assert is_loopback(host) is expected


@pytest.mark.parametrize("cmd", [["proxy", "--host", "0.0.0.0"], ["dashboard", "--host", "0.0.0.0", "--no-open"]])
def test_refuses_to_listen_beyond_this_machine(cmd):
    r = runner.invoke(app, cmd)
    assert r.exit_code == 2
    assert "refusing to start" in r.output and "--allow-remote" in r.output


def test_proxy_token_is_enforced_when_set(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TOKENSAVER_PROXY_TOKEN", "s3cret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    upstream = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [], "usage": {}}))
    client = TestClient(create_app(cfg, transport=upstream, telemetry=Telemetry(path=tmp_path / "t.db", cfg=cfg)))
    body = {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]}

    assert client.get("/health").status_code == 200  # health check stays open
    assert client.post("/v1/chat/completions", json=body).status_code == 401
    assert client.post("/v1/chat/completions", json=body, headers={"X-TokenSaver-Token": "wrong"}).status_code == 401
    assert client.get("/dashboard/data").status_code == 401
    ok = client.post("/v1/chat/completions", json=body, headers={"X-TokenSaver-Token": "s3cret"})
    assert ok.status_code == 200


def test_no_token_means_no_check(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("TOKENSAVER_PROXY_TOKEN", raising=False)
    client = TestClient(create_app(cfg, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                                   telemetry=Telemetry(path=tmp_path / "t.db", cfg=cfg)))
    assert client.get("/dashboard/data").status_code == 200


def test_old_telemetry_rows_are_pruned(tmp_path):
    cfg = make_cfg(**{"telemetry.retention_days": 30})
    tele = Telemetry(path=tmp_path / "t.db", cfg=cfg)
    tele.log(RequestRecord(mode="wrap", raw_input_tokens=100, compressed_input_tokens=50))
    old = (datetime.now(UTC) - timedelta(days=45)).isoformat(timespec="seconds")
    with sqlite3.connect(tmp_path / "t.db") as con:
        con.execute("UPDATE requests SET timestamp = ?", (old,))
    tele.log(RequestRecord(mode="wrap", raw_input_tokens=100, compressed_input_tokens=50))
    assert Telemetry(path=tmp_path / "t.db", cfg=cfg).gain()["total"]["n"] == 1  # the 45-day-old row is gone
    keep_all = make_cfg(**{"telemetry.retention_days": 0})
    assert Telemetry(path=tmp_path / "t.db", cfg=keep_all).prune() == 0


def test_mcp_without_the_extra_gives_a_clear_message(monkeypatch):
    import tokensaver.mcp_server as m

    def missing(cfg=None):
        raise RuntimeError('the MCP server needs the mcp package: pip install "tokensaver[mcp]"')

    monkeypatch.setattr(m, "build_server", missing)
    r = runner.invoke(app, ["mcp"])
    assert r.exit_code == 1 and "pip install" in r.output
