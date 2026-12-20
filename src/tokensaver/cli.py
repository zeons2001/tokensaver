"""tokensaver command line.

    tokensaver compress [FILE]          compress a file or stdin, print the result
    tokensaver wrap -- <command...>     run a command, print its compressed output, keep its exit code
    tokensaver proxy                    start the local OpenAI-compatible proxy
    tokensaver gain                     how much you've saved (--daily, --by-type, --format json)
    tokensaver bench                    run the offline benchmark (add --live for API calls)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .compressors import CONTENT_TYPES, compress as run_compress
from .config import get_config
from .telemetry import RequestRecord, Telemetry

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Cut LLM token usage without losing the facts that matter.")
err = Console(stderr=True)


def _utf8_stdio() -> None:
    # Windows consoles default to a legacy code page; never crash on a stray emoji in a log.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _check_preset(preset: Optional[str]) -> Optional[str]:
    if preset and preset.lower() not in ("safe", "balanced", "aggressive", "off"):
        raise typer.BadParameter("preset must be safe, balanced, aggressive or off")
    return preset


def _check_type(ctype: Optional[str]) -> Optional[str]:
    if ctype and ctype not in CONTENT_TYPES:
        raise typer.BadParameter(f"type must be one of: {', '.join(CONTENT_TYPES)}")
    return ctype


def _log(mode: str, r) -> None:  # noqa: ANN001
    try:
        Telemetry().log(RequestRecord(
            mode=mode, preset=r.preset, raw_input_tokens=r.raw_tokens, compressed_input_tokens=r.compressed_tokens,
            compression_ms=r.compression_ms, guardrail_triggered=r.guardrail_triggered, content_types=[r.content_type],
            events=r.notes, payload_raw=r.original, payload_compressed=r.text,
        ))
    except Exception as exc:  # telemetry is best effort
        err.print(f"[dim]tokensaver: telemetry skipped ({exc})[/dim]")


def _stats_line(r) -> str:  # noqa: ANN001
    tag = " [guardrail fallback: raw output kept]" if r.guardrail_triggered else ""
    return (f"[tokensaver] {r.content_type}/{r.preset}: {r.raw_tokens:,} -> {r.compressed_tokens:,} tokens "
            f"(-{r.pct_saved:.0f}%) in {r.compression_ms:.0f} ms{tag}")


@app.callback(invoke_without_command=True)
def main(version: bool = typer.Option(False, "--version", help="Show version and exit.")) -> None:
    _utf8_stdio()
    if version:
        typer.echo(f"tokensaver {__version__}")
        raise typer.Exit()


@app.command()
def compress(
    file: Optional[Path] = typer.Argument(None, help="File to compress. Reads stdin when omitted or '-'."),
    preset: Optional[str] = typer.Option(None, "--preset", "-p", callback=_check_preset),
    content_type: Optional[str] = typer.Option(None, "--type", "-t", callback=_check_type, help="Skip auto-detection."),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Write here instead of stdout."),
    stats: bool = typer.Option(True, "--stats/--no-stats", help="Print a one-line summary to stderr."),
) -> None:
    """Compress a log, diff, JSON payload or prompt."""
    if file is None or str(file) == "-":
        data = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    else:
        data = file.read_bytes().decode("utf-8", errors="replace")
    r = run_compress(data, preset, content_type)
    if output:
        output.write_text(r.text, encoding="utf-8", newline="")
    else:
        sys.stdout.write(r.text if r.text.endswith("\n") else r.text + "\n")
        sys.stdout.flush()
    if stats:
        err.print(_stats_line(r), highlight=False, markup=False)
    _log("compress", r)


def _resolve_command(cmd: List[str]) -> List[str]:
    exe = shutil.which(cmd[0])
    if os.name == "nt":
        # npm, yarn, pnpm, npx... are .cmd shims on Windows and need cmd.exe to run.
        if exe and exe.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", exe, *cmd[1:]]
        if not exe:
            return ["cmd", "/c", subprocess.list2cmdline(cmd)]
    return [exe, *cmd[1:]] if exe else cmd


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def wrap(
    ctx: typer.Context,
    preset: Optional[str] = typer.Option(None, "--preset", "-p", callback=_check_preset),
    content_type: Optional[str] = typer.Option(None, "--type", "-t", callback=_check_type),
    stats: bool = typer.Option(True, "--stats/--no-stats"),
) -> None:
    """Run a command and print its output compressed. Example: tokensaver wrap -- pytest -q"""
    cmd = list(ctx.args)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise typer.BadParameter("nothing to run. Usage: tokensaver wrap -- <command> [args...]")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.run(_resolve_command(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    except FileNotFoundError:
        err.print(f"tokensaver: command not found: {cmd[0]}", markup=False)
        raise typer.Exit(127)
    data = proc.stdout.decode("utf-8", errors="replace")
    r = run_compress(data, preset, content_type)
    sys.stdout.write(r.text if r.text.endswith("\n") or not r.text else r.text + "\n")
    sys.stdout.flush()
    if stats:
        err.print(_stats_line(r) + f" | exit code {proc.returncode}", highlight=False, markup=False)
    _log("wrap", r)
    raise typer.Exit(proc.returncode)


@app.command()
def proxy(
    host: Optional[str] = typer.Option(None, help="Default from tokensaver.yaml (127.0.0.1)."),
    port: Optional[int] = typer.Option(None, help="Default from tokensaver.yaml (8787)."),
) -> None:
    """Start the local OpenAI-compatible proxy."""
    from .proxy import run

    cfg = get_config()
    h, p = host or cfg.get("proxy.host"), port or cfg.get("proxy.port")
    err.print(f"tokensaver proxy on http://{h}:{p}/v1  (preset: {cfg.default_preset})", markup=False)
    run(h, p)


@app.command()
def gain(
    daily: bool = typer.Option(False, "--daily", help="Per-day breakdown."),
    by_type: bool = typer.Option(False, "--by-type", help="Breakdown by content type."),
    fmt: str = typer.Option("table", "--format", "-f", help="table or json"),
    include_bench: bool = typer.Option(False, "--include-bench", help="Count benchmark runs too."),
) -> None:
    """Show tokens (and dollars, if pricing is configured) saved so far."""
    tele = Telemetry()
    if not tele.enabled:
        err.print("telemetry is disabled in tokensaver.yaml")
        raise typer.Exit(1)
    if daily:
        data: dict = {"daily": tele.daily(include_bench=include_bench)}
    elif by_type:
        data = {"by_type": tele.by_type(include_bench)}
    else:
        data = tele.gain(include_bench)
    if fmt == "json":
        typer.echo(json.dumps(data if (daily or by_type) else tele.export_json(include_bench), indent=2))
        return
    console = Console()
    if daily or by_type:
        rows = data["daily"] if daily else data["by_type"]
        key = "day" if daily else "type"
        t = Table(title="tokensaver gain " + ("by day" if daily else "by content type"))
        for col in (key, "requests", "raw tokens", "saved", "%"):
            t.add_column(col, justify="left" if col == key else "right")
        for r in rows:
            t.add_row(str(r[key]), str(r["n"]), f"{r['raw'] or 0:,}", f"{r['saved'] or 0:,}", f"{r['pct_saved']:.1f}")
        console.print(t)
        return
    t = Table(title="tokensaver gain")
    for col in ("", "requests", "raw tokens", "sent tokens", "saved", "%", "USD saved", "5h windows saved", "fallbacks"):
        t.add_column(col, justify="left" if not col else "right")
    for label in ("today", "total"):
        d = data[label]
        usd = f"{d['usd_saved']:.4f}" if d["usd_saved"] is not None else "n/a (set pricing)"
        win = f"{d['five_hour_windows_saved']}" if d["five_hour_windows_saved"] is not None else "n/a (set quota)"
        t.add_row(label, str(d["n"]), f"{d['raw']:,}", f"{d['comp']:,}", f"{d['saved']:,}", f"{d['pct_saved']:.1f}", usd, win, str(d["fallbacks"]))
    console.print(t)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def bench(
    ctx: typer.Context,
    bench_dir: Path = typer.Option(Path("benchmarks"), help="Folder that holds compare_providers.py."),
) -> None:
    """Run the before/after benchmark. Options are passed to benchmarks/compare_providers.py:

    --live  --providers openai,gemini,openrouter  --presets safe,balanced,aggressive  --judge
    """
    script = bench_dir / "compare_providers.py"
    if not script.is_file():
        err.print(f"{script} not found. Run this from the repo root or pass --bench-dir.", markup=False)
        raise typer.Exit(2)
    sys.path.insert(0, str(bench_dir.resolve()))
    import importlib

    mod = importlib.import_module("compare_providers")
    raise typer.Exit(mod.main(list(ctx.args)))


if __name__ == "__main__":  # pragma: no cover
    app()
