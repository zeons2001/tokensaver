"""Local OpenAI-compatible proxy.

    POST /v1/chat/completions   OpenAI Chat Completions (OpenAI, Gemini, OpenRouter, DeepSeek, Ollama)
    POST /v1/responses          OpenAI Responses API
    POST /v1/messages           Anthropic Messages passthrough
    GET  /health, GET /stats, GET /dashboard

Per-request headers:
    X-TokenSaver-Preset: safe | balanced | aggressive | off
    X-TokenSaver-Bypass: true
    X-TokenSaver-Force-Model: <model>
    X-TokenSaver-Strict-Quality: true
    X-TokenSaver-Token: <secret>      required when TOKENSAVER_PROXY_TOKEN or proxy.auth_token is set
"""

from __future__ import annotations

import hmac
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import __version__
from .config import Config, Provider, get_config, proxy_token
from .dashboard import add_dashboard_routes
from .session import TransformResult, prefix_unchanged, transform_messages
from .telemetry import CacheWatch, RequestRecord, Telemetry

log = logging.getLogger("tokensaver.proxy")

_HOP_HEADERS = {
    "host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "upgrade",
    "proxy-authorization", "accept-encoding", "content-encoding",
}


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def extract_usage(payload: dict) -> dict[str, int]:
    """Normalise usage from Chat Completions, Responses and Anthropic payloads."""
    u = payload.get("usage") or (payload.get("response") or {}).get("usage") or (payload.get("message") or {}).get("usage") or {}
    if not isinstance(u, dict):
        return {}
    inp = u.get("prompt_tokens", u.get("input_tokens", 0)) or 0
    out = u.get("completion_tokens", u.get("output_tokens", 0)) or 0
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    cached = (details.get("cached_tokens") if isinstance(details, dict) else 0) or u.get("cache_read_input_tokens", 0) or 0
    return {"input": int(inp), "output": int(out), "cached": int(cached)}


class SSEUsageSniffer:
    """Watches an SSE byte stream for usage blocks without changing a single byte."""

    def __init__(self) -> None:
        self._buf = b""
        self.usage: dict[str, int] = {}

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if not data or data == b"[DONE]":
                continue
            try:
                payload = json.loads(data)
            except ValueError:
                continue
            u = extract_usage(payload)
            if not u:
                continue
            for k, v in u.items():  # anthropic splits usage across message_start / message_delta
                if v:
                    self.usage[k] = v


def create_app(
    cfg: Config | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    telemetry: Telemetry | None = None,
) -> FastAPI:
    cfg = cfg or get_config()
    tele = telemetry or Telemetry(cfg=cfg)
    cache_watch = CacheWatch()
    timeout = httpx.Timeout(float(cfg.get("proxy.timeout_s", 600)), connect=15.0)
    client = httpx.AsyncClient(transport=transport, timeout=timeout)
    warnings: list[str] = []

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()

    app = FastAPI(title="tokensaver proxy", version=__version__, lifespan=lifespan)
    token = proxy_token(cfg)

    @app.middleware("http")
    async def require_token(request: Request, call_next):  # noqa: ANN001, ANN202
        # /health stays open so you can check the proxy is up; everything else needs the token.
        if token and request.url.path != "/health":
            sent = request.headers.get("x-tokensaver-token", "")
            if not hmac.compare_digest(sent.encode(), token.encode()):
                return JSONResponse({"error": {"message": "tokensaver: missing or wrong X-TokenSaver-Token header",
                                               "type": "unauthorized"}}, status_code=401)
        return await call_next(request)

    add_dashboard_routes(app, tele)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "preset": cfg.default_preset, "providers": sorted(cfg.providers())}

    @app.get("/stats")
    async def stats() -> dict[str, Any]:
        data = tele.gain() if tele.enabled else {}
        data["cache_warnings"] = warnings[-20:]
        return data

    def upstream_headers(request: Request, provider: Provider) -> dict[str, str]:
        headers = {k: v for k, v in request.headers.items()
                   if k.lower() not in _HOP_HEADERS and not k.lower().startswith("x-tokensaver")}
        key = provider.api_key()
        if provider.kind == "anthropic":
            if key:
                headers["x-api-key"] = key
                headers.pop("authorization", None)
            headers.setdefault("anthropic-version", "2023-06-01")
        elif key:
            headers["authorization"] = f"Bearer {key}"
        return headers

    async def handle(request: Request, path: str, kind: str) -> Response:
        body = await request.json()
        h = request.headers
        bypass = _truthy(h.get("x-tokensaver-bypass"))
        preset = (h.get("x-tokensaver-preset") or cfg.default_preset).lower()
        force_model = h.get("x-tokensaver-force-model")
        strict = _truthy(h.get("x-tokensaver-strict-quality"))
        if bypass:
            preset = "off"

        new_body, tr = transform_body(body, kind, preset, force_model, strict, cfg)
        model = new_body.get("model", "")
        provider = cfg.provider_for_model(model)
        if kind == "anthropic" and provider.kind != "anthropic":
            provider = cfg.providers()["anthropic"]
        url = provider.base_url + path
        headers = upstream_headers(request, provider)
        stream = bool(new_body.get("stream"))
        if stream and kind == "chat" and provider.stream_usage and cfg.get("proxy.inject_stream_usage", True):
            opts = dict(new_body.get("stream_options") or {})
            opts.setdefault("include_usage", True)
            new_body["stream_options"] = opts

        info_headers = {
            "x-tokensaver-preset": tr.preset,
            "x-tokensaver-raw-tokens": str(tr.raw_tokens),
            "x-tokensaver-compressed-tokens": str(tr.compressed_tokens),
            "x-tokensaver-guardrail": "fallback" if tr.guardrail_triggered else "ok",
        }
        if tr.route:
            info_headers["x-tokensaver-route"] = f"{tr.route.tier}:{tr.route.model}"

        def record(usage: dict[str, int], upstream_ms: float, status: int) -> None:
            events = list(tr.events) + [f"status:{status}"]
            if usage.get("input"):
                events.append(f"provider_input_tokens:{usage['input']}")
            warn = cache_watch.observe(tr.prefix_hash, usage.get("cached", 0)) if usage else None
            if warn:
                warnings.append(warn)
                events.append("cache_regression")
                log.warning(warn)
            try:
                tele.log(RequestRecord(
                    mode="proxy", provider=provider.name, model=model, preset=tr.preset,
                    raw_input_tokens=tr.raw_tokens, compressed_input_tokens=tr.compressed_tokens,
                    output_tokens=usage.get("output", 0), cached_tokens=usage.get("cached", 0),
                    compression_ms=tr.compression_ms, upstream_ms=upstream_ms,
                    guardrail_triggered=tr.guardrail_triggered, content_types=tr.content_types, events=events,
                    payload_raw=json.dumps(body)[:200_000], payload_compressed=json.dumps(new_body)[:200_000],
                ))
            except Exception:  # telemetry must never break a request
                log.exception("telemetry write failed")

        started = time.perf_counter()
        if not stream:
            resp = await client.post(url, json=new_body, headers=headers)
            upstream_ms = (time.perf_counter() - started) * 1000
            usage: dict[str, int] = {}
            try:
                usage = extract_usage(resp.json())
            except ValueError:
                pass
            record(usage, upstream_ms, resp.status_code)
            out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _HOP_HEADERS}
            out_headers.update(info_headers)
            return Response(content=resp.content, status_code=resp.status_code, headers=out_headers)

        req = client.build_request("POST", url, json=new_body, headers=headers)
        resp = await client.send(req, stream=True)
        sniffer = SSEUsageSniffer()

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in resp.aiter_bytes():  # decoded, so dropping content-encoding is safe
                    sniffer.feed(chunk)
                    yield chunk
            finally:
                await resp.aclose()
                record(sniffer.usage, (time.perf_counter() - started) * 1000, resp.status_code)

        out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _HOP_HEADERS}
        out_headers.update(info_headers)
        out_headers.setdefault("cache-control", "no-cache")
        return StreamingResponse(relay(), status_code=resp.status_code, headers=out_headers,
                                 media_type=resp.headers.get("content-type", "text/event-stream"))

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Response:
        return await handle(request, "/chat/completions", "chat")

    @app.post("/v1/responses")
    async def responses(request: Request) -> Response:
        return await handle(request, "/responses", "responses")

    @app.post("/v1/messages")
    async def messages(request: Request) -> Response:
        return await handle(request, "/messages", "anthropic")

    @app.exception_handler(httpx.HTTPError)
    async def upstream_error(_: Request, exc: httpx.HTTPError) -> JSONResponse:
        return JSONResponse({"error": {"message": f"tokensaver: upstream request failed: {exc}", "type": "upstream_error"}},
                            status_code=502)

    return app


def transform_body(
    body: dict, kind: str, preset: str, force_model: str | None, strict: bool, cfg: Config
) -> tuple[dict, TransformResult]:
    """Compress the conversation inside an API request body. Never touches the cached prefix."""
    new_body = dict(body)
    if kind == "responses":
        raw_input = body.get("input")
        if isinstance(raw_input, str):
            messages = [{"role": "user", "content": raw_input}]
        else:
            messages = [dict(item) for item in (raw_input or [])]
    else:
        messages = list(body.get("messages") or [])

    tr = transform_messages(
        messages, preset=preset, cfg=cfg, tools=body.get("tools"), model=body.get("model"),
        force_model=force_model, strict_quality=strict,
    )
    if not prefix_unchanged(messages, tr.messages, cfg):  # belt and braces: should be impossible
        log.error("cached prefix changed during compression, forwarding raw request")
        tr.messages, tr.compressed_tokens = messages, tr.raw_tokens
        tr.events.append("prefix_guard_fallback")

    if kind == "responses":
        new_body["input"] = tr.messages[0]["content"] if isinstance(body.get("input"), str) else tr.messages
    else:
        new_body["messages"] = tr.messages

    if force_model:
        new_body["model"] = force_model
    elif tr.route and tr.route.model:
        new_body["model"] = tr.route.model
        if tr.route.reasoning_effort and kind == "chat":
            new_body.setdefault("reasoning_effort", tr.route.reasoning_effort)
        elif tr.route.reasoning_effort and kind == "responses":
            new_body.setdefault("reasoning", {"effort": tr.route.reasoning_effort})
    return new_body, tr


def run(host: str | None = None, port: int | None = None) -> None:  # pragma: no cover
    import uvicorn

    cfg = get_config()
    uvicorn.run(create_app(cfg), host=host or cfg.get("proxy.host", "127.0.0.1"),
                port=int(port or cfg.get("proxy.port", 8787)), log_level="info")
