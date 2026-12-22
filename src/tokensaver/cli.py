"""tokensaver command line.

    tokensaver compress [FILE]          compress a file or stdin, print the result
    tokensaver wrap -- <command...>     run a command, print its compressed output, keep its exit code
    tokensaver proxy                    start the local OpenAI-compatible proxy
    tokensaver gain                     how much you've saved (--daily, --by-type, --format json)
    tokensaver bench                    run the offline benchmark (add --live for API calls)
    tokensaver mcp                      MCP server over stdio for Claude Code, Codex and other clients
    tokensaver dashboard                savings dashboard in your browser
    tokensaver install claude-code      hook + skill so Claude Code wraps noisy commands (also: codex)
    tokensaver uninstall claude-code    undo it
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .compressors import CONTENT_TYPES
from .compressors import compress as run_compress
from .config import get_config, is_loopback, proxy_token
from .runner import run_and_compress
from .telemetry import Telemetry, log_pipeline_result

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Cut LLM token usage without losing the facts that matter.")
err = Console(stderr=True)


def _utf8_stdio() -> None:
    # Windows consoles default to a legacy code page; never crash on a stray emoji in a log.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _check_preset(preset: str | None) -> str | None:
    if preset and preset.lower() not in ("safe", "balanced", "aggressive", "off"):
        raise typer.BadParameter("preset must be safe, balanced, aggressive or off")
    return preset


def _check_type(ctype: str | None) -> str | None:
    if ctype and ctype not in CONTENT_TYPES:
        raise typer.BadParameter(f"type must be one of: {', '.join(CONTENT_TYPES)}")
    return ctype


def _log(mode: str, r) -> None:  # noqa: ANN001
    try:
        log_pipeline_result(mode, r)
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
    file: Path | None = typer.Argument(None, help="File to compress. Reads stdin when omitted or '-'."),
    preset: str | None = typer.Option(None, "--preset", "-p", callback=_check_preset),
    content_type: str | None = typer.Option(None, "--type", "-t", callback=_check_type, help="Skip auto-detection."),
    output: Path | None = typer.Option(None, "--output", "-o", help="Write here instead of stdout."),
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


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def wrap(
    ctx: typer.Context,
    preset: str | None = typer.Option(None, "--preset", "-p", callback=_check_preset),
    content_type: str | None = typer.Option(None, "--type", "-t", callback=_check_type),
    stats: bool = typer.Option(True, "--stats/--no-stats"),
) -> None:
    """Run a command and print its output compressed. Example: tokensaver wrap -- pytest -q"""
    cmd = list(ctx.args)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise typer.BadParameter("nothing to run. Usage: tokensaver wrap -- <command> [args...]")
    try:
        run = run_and_compress(cmd, preset, content_type)
    except FileNotFoundError:
        err.print(f"tokensaver: command not found: {cmd[0]}", markup=False)
        raise typer.Exit(127) from None
    r = run.result
    sys.stdout.write(r.text if r.text.endswith("\n") or not r.text else r.text + "\n")
    sys.stdout.flush()
    if stats:
        err.print(_stats_line(r) + f" | exit code {run.returncode}", highlight=False, markup=False)
    _log("wrap", r)
    raise typer.Exit(run.returncode)


def _check_bind(host: str, allow_remote: bool, what: str) -> None:
    """Refuse to listen beyond this machine unless asked to, loudly."""
    if is_loopback(host):
        return
    if not allow_remote:
        err.print(f"tokensaver: refusing to start the {what} on {host}. Anyone who can reach that address could use it"
                  " (and, for the proxy, spend your API keys). Use 127.0.0.1, or pass --allow-remote if you really"
                  " mean it and have set TOKENSAVER_PROXY_TOKEN.", markup=False)
        raise typer.Exit(2)
    err.print(f"tokensaver: WARNING, the {what} is listening on {host}, not just this machine.", markup=False)


@app.command()
def proxy(
    host: str | None = typer.Option(None, help="Default from tokensaver.yaml (127.0.0.1)."),
    port: int | None = typer.Option(None, help="Default from tokensaver.yaml (8787)."),
    allow_remote: bool = typer.Option(False, "--allow-remote",
                                      help="Allow a non-loopback --host. Set TOKENSAVER_PROXY_TOKEN as well."),
) -> None:
    """Start the local OpenAI-compatible proxy."""
    from .proxy import run

    cfg = get_config()
    h, p = host or cfg.get("proxy.host"), port or cfg.get("proxy.port")
    _check_bind(str(h), allow_remote, "proxy")
    if not is_loopback(str(h)) and not proxy_token(cfg):
        err.print("tokensaver: WARNING, no TOKENSAVER_PROXY_TOKEN is set, so the proxy accepts requests from anyone"
                  " who can reach it.", markup=False)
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
        t.add_row(label, str(d["n"]), f"{d['raw']:,}", f"{d['comp']:,}", f"{d['saved']:,}", f"{d['pct_saved']:.1f}",
                  usd, win, str(d["fallbacks"]))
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


@app.command()
def mcp() -> None:
    """Run the MCP server over stdio (for Claude Code, Codex and other MCP clients)."""
    from .mcp_server import run_stdio

    try:
        run_stdio()
    except RuntimeError as exc:  # the optional mcp package isn't installed
        err.print(f"tokensaver: {exc}", markup=False)
        raise typer.Exit(1) from None


@app.command()
def dashboard(
    host: str = typer.Option("127.0.0.1", help="Address to listen on."),
    port: int = typer.Option(8788, help="Port (the proxy itself also serves /dashboard on its own port)."),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Open the page in your browser."),
    allow_remote: bool = typer.Option(False, "--allow-remote", help="Allow a non-loopback --host."),
) -> None:
    """Open the savings dashboard without starting the proxy."""
    _check_bind(host, allow_remote, "dashboard")
    import threading
    import webbrowser

    import uvicorn

    from .dashboard import create_dashboard_app

    url = f"http://{host}:{port}/dashboard"
    err.print(f"tokensaver dashboard on {url}  (Ctrl+C to stop)", markup=False)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_dashboard_app(), host=host, port=port, log_level="warning")


AGENTS = ("claude-code", "codex")


def _show_plan(plan, dry_run: bool, verb: str) -> None:  # noqa: ANN001
    if dry_run:
        for c in plan.changes:
            typer.echo(c.diff() or f"(no change) {c.path}")
        if not plan.changes:
            typer.echo("nothing to change")
    else:
        for c in plan.changes:
            err.print(f"{verb}: {c.path}" + ("  (removed)" if c.after is None else ""), markup=False)
        if not plan.changes:
            err.print("already up to date, nothing changed", markup=False)
    for note in plan.notes:
        err.print(f"  - {note}", markup=False)


@app.command()
def install(
    agent: str = typer.Argument(..., help="claude-code or codex"),
    project: bool = typer.Option(False, "--project",
                                 help="Write to ./.claude or ./.codex in this folder instead of your home folder."),
    hook: bool | None = typer.Option(None, "--hook/--no-hook",
                                     help="PreToolUse hook that wraps noisy commands. "
                                          "Default: on for claude-code, off for codex."),
    skill: bool = typer.Option(True, "--skill/--no-skill", help="claude-code only: install the token-saver skill."),
    mcp_server: bool | None = typer.Option(None, "--mcp/--no-mcp",
                                           help="Register the MCP server. Default: off for claude-code, on for codex."),
    force: bool = typer.Option(False, "--force", help="Replace a skill file you changed."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the diff, write nothing."),
) -> None:
    """Set up Claude Code or Codex to use tokensaver automatically."""
    from . import installers

    if agent not in AGENTS:
        raise typer.BadParameter(f"agent must be one of {', '.join(AGENTS)}")
    try:
        if agent == "claude-code":
            plan = installers.install_claude(dry_run=dry_run, project=project, hook=True if hook is None else hook,
                                             skill=skill, mcp=bool(mcp_server), force=force)
        else:
            plan = installers.install_codex(dry_run=dry_run, project=project, hook=bool(hook),
                                            mcp=True if mcp_server is None else mcp_server)
    except ValueError as exc:
        err.print(f"tokensaver: {exc}", markup=False)
        raise typer.Exit(2) from None
    _show_plan(plan, dry_run, "updated")
    if not dry_run and plan.changes:
        err.print("Backups of changed files are next to them as *.tokensaver-bak. Undo with: tokensaver uninstall " + agent,
                  markup=False)


@app.command()
def uninstall(
    agent: str = typer.Argument(..., help="claude-code or codex"),
    project: bool = typer.Option(False, "--project", help="Undo a --project install in this folder."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the diff, write nothing."),
) -> None:
    """Remove everything `tokensaver install` added. Your own settings are left alone."""
    from . import installers

    if agent not in AGENTS:
        raise typer.BadParameter(f"agent must be one of {', '.join(AGENTS)}")
    try:
        if agent == "claude-code":
            plan = installers.uninstall_claude(project=project, dry_run=dry_run)
        else:
            plan = installers.uninstall_codex(project=project, dry_run=dry_run)
    except ValueError as exc:
        err.print(f"tokensaver: {exc}", markup=False)
        raise typer.Exit(2) from None
    _show_plan(plan, dry_run, "updated")


if __name__ == "__main__":  # pragma: no cover
    app()
