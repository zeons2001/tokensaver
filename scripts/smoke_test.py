"""Exercise an installed tokensaver from outside the source tree.

    python scripts/smoke_test.py <venv bin or Scripts folder>

Used by CI after `pip install dist/*.whl` into a fresh virtualenv.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "benchmarks" / "fixtures" / "01_pytest_traceback.txt"


def main(bin_dir: str) -> int:
    exe = ".exe" if os.name == "nt" else ""
    b = Path(bin_dir)
    tokensaver, hook, python = b / f"tokensaver{exe}", b / f"tokensaver-hook{exe}", b / f"python{exe}"
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, TOKENSAVER_HOME=home)
        cwd = home  # never import from the source tree

        def run(*args: str, stdin: str | None = None) -> str:
            proc = subprocess.run(list(args), input=stdin, capture_output=True, text=True, env=env, cwd=cwd,
                                  encoding="utf-8")
            if proc.returncode != 0:
                print(proc.stdout, proc.stderr, file=sys.stderr)
                raise SystemExit(f"failed: {' '.join(args)} (exit {proc.returncode})")
            return proc.stdout + proc.stderr

        assert "tokensaver" in run(str(tokensaver), "--version")
        assert "tokensaver" in run(str(python), "-m", "tokensaver", "--version")
        out = run(str(tokensaver), "compress", str(FIXTURE), "-p", "balanced")
        assert "src/auth/tokens.py:142" in out and "test_login_ok PASSED" not in out
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "pytest -q"}})
        rewritten = json.loads(run(str(hook), "claude-code", stdin=event))
        assert rewritten["hookSpecificOutput"]["updatedInput"]["command"].endswith("wrap -- pytest -q")
        assert "PreToolUse" in run(str(tokensaver), "install", "codex", "--hook", "--no-mcp", "--dry-run")
        html = run(str(python), "-c", "from tokensaver.dashboard import dashboard_html; print(len(dashboard_html()))")
        assert int(html.strip()) > 1000
        skill = run(str(python), "-c", "from tokensaver.installers import skill_text; print(skill_text()[:200])")
        assert "name: token-saver" in skill
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
