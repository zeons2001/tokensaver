"""Run a command and compress what it prints. Shared by `tokensaver wrap` and the MCP server."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass

from .compressors import PipelineResult, compress
from .config import Config


@dataclass
class RunResult:
    returncode: int
    result: PipelineResult
    timed_out: bool = False


def resolve_command(cmd: list[str]) -> list[str]:
    exe = shutil.which(cmd[0])
    if os.name == "nt":
        # npm, yarn, pnpm, npx... are .cmd shims on Windows and need cmd.exe to run.
        if exe and exe.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", exe, *cmd[1:]]
        if not exe:
            return ["cmd", "/c", subprocess.list2cmdline(cmd)]
    return [exe, *cmd[1:]] if exe else cmd


def split_command(command: str | list[str], windows: bool | None = None) -> list[str]:
    if isinstance(command, list):
        return [str(c) for c in command]
    if not (os.name == "nt" if windows is None else windows):
        return shlex.split(command)
    # Windows: keep backslashes in paths (posix=False), then drop the quotes around each argument
    # the way CreateProcess would, so `pytest -k "a and b"` passes `a and b`.
    out = []
    for tok in shlex.split(command, posix=False):
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
            tok = tok[1:-1]
        out.append(tok)
    return out


def run_and_compress(
    command: str | list[str],
    preset: str | None = None,
    content_type: str | None = None,
    cwd: str | None = None,
    timeout_s: float | None = None,
    config: Config | None = None,
) -> RunResult:
    """Run without a shell, capture stdout+stderr together, compress the result.

    Raises FileNotFoundError when the program doesn't exist.
    """
    cmd = split_command(command)
    if not cmd:
        raise ValueError("empty command")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    timed_out = False
    via_cmd = os.name == "nt" and shutil.which(cmd[0]) is None  # builtins like `dir` go through cmd.exe
    try:
        proc = subprocess.run(resolve_command(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=env, cwd=cwd, timeout=timeout_s)
        out, code = proc.stdout, proc.returncode
        if via_cmd and code != 0 and (code == 9009 or b"is not recognized as an internal or external command" in out):
            raise FileNotFoundError(cmd[0])  # cmd.exe's way of saying the program doesn't exist
    except subprocess.TimeoutExpired as exc:
        out, code, timed_out = exc.stdout or b"", 124, True
    data = out.decode("utf-8", errors="replace")
    if timed_out:
        data += f"\n[tokensaver: command timed out after {timeout_s:g}s and was stopped]\n"
    return RunResult(code, compress(data, preset, content_type, config=config), timed_out)
