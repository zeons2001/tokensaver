import json
import subprocess
import sys

import pytest

from tokensaver.hooks import claude_code, codex, main, match_noisy, rewrite_command

P = "tokensaver wrap"


@pytest.mark.parametrize("cmd,expected", [
    ("pytest -q", "tokensaver wrap -- pytest -q"),
    ("pytest", "tokensaver wrap -- pytest"),
    ("python -m pytest tests/test_auth.py -k 'refresh and not slow'",
     "tokensaver wrap -- python -m pytest tests/test_auth.py -k 'refresh and not slow'"),
    ("npm test", "tokensaver wrap -- npm test"),
    ("cargo build --release", "tokensaver wrap -- cargo build --release"),
    ("git diff HEAD~1", "tokensaver wrap --preset safe -- git diff HEAD~1"),
    ("  go test ./...  ", "tokensaver wrap -- go test ./..."),
])
def test_rewrites_noisy_commands(cmd, expected):
    assert rewrite_command(cmd, prefix=P) == expected


@pytest.mark.parametrize("cmd", [
    "pytest -q | tail -20",          # pipe: the agent already narrowed the output
    "npm test && npm run build",     # chaining
    "pytest > out.txt",              # redirect
    "echo $(pytest)",
    "cat src/app.py",                # not noisy
    "npm init",                      # "npm i" must not match "npm init"
    "pytester --help",               # prefix must end at a word boundary
    "tokensaver wrap -- pytest",     # already wrapped
    "C:/venv/Scripts/python.exe -m tokensaver wrap -- pytest",
    "git diff --stat; rm -rf x",
    "",
])
def test_leaves_other_commands_alone(cmd):
    assert rewrite_command(cmd, prefix=P) is None


def test_claude_code_output_keeps_other_fields_and_sets_no_permission_decision():
    event = {"tool_name": "Bash", "tool_input": {"command": "pytest -q", "description": "Run tests", "timeout": 120000}}
    out = claude_code(event, prefix=P)
    spec = out["hookSpecificOutput"]
    assert spec["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in spec  # normal permission flow still applies
    assert spec["updatedInput"] == {"command": "tokensaver wrap -- pytest -q", "description": "Run tests", "timeout": 120000}


def test_claude_code_skips_background_other_tools_and_kill_switch(monkeypatch):
    assert claude_code({"tool_name": "Bash", "tool_input": {"command": "pytest", "run_in_background": True}}, P) is None
    assert claude_code({"tool_name": "Read", "tool_input": {"file_path": "x"}}, P) is None
    monkeypatch.setenv("TOKENSAVER_HOOK", "off")
    assert claude_code({"tool_name": "Bash", "tool_input": {"command": "pytest"}}, P) is None


def test_codex_output_uses_allow_with_updated_input():
    out = codex({"tool_name": "Bash", "tool_input": {"command": "cargo test"}}, prefix=P)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert out["hookSpecificOutput"]["updatedInput"]["command"] == "tokensaver wrap -- cargo test"
    assert codex({"tool_name": "Bash", "tool_input": {"command": "ls -la"}}, prefix=P) is None


def test_main_never_fails_the_agent(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("not json"))
    assert main(["claude-code"]) == 0
    assert main(["nonsense"]) == 0
    assert match_noisy("make test") == ("make", None)


def test_hook_as_a_real_subprocess():
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "pytest -x"}})
    proc = subprocess.run([sys.executable, "-m", "tokensaver.hooks", "claude-code"], input=event,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0
    cmd = json.loads(proc.stdout)["hookSpecificOutput"]["updatedInput"]["command"]
    assert cmd.endswith("wrap -- pytest -x")
    quiet = subprocess.run([sys.executable, "-m", "tokensaver.hooks", "claude-code"],
                           input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
                           capture_output=True, text=True, timeout=30)
    assert quiet.returncode == 0 and quiet.stdout == ""


def test_split_command_handles_quotes_on_both_platforms():
    from tokensaver import runner

    assert runner.split_command('pytest -k "a and b" -q', windows=False) == ["pytest", "-k", "a and b", "-q"]
    assert runner.split_command(r'"C:\Program Files\Python\python.exe" -m pytest -k "a and b"', windows=True) == [
        r"C:\Program Files\Python\python.exe", "-m", "pytest", "-k", "a and b"]
