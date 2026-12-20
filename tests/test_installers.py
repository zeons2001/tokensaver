import json
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tokensaver import installers
from tokensaver.cli import app

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "userhome"
    h.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(installers.shutil, "which", lambda name: None)  # no claude CLI, no tokensaver-hook on PATH
    return h


def settings(home):
    return json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))


def test_claude_install_adds_hook_and_skill_and_keeps_user_settings(home):
    path = home / ".claude" / "settings.json"
    path.parent.mkdir()
    original = {
        "model": "opus",
        "permissions": {"allow": ["Bash(pytest:*)", "Bash(npm run test:*)", "Read(*)", "Bash(ls:*)"]},
        "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "my-linter"}]}]},
    }
    path.write_text(json.dumps(original), encoding="utf-8")

    plan = installers.install_claude(project=False)
    s = settings(home)
    assert s["model"] == "opus"
    groups = s["hooks"]["PreToolUse"]
    assert groups[0] == original["hooks"]["PreToolUse"][0]  # user's own hook untouched
    ours = groups[-1]
    assert ours["matcher"] == "Bash" and "tokensaver.hooks claude-code" in ours["hooks"][0]["command"]
    allow = s["permissions"]["allow"]
    assert "Bash(tokensaver wrap -- pytest:*)" in allow and "Bash(tokensaver wrap -- npm run test:*)" in allow
    assert not any("ls" in r and "tokensaver" in r for r in allow)  # only noisy commands are mirrored
    assert (home / ".claude" / "skills" / "token-saver" / "SKILL.md").read_text(encoding="utf-8") == installers.skill_text()
    assert json.loads((home / ".claude" / "settings.json.tokensaver-bak").read_text(encoding="utf-8")) == original
    assert plan.changes

    again = installers.install_claude(project=False)  # idempotent
    assert again.changes == [] and settings(home) == s

    installers.uninstall_claude(project=False)
    assert settings(home) == original
    assert not (home / ".claude" / "skills" / "token-saver" / "SKILL.md").exists()


def test_claude_dry_run_writes_nothing(home):
    plan = installers.install_claude(project=False, dry_run=True)
    assert not (home / ".claude").exists()
    assert any("tokensaver.hooks" in c.diff() for c in plan.changes)


def test_claude_skill_you_edited_is_not_overwritten(home):
    skill = home / ".claude" / "skills" / "token-saver" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("my own version", encoding="utf-8")
    plan = installers.install_claude(project=False)
    assert skill.read_text(encoding="utf-8") == "my own version"
    assert any("skipped skill" in n for n in plan.notes)
    installers.uninstall_claude(project=False)
    assert skill.read_text(encoding="utf-8") == "my own version"


def test_claude_project_install_with_mcp(home, tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.chdir(proj)
    installers.install_claude(project=True, mcp=True)
    mcp = json.loads((proj / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["tokensaver"]["args"] == ["-m", "tokensaver", "mcp"]
    assert (proj / ".claude" / "settings.json").is_file()
    installers.uninstall_claude(project=True)
    assert json.loads((proj / ".mcp.json").read_text(encoding="utf-8")) == {"mcpServers": {}}


def test_invalid_settings_json_is_refused_not_overwritten(home):
    path = home / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text("{ broken", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        installers.install_claude(project=False)
    assert path.read_text(encoding="utf-8") == "{ broken"


def test_codex_install_mcp_block_is_valid_toml_and_reversible(home):
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir()
    original = 'model = "gpt-6.3-astra"\n\n[mcp_servers.docs]\ncommand = "npx"\nargs = ["docs-mcp"]\n'
    cfg.write_text(original, encoding="utf-8")

    installers.install_codex(project=False)
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["model"] == "gpt-6.3-astra" and "docs" in data["mcp_servers"]
    assert data["mcp_servers"]["tokensaver"]["args"] == ["-m", "tokensaver", "mcp"]
    assert not (home / ".codex" / "hooks.json").exists()  # hook is opt-in for Codex
    assert installers.install_codex(project=False).changes == []

    installers.uninstall_codex(project=False)
    assert cfg.read_text(encoding="utf-8") == original


def test_codex_hook_opt_in(home):
    plan = installers.install_codex(project=False, hook=True, mcp=False)
    hooks = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    entry = hooks["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "^Bash$" and "tokensaver.hooks codex" in entry["hooks"][0]["command"]
    assert any("/hooks" in n for n in plan.notes) and any("without Codex asking" in n for n in plan.notes)
    installers.uninstall_codex(project=False)
    assert not (home / ".codex" / "hooks.json").exists()


def test_codex_leaves_a_hand_written_server_alone(home):
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('[mcp_servers.tokensaver]\ncommand = "tokensaver"\nargs = ["mcp"]\n', encoding="utf-8")
    plan = installers.install_codex(project=False)
    assert plan.changes == [] and any("already has" in n for n in plan.notes)


def test_mirrored_rules():
    assert installers.mirrored_rules(["Bash(git diff:*)", "Bash(cargo test)", "Bash(rm:*)", "WebFetch(*)"]) == [
        "Bash(tokensaver wrap --preset safe -- git diff:*)", "Bash(tokensaver wrap -- cargo test)"]


def test_cli_install_dry_run_and_bad_agent(home):
    r = runner.invoke(app, ["install", "claude-code", "--dry-run"])
    assert r.exit_code == 0 and "tokensaver.hooks claude-code" in r.stdout
    assert not (home / ".claude").exists()
    assert runner.invoke(app, ["install", "vscode"]).exit_code != 0
    r = runner.invoke(app, ["install", "codex"])
    assert r.exit_code == 0 and (home / ".codex" / "config.toml").is_file()
    r = runner.invoke(app, ["uninstall", "codex"])
    assert r.exit_code == 0


def test_bundled_skill_matches_the_repo_copy():
    repo = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "token-saver" / "SKILL.md"
    # read_text on both sides: a Windows checkout may have turned LF into CRLF
    assert installers.skill_text() == repo.read_text(encoding="utf-8")
