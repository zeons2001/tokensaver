"""Local dashboard: savings over time, by content type, cache hit rate, fallbacks, recent requests.

Served by the proxy at /dashboard, or on its own with `tokensaver dashboard`.
One static HTML page with no external requests; it polls /dashboard/data.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from importlib import resources
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from . import __version__
from .config import Config, get_config
from .telemetry import Telemetry


def dashboard_html() -> str:
    return resources.files("tokensaver").joinpath("data/dashboard.html").read_text(encoding="utf-8")


def _fill_days(rows: list[dict[str, Any]], days: int, today: date | None = None) -> list[dict[str, Any]]:
    """One entry per calendar day, oldest first, zeros where nothing was logged."""
    today = today or datetime.now(timezone.utc).date()
    by_day = {r["day"]: r for r in rows}
    out = []
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        r = by_day.get(d, {})
        out.append({"day": d, "n": r.get("n") or 0, "raw": r.get("raw") or 0, "comp": r.get("comp") or 0,
                    "saved": r.get("saved") or 0, "cached": r.get("cached") or 0, "fallbacks": r.get("fallbacks") or 0})
    return out


def dashboard_data(tele: Telemetry, days: int = 30, include_bench: bool = False) -> dict[str, Any]:
    if not tele.enabled:
        return {"enabled": False}
    return {
        "enabled": True,
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "days": days,
        "include_bench": include_bench,
        **tele.gain(include_bench),
        "daily": _fill_days(tele.daily(days=days, include_bench=include_bench), days),
        "by_type": tele.by_type(include_bench),
        "cache": tele.cache_stats(include_bench),
        "recent": tele.recent(25, include_bench),
    }


def add_dashboard_routes(app: FastAPI, tele: Telemetry) -> None:
    @app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard() -> HTMLResponse:
        return HTMLResponse(dashboard_html(), headers={"cache-control": "no-store"})

    @app.get("/dashboard/data")
    async def data(days: int = Query(30, ge=1, le=365), include_bench: bool = False) -> dict[str, Any]:
        return dashboard_data(tele, days, include_bench)


def create_dashboard_app(cfg: Config | None = None, telemetry: Telemetry | None = None) -> FastAPI:
    cfg = cfg or get_config()
    app = FastAPI(title="tokensaver dashboard", version=__version__)
    add_dashboard_routes(app, telemetry or Telemetry(cfg=cfg))

    @app.get("/", include_in_schema=False)
    async def root() -> HTMLResponse:
        return HTMLResponse('<meta http-equiv="refresh" content="0; url=/dashboard">')

    return app
