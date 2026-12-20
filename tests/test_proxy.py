import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tokensaver.proxy import SSEUsageSniffer, create_app, extract_usage
from tokensaver.telemetry import Telemetry

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures"
PYTEST_LOG = (FIXTURES / "01_pytest_traceback.txt").read_bytes().decode()


class Upstream:
    """Records what the proxy sent and answers like a provider would."""

    def __init__(self, stream_chunks: list[bytes] | None = None):
        self.requests: list[httpx.Request] = []
        self.stream_chunks = stream_chunks

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.stream_chunks is not None:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(self.stream_chunks))
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"content": [{"type": "text", "text": "hi"}],
                                             "usage": {"input_tokens": 50, "output_tokens": 5, "cache_read_input_tokens": 20}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "fix tokens.py:142"}}],
                                         "usage": {"prompt_tokens": 900, "completion_tokens": 12,
                                                   "prompt_tokens_details": {"cached_tokens": 128}}})

    @property
    def last_body(self) -> dict:
        return json.loads(self.requests[-1].content)


@pytest.fixture
def setup(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-anthropic")

    def make(upstream: Upstream):
        tele = Telemetry(path=tmp_path / "t.db", cfg=cfg)
        app = create_app(cfg, transport=httpx.MockTransport(upstream.handler), telemetry=tele)
        return TestClient(app), tele

    return make


def chat_body(**extra):
    body = {"model": "gpt-4o-mini", "messages": [
        {"role": "system", "content": "You are a reviewer."},
        {"role": "user", "content": f"why does CI fail?\n```\n{PYTEST_LOG}\n```"},
    ]}
    body.update(extra)
    return body


def test_health(setup):
    client, _ = setup(Upstream())
    assert client.get("/health").json()["status"] == "ok"


def test_chat_completions_compresses_tail_and_keeps_system(setup):
    up = Upstream()
    client, tele = setup(up)
    r = client.post("/v1/chat/completions", json=chat_body(), headers={"Authorization": "Bearer client-key"})
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == "fix tokens.py:142"
    sent = up.last_body
    assert sent["messages"][0] == {"role": "system", "content": "You are a reviewer."}
    assert "src/auth/tokens.py:142" in sent["messages"][1]["content"]
    assert "test_login_ok PASSED" not in sent["messages"][1]["content"]
    assert up.requests[-1].headers["authorization"] == "Bearer sk-test-openai"  # provider key from env
    assert str(up.requests[-1].url) == "https://api.openai.com/v1/chat/completions"
    assert int(r.headers["x-tokensaver-compressed-tokens"]) < int(r.headers["x-tokensaver-raw-tokens"])
    stats = client.get("/stats").json()
    assert stats["total"]["n"] == 1 and stats["total"]["saved"] > 0 and stats["total"]["cached"] == 128


def test_bypass_and_preset_off(setup):
    up = Upstream()
    client, _ = setup(up)
    body = chat_body()
    client.post("/v1/chat/completions", json=body, headers={"X-TokenSaver-Bypass": "true"})
    assert up.last_body["messages"] == body["messages"]
    client.post("/v1/chat/completions", json=body, headers={"X-TokenSaver-Preset": "off"})
    assert up.last_body["messages"] == body["messages"]


def test_force_model_routes_to_matching_provider(setup, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    up = Upstream()
    client, _ = setup(up)
    client.post("/v1/chat/completions", json=chat_body(), headers={"X-TokenSaver-Force-Model": "gemini-2.5-flash"})
    assert up.last_body["model"] == "gemini-2.5-flash"
    assert "generativelanguage.googleapis.com" in str(up.requests[-1].url)
    assert up.requests[-1].headers["authorization"] == "Bearer g-key"


def test_streaming_relays_bytes_unchanged_and_reads_usage(setup):
    chunks = [
        b'data: {"choices":[{"delta":{"content":"fix "}}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"tokens.py"}}]}\n\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":700,"completion_tokens":3,"prompt_tokens_details":{"cached_tokens":64}}}\n\n',
        b"data: [DONE]\n\n",
    ]
    up = Upstream(stream_chunks=chunks)
    client, tele = setup(up)
    with client.stream("POST", "/v1/chat/completions", json=chat_body(stream=True)) as r:
        received = b"".join(r.iter_raw())
    assert received == b"".join(chunks)
    assert up.last_body["stream"] is True
    assert up.last_body["stream_options"] == {"include_usage": True}  # injected for OpenAI
    g = tele.gain()["total"]
    assert g["n"] == 1 and g["cached"] == 64


def test_responses_api_and_anthropic_messages(setup):
    up = Upstream()
    client, _ = setup(up)
    r = client.post("/v1/responses", json={"model": "gpt-4o-mini", "instructions": "be brief",
                                           "input": [{"role": "user", "content": [{"type": "input_text", "text": PYTEST_LOG}]}]})
    assert r.status_code == 200
    sent = up.last_body
    assert sent["instructions"] == "be brief"
    assert "test_login_ok PASSED" not in sent["input"][0]["content"][0]["text"]

    r = client.post("/v1/messages", json={"model": "claude-sonnet-4-5", "max_tokens": 100, "system": "sys",
                                          "messages": [{"role": "user", "content": PYTEST_LOG}]},
                    headers={"anthropic-version": "2023-06-01"})
    assert r.status_code == 200
    req = up.requests[-1]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == "sk-test-anthropic"
    assert up.last_body["system"] == "sys"


def test_upstream_errors_are_passed_through(setup):
    class Failing(Upstream):
        def handler(self, request):
            self.requests.append(request)
            return httpx.Response(429, json={"error": {"message": "rate limited"}})

    client, _ = setup(Failing())
    r = client.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 429 and r.json()["error"]["message"] == "rate limited"


def test_usage_parsers():
    assert extract_usage({"usage": {"input_tokens": 10, "output_tokens": 2, "input_tokens_details": {"cached_tokens": 4}}}) == {"input": 10, "output": 2, "cached": 4}
    s = SSEUsageSniffer()
    s.feed(b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":40,"cache_read_input_tokens":30}}}\n')
    s.feed(b'data: {"type":"message_delta","usage":{"output_tokens":9}}\n')
    assert s.usage == {"input": 40, "cached": 30, "output": 9}


def test_stream_usage_not_injected_for_providers_without_support(setup, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    up = Upstream(stream_chunks=[b"data: [DONE]\n\n"])
    client, _ = setup(up)
    with client.stream("POST", "/v1/chat/completions", json=chat_body(model="gemini-2.5-flash", stream=True)) as r:
        r.read()
    assert "stream_options" not in up.last_body


async def test_async_client_against_proxy(cfg, tmp_path, monkeypatch):
    """Same flow through httpx.AsyncClient + ASGITransport, fully offline."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    up = Upstream()
    app = create_app(cfg, transport=httpx.MockTransport(up.handler), telemetry=Telemetry(path=tmp_path / "a.db", cfg=cfg))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tokensaver") as client:
        health = await client.get("/health")
        r = await client.post("/v1/chat/completions", json=chat_body(), headers={"X-TokenSaver-Preset": "aggressive"})
        stats = await client.get("/stats")
    assert health.json()["status"] == "ok"
    assert r.status_code == 200 and r.headers["x-tokensaver-preset"] == "aggressive"
    assert "src/auth/tokens.py:142" in up.last_body["messages"][1]["content"]
    assert stats.json()["total"]["saved"] > 0
