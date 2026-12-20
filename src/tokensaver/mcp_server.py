"""MCP server: lets Claude Code, Codex or any MCP client call tokensaver directly.

    tokensaver mcp            # stdio, which is what Claude Code and Codex expect

Tools:
    run_command    run a noisy command (tests, builds, installs, git diff), get compressed output + exit code
    compress_text  compress a log, diff, JSON payload or prompt you already have
    compress_file  same, for a file on disk (big logs, API dumps)
    token_savings  what tokensaver has saved so far

Needs the optional dependency: pip install "tokensaver[mcp]"
"""

from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .compressors import CONTENT_TYPES, PipelineResult, compress
from .config import Config, get_config
from .runner import run_and_compress
from .telemetry import Telemetry, log_pipeline_result

INSTRUCTIONS = """\
tokensaver cuts noise out of tool output before it reaches you, and keeps every fact
that matters: failing test names, assertion diffs, error messages, error codes,
file:line locations, every stack frame in the project, changed diff lines.

Prefer run_command over a plain shell for commands whose output is long and mostly
noise: test runs, builds, package installs, linters, git diff. It returns the exit
code and the compressed output. Use compress_file for large logs or JSON dumps instead
of reading them whole. Do not use either when you need output verbatim (printing a
file you are about to edit, generating a file).

If the output says "guardrail fallback", tokensaver could not compress it safely and
returned it unchanged on purpose."""

PRESETS = ("safe", "balanced", "aggressive", "off")
MAX_FILE_BYTES = 20_000_000


def _check(preset: str | None, content_type: str | None) -> None:
    if preset and preset not in PRESETS:
        raise ValueError(f"preset must be one of {', '.join(PRESETS)}")
    if content_type and content_type not in CONTENT_TYPES:
        raise ValueError(f"content_type must be one of {', '.join(CONTENT_TYPES)}")


def _footer(r: PipelineResult) -> str:
    tag = "; guardrail fallback, raw output kept" if r.guardrail_triggered else ""
    return (f"[tokensaver] {r.content_type}/{r.preset}: {r.raw_tokens:,} -> {r.compressed_tokens:,} tokens "
            f"(-{r.pct_saved:.0f}%){tag}")


def _log(mode: str, r: PipelineResult, cfg: Config) -> None:
    try:
        log_pipeline_result(mode, r, cfg)
    except Exception:  # noqa: BLE001  telemetry is best effort
        pass


def tool_compress_text(text: str, preset: str | None = None, content_type: str | None = None,
                       cfg: Config | None = None) -> str:
    cfg = cfg or get_config()
    _check(preset, content_type)
    r = compress(text, preset, content_type, config=cfg)
    _log("compress", r, cfg)
    return f"{r.text.rstrip()}\n\n{_footer(r)}"


def tool_compress_file(path: str, preset: str | None = None, content_type: str | None = None,
                       cfg: Config | None = None) -> str:
    cfg = cfg or get_config()
    _check(preset, content_type)
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"not a file: {p}")
    size = p.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"{p} is {size:,} bytes; the limit is {MAX_FILE_BYTES:,}")
    r = compress(p.read_bytes().decode("utf-8", errors="replace"), preset, content_type, config=cfg)
    _log("compress", r, cfg)
    return f"{r.text.rstrip()}\n\n{_footer(r)}"


def tool_run_command(command: str, cwd: str | None = None, preset: str | None = None,
                     timeout_s: float = 600, cfg: Config | None = None) -> str:
    cfg = cfg or get_config()
    _check(preset, None)
    try:
        run = run_and_compress(command, preset, cwd=cwd, timeout_s=timeout_s, config=cfg)
    except FileNotFoundError:
        return f"exit code: 127\ncommand not found: {command.split()[0] if command.split() else command}"
    _log("wrap", run.result, cfg)
    head = f"exit code: {run.returncode}" + (" (timed out)" if run.timed_out else "")
    return f"{head}\n{run.result.text.rstrip()}\n\n{_footer(run.result)}"


def tool_token_savings(include_bench: bool = False, cfg: Config | None = None) -> str:
    tele = Telemetry(cfg=cfg or get_config())
    if not tele.enabled:
        return "telemetry is disabled in tokensaver.yaml"
    return json.dumps(tele.gain(include_bench), indent=2)


def build_server(cfg: Config | None = None):  # noqa: ANN201  (MCPServer)
    try:
        from mcp.server.mcpserver import MCPServer
        from mcp.server.mcpserver.exceptions import ToolError
        from mcp.types import ToolAnnotations
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError('the MCP server needs the mcp package: pip install "tokensaver[mcp]"') from exc

    cfg = cfg or get_config()
    server = MCPServer("tokensaver", version=__version__, instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    def guarded(fn, *args):  # noqa: ANN001, ANN202
        try:
            return fn(*args)
        except (ValueError, OSError) as exc:  # bad arguments: tell the model, don't crash
            raise ToolError(str(exc)) from exc

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True))
    def run_command(command: str, cwd: str | None = None, preset: str | None = None, timeout_s: float = 600) -> str:
        """Run a shell-free command such as `pytest -q`, `npm test`, `cargo build` or `git diff` and
        return its exit code and compressed output (stdout and stderr together). No pipes or
        redirects: the command runs directly, not through a shell. preset: safe | balanced |
        aggressive | off (default from tokensaver.yaml)."""
        return guarded(tool_run_command, command, cwd, preset, timeout_s, cfg)

    @server.tool(annotations=read_only)
    def compress_text(text: str, preset: str | None = None, content_type: str | None = None) -> str:
        """Compress a log, test output, git diff, JSON payload or prompt. content_type skips
        auto-detection: pytest, jest, traceback, build_log, git_diff, git_status, json, text."""
        return guarded(tool_compress_text, text, preset, content_type, cfg)

    @server.tool(annotations=read_only)
    def compress_file(path: str, preset: str | None = None, content_type: str | None = None) -> str:
        """Read a file (large log, API dump, diff) and return it compressed, instead of reading it whole."""
        return guarded(tool_compress_file, path, preset, content_type, cfg)

    @server.tool(annotations=read_only)
    def token_savings(include_bench: bool = False) -> str:
        """Tokens and dollars tokensaver has saved so far (today and total), as JSON."""
        return tool_token_savings(include_bench, cfg)

    return server


def run_stdio() -> None:  # pragma: no cover
    build_server().run("stdio")
