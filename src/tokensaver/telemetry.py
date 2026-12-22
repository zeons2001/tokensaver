"""Local SQLite telemetry. Metadata only, unless debug_store_payloads is on."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config, get_config

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    mode TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    preset TEXT,
    raw_input_tokens INTEGER DEFAULT 0,
    compressed_input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cached_tokens INTEGER DEFAULT 0,
    tokens_saved INTEGER DEFAULT 0,
    pct_saved REAL DEFAULT 0,
    compression_ms REAL DEFAULT 0,
    upstream_ms REAL DEFAULT 0,
    est_cost_raw_usd REAL,
    est_cost_actual_usd REAL,
    guardrail_triggered INTEGER DEFAULT 0,
    content_types_json TEXT,
    events_json TEXT,
    payload_raw TEXT,
    payload_compressed TEXT
);
CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(timestamp);
"""


MODES = ("proxy", "wrap", "compress", "bench")


@dataclass
class RequestRecord:
    mode: str  # one of MODES
    provider: str | None = None
    model: str | None = None
    preset: str | None = None
    raw_input_tokens: int = 0
    compressed_input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    compression_ms: float = 0.0
    upstream_ms: float = 0.0
    guardrail_triggered: bool = False
    content_types: list[str] | None = None
    events: list[str] | None = None
    payload_raw: str | None = None
    payload_compressed: str | None = None

    @property
    def tokens_saved(self) -> int:
        return max(0, self.raw_input_tokens - self.compressed_input_tokens)

    @property
    def pct_saved(self) -> float:
        return 0.0 if not self.raw_input_tokens else 100.0 * self.tokens_saved / self.raw_input_tokens


def estimate_cost(cfg: Config, model: str | None, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float | None:
    price = cfg.price(model or "")
    if not price:
        return None
    uncached = max(0, input_tokens - cached_tokens)
    return (uncached * price["input"] + cached_tokens * price["cached_input"] + output_tokens * price["output"]) / 1_000_000


class Telemetry:
    def __init__(self, path: Path | None = None, cfg: Config | None = None):
        self.cfg = cfg or get_config()
        self.enabled = bool(self.cfg.get("telemetry.enabled", True))
        self.store_payloads = bool(self.cfg.get("telemetry.debug_store_payloads", False))
        self.path = Path(path) if path else self.cfg.telemetry_path()
        if self.enabled:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as con:
                con.executescript(SCHEMA)
            self.prune()

    def prune(self, retention_days: int | None = None) -> int:
        """Delete rows older than telemetry.retention_days (default 90; 0 or null keeps everything)."""
        days = retention_days if retention_days is not None else self.cfg.get("telemetry.retention_days", 90)
        if not self.enabled or not days:
            return 0
        cutoff = (datetime.now(UTC) - timedelta(days=int(days))).isoformat(timespec="seconds")
        with self._connect() as con:
            return con.execute("DELETE FROM requests WHERE timestamp < ?", (cutoff,)).rowcount

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=5)
        con.row_factory = sqlite3.Row
        return con

    def log(self, rec: RequestRecord) -> str | None:
        if not self.enabled:
            return None
        rid = uuid.uuid4().hex
        cost_raw = estimate_cost(self.cfg, rec.model, rec.raw_input_tokens, rec.output_tokens)
        cost_actual = estimate_cost(self.cfg, rec.model, rec.compressed_input_tokens, rec.output_tokens, rec.cached_tokens)
        with self._connect() as con:
            con.execute(
                """INSERT INTO requests (id, timestamp, mode, provider, model, preset, raw_input_tokens,
                compressed_input_tokens, output_tokens, cached_tokens, tokens_saved, pct_saved, compression_ms,
                upstream_ms, est_cost_raw_usd, est_cost_actual_usd, guardrail_triggered, content_types_json,
                events_json, payload_raw, payload_compressed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid, datetime.now(UTC).isoformat(timespec="seconds"), rec.mode, rec.provider, rec.model,
                    rec.preset, rec.raw_input_tokens, rec.compressed_input_tokens, rec.output_tokens, rec.cached_tokens,
                    rec.tokens_saved, round(rec.pct_saved, 2), round(rec.compression_ms, 2), round(rec.upstream_ms, 2),
                    cost_raw, cost_actual, int(rec.guardrail_triggered), json.dumps(rec.content_types or []),
                    json.dumps(rec.events or []),
                    rec.payload_raw if self.store_payloads else None,
                    rec.payload_compressed if self.store_payloads else None,
                ),
            )
        return rid

    # ------------------------------------------------------------------ analytics
    # Benchmark runs are logged with mode="bench" and left out of your real savings
    # unless you ask for them.
    @staticmethod
    def _mode_filter(include_bench: bool) -> str:
        return "" if include_bench else "mode != 'bench'"

    def _where(self, include_bench: bool, extra: str = "") -> str:
        parts = [p for p in (self._mode_filter(include_bench), extra) if p]
        return ("WHERE " + " AND ".join(parts)) if parts else ""

    def _summary(self, where: str = "", params: tuple = ()) -> dict[str, Any]:
        with self._connect() as con:
            row = con.execute(
                f"""SELECT COUNT(*) n, COALESCE(SUM(raw_input_tokens),0) raw, COALESCE(SUM(compressed_input_tokens),0) comp,
                COALESCE(SUM(tokens_saved),0) saved, COALESCE(SUM(cached_tokens),0) cached,
                COALESCE(SUM(guardrail_triggered),0) fallbacks, SUM(est_cost_raw_usd) cost_raw,
                SUM(est_cost_actual_usd) cost_actual, COALESCE(AVG(compression_ms),0) avg_ms
                FROM requests {where}""",
                params,
            ).fetchone()
        d = dict(row)
        d["pct_saved"] = round(100.0 * d["saved"] / d["raw"], 2) if d["raw"] else 0.0
        d["usd_saved"] = (
            round(d["cost_raw"] - d["cost_actual"], 6) if d["cost_raw"] is not None and d["cost_actual"] is not None else None
        )
        quota = self.cfg.get("quota.five_hour_tokens")
        d["five_hour_windows_saved"] = round(d["saved"] / float(quota), 3) if quota else None
        d["avg_ms"] = round(d["avg_ms"], 2)
        return d

    def gain(self, include_bench: bool = False) -> dict[str, Any]:
        today = datetime.now(UTC).date().isoformat()
        return {
            "total": self._summary(self._where(include_bench)),
            "today": self._summary(self._where(include_bench, "timestamp >= ?"), (today,)),
        }

    def daily(self, days: int = 30, include_bench: bool = False) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                f"""SELECT substr(timestamp,1,10) day, COUNT(*) n, SUM(raw_input_tokens) raw,
                SUM(compressed_input_tokens) comp, SUM(tokens_saved) saved, SUM(cached_tokens) cached,
                SUM(guardrail_triggered) fallbacks
                FROM requests {self._where(include_bench)} GROUP BY day ORDER BY day DESC LIMIT ?""",
                (days,),
            ).fetchall()
        return [dict(r) | {"pct_saved": round(100.0 * r["saved"] / r["raw"], 2) if r["raw"] else 0.0} for r in rows]

    def by_type(self, include_bench: bool = False) -> list[dict[str, Any]]:
        totals: dict[str, dict[str, int]] = {}
        with self._connect() as con:
            query = f"SELECT content_types_json, raw_input_tokens, tokens_saved FROM requests {self._where(include_bench)}"
            for r in con.execute(query):
                types = json.loads(r["content_types_json"] or "[]") or ["unknown"]
                share = 1 / len(types)
                for t in types:
                    agg = totals.setdefault(t, {"n": 0, "raw": 0, "saved": 0})
                    agg["n"] += 1
                    agg["raw"] += int(r["raw_input_tokens"] * share)
                    agg["saved"] += int(r["tokens_saved"] * share)
        return sorted(
            ({"type": t, **v, "pct_saved": round(100.0 * v["saved"] / v["raw"], 2) if v["raw"] else 0.0}
             for t, v in totals.items()),
            key=lambda x: -x["saved"],
        )


    def recent(self, limit: int = 25, include_bench: bool = False) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                f"""SELECT timestamp, mode, provider, model, preset, raw_input_tokens raw, compressed_input_tokens comp,
                tokens_saved saved, pct_saved, cached_tokens cached, compression_ms, guardrail_triggered fallback,
                content_types_json FROM requests {self._where(include_bench)} ORDER BY timestamp DESC, rowid DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["content_types"] = json.loads(d.pop("content_types_json") or "[]")
            d["fallback"] = bool(d["fallback"])
            out.append(d)
        return out

    def cache_stats(self, include_bench: bool = False) -> dict[str, Any]:
        """Provider-reported cached input tokens as a share of the input tokens sent (proxy traffic only)."""
        with self._connect() as con:
            row = con.execute(
                f"""SELECT COUNT(*) n, COALESCE(SUM(cached_tokens),0) cached, COALESCE(SUM(compressed_input_tokens),0) sent
                FROM requests {self._where(include_bench, "mode = 'proxy'")}"""
            ).fetchone()
        d = dict(row)
        d["hit_rate_pct"] = round(100.0 * d["cached"] / d["sent"], 2) if d["sent"] else None
        return d

    def export_json(self, include_bench: bool = False) -> dict[str, Any]:
        """Everything `tokensaver gain --format json` can show, in one document."""
        return {
            **self.gain(include_bench),
            "daily": self.daily(include_bench=include_bench),
            "by_type": self.by_type(include_bench),
        }


class CacheWatch:
    """Warn when cached tokens drop for a conversation whose prefix did not change."""

    def __init__(self) -> None:
        self._last: dict[str, tuple[int, float]] = {}

    def observe(self, prefix_hash: str, cached_tokens: int) -> str | None:
        prev = self._last.get(prefix_hash)
        self._last[prefix_hash] = (cached_tokens, time.time())
        if prev and prev[0] > 0 and cached_tokens < prev[0] * 0.5 and time.time() - prev[1] < 300:
            return f"cache_regression: cached tokens fell {prev[0]} -> {cached_tokens} with an unchanged prefix"
        return None


def log_pipeline_result(mode: str, r: Any, cfg: Config | None = None) -> str | None:
    """Log one compress/wrap result. Best effort: telemetry never breaks the caller."""
    tele = Telemetry(cfg=cfg)
    return tele.log(RequestRecord(
        mode=mode, preset=r.preset, raw_input_tokens=r.raw_tokens, compressed_input_tokens=r.compressed_tokens,
        compression_ms=r.compression_ms, guardrail_triggered=r.guardrail_triggered, content_types=[r.content_type],
        events=r.notes, payload_raw=r.original, payload_compressed=r.text,
    ))
