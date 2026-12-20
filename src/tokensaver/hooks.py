"""PreToolUse hooks for Claude Code and Codex.

The hook sees a shell command the agent is about to run and, if it is a known noisy
command (test runners, builds, installs, git diff), rewrites it to go through
`tokensaver wrap`. Anything else, or anything with pipes, redirects or chaining, is
left alone.

This module is imported on every Bash call, so it only uses the standard library.
Run it as `python -m tokensaver.hooks claude-code` or `tokensaver-hook claude-code`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

# (prefix, preset). First match wins. Each prefix must be followed by a space or end of command.
NOISY_COMMANDS: list[tuple[str, str | None]] = [
    ("git diff", "safe"),  # keep git's 3 context lines; only generated files and lockfiles go
    ("python -m pytest", None), ("python3 -m pytest", None), ("py -m pytest", None),
    ("uv run pytest", None), ("poetry run pytest", None), ("pytest", None),
    ("python -m pip install", None), ("python3 -m pip install", None), ("py -m pip install", None),
    ("uv pip install", None), ("pip install", None), ("pip3 install", None), ("uv sync", None),
    ("npm test", None), ("npm run test", None), ("npm run build", None), ("npm run lint", None),
    ("npm ci", None), ("npm install", None), ("npm i", None),
    ("pnpm test", None), ("pnpm run test", None), ("pnpm build", None), ("pnpm run build", None), ("pnpm install", None),
    ("yarn test", None), ("yarn build", None), ("yarn install", None),
    ("npx jest", None), ("npx vitest", None), ("npx tsc", None), ("jest", None), ("vitest", None), ("tsc", None),
    ("cargo test", None), ("cargo build", None), ("cargo check", None), ("cargo clippy", None),
    ("go test", None), ("go build", None), ("go vet", None),
    ("mvn", None), ("./mvnw", None), ("gradle", None), ("./gradlew", None),
    ("dotnet test", None), ("dotnet build", None), ("make", None), ("docker build", None),
]

# Anything that changes what the shell does with output or runs more than one program.
_SHELL_SYNTAX = re.compile(r"[|;&<>`\n]|\$\(")
_WRAPPED = re.compile(r"^\s*(?:\S*[\\/])?(?:tokensaver|python\S*\s+-m\s+tokensaver)(?:\.exe)?\s")


def wrap_prefix() -> str:
    """`tokensaver wrap` if the script is on PATH, else the current interpreter with -m."""
    if shutil.which("tokensaver"):
        return "tokensaver wrap"
    return f'"{Path(sys.executable).as_posix()}" -m tokensaver wrap'


def match_noisy(command: str) -> tuple[str, str | None] | None:
    cmd = command.strip()
    if not cmd or _SHELL_SYNTAX.search(cmd) or _WRAPPED.match(cmd):
        return None
    for prefix, preset in NOISY_COMMANDS:
        if cmd == prefix or cmd.startswith(prefix + " "):
            return prefix, preset
    return None


def rewrite_command(command: str, prefix: str | None = None) -> str | None:
    """The wrapped command, or None when the command should run unchanged."""
    m = match_noisy(command)
    if not m:
        return None
    _, preset = m
    head = prefix or wrap_prefix()
    flag = f" --preset {preset}" if preset else ""
    return f"{head}{flag} -- {command.strip()}"


def _disabled() -> bool:
    return os.environ.get("TOKENSAVER_HOOK", "").lower() in ("0", "off", "false", "no")


def claude_code(event: dict, prefix: str | None = None) -> dict | None:
    """Claude Code PreToolUse. No permissionDecision is set, so the normal permission
    flow still runs, against the rewritten command."""
    if event.get("tool_name") != "Bash" or _disabled():
        return None
    tool_input = dict(event.get("tool_input") or {})
    command = tool_input.get("command")
    if not isinstance(command, str) or tool_input.get("run_in_background"):
        return None
    new = rewrite_command(command, prefix)
    if not new:
        return None
    tool_input["command"] = new
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": tool_input}}


def codex(event: dict, prefix: str | None = None) -> dict | None:
    """Codex PreToolUse. Codex only accepts updatedInput together with
    permissionDecision "allow", so a rewritten command skips Codex's approval prompt.
    That is why this hook is opt-in (`tokensaver install codex --hook`)."""
    if event.get("tool_name") != "Bash" or _disabled():
        return None
    tool_input = dict(event.get("tool_input") or {})
    command = tool_input.get("command")
    if not isinstance(command, str):
        return None
    new = rewrite_command(command, prefix)
    if not new:
        return None
    tool_input["command"] = new
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                   "updatedInput": tool_input}}


HANDLERS = {"claude-code": claude_code, "codex": codex}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in HANDLERS:
        print("usage: tokensaver-hook claude-code|codex  (reads the hook event JSON on stdin)", file=sys.stderr)
        return 0  # a broken hook must never block the agent
    try:
        event = json.loads(sys.stdin.read() or "{}")
        out = HANDLERS[args[0]](event)
    except Exception as exc:  # noqa: BLE001
        print(f"tokensaver hook: {exc}", file=sys.stderr)
        return 0
    if out:
        sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
