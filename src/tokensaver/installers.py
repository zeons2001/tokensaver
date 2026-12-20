"""`tokensaver install` / `tokensaver uninstall` for Claude Code and Codex.

Every change is:
- additive and idempotent (running install twice changes nothing the second time),
- backed up (<file>.tokensaver-bak, written once before the first change),
- recorded in ~/.tokensaver/installed.json so uninstall removes exactly what install added,
- previewable with --dry-run (prints a diff, writes nothing).

Nothing here grants new permissions. Claude Code permission rules you already have for
a noisy command (say `Bash(pytest:*)`) are mirrored for its wrapped form, so a command
you had allowed stays allowed after the hook rewrites it.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .config import home_dir
from .hooks import NOISY_COMMANDS

MARK = "tokensaver"
TOML_BEGIN = "# >>> tokensaver (managed by `tokensaver install codex`, remove with `tokensaver uninstall codex`)"
TOML_END = "# <<< tokensaver"


# --------------------------------------------------------------------- plumbing

@dataclass
class Change:
    path: Path
    before: str | None
    after: str | None  # None means delete the file

    def diff(self) -> str:
        a = (self.before or "").splitlines(keepends=True)
        b = (self.after or "").splitlines(keepends=True)
        return "".join(difflib.unified_diff(a, b, f"{self.path} (before)", f"{self.path} (after)"))


@dataclass
class Plan:
    target: str
    changes: list[Change] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    state: dict = field(default_factory=dict)  # what to remember for uninstall

    def stage(self, path: Path, after: str | None) -> None:
        before = path.read_text(encoding="utf-8") if path.is_file() else None
        for c in self.changes:  # several steps may touch the same file
            if c.path == path:
                c.after = after
                return
        if before != after:
            self.changes.append(Change(path, before, after))

    def current(self, path: Path) -> str | None:
        for c in self.changes:
            if c.path == path:
                return c.after
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def apply(self) -> None:
        for c in self.changes:
            if c.before == c.after:
                continue
            c.path.parent.mkdir(parents=True, exist_ok=True)
            bak = c.path.with_name(c.path.name + ".tokensaver-bak")
            if c.before is not None and not bak.exists():
                bak.write_text(c.before, encoding="utf-8")
            if c.after is None:
                c.path.unlink(missing_ok=True)
            else:
                c.path.write_text(c.after, encoding="utf-8", newline="\n")


def _python() -> str:
    return Path(sys.executable).as_posix()


def hook_command(agent: str) -> str:
    """Command line for the hook. Must work in Git Bash and in PowerShell."""
    if shutil.which("tokensaver-hook"):
        return f"tokensaver-hook {agent}"
    py = _python()
    if " " not in py:
        return f"{py} -m tokensaver.hooks {agent}"
    return f'"{py}" -m tokensaver.hooks {agent}'  # works in bash; PowerShell users should put the venv on PATH


def _is_ours(cmd: str) -> bool:
    return "tokensaver.hooks" in cmd or "tokensaver-hook" in cmd


def _load_json(text: str | None, path: Path) -> dict:
    if not text or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON ({exc}); fix or move it and run again") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be an object")
    return data


def _dump_json(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def state_path() -> Path:
    return home_dir() / "installed.json"


def load_state() -> dict:
    p = state_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(key: str, value: dict | None) -> None:
    data = load_state()
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(_dump_json(data), encoding="utf-8")


def skill_text() -> str:
    return resources.files("tokensaver").joinpath("data/token-saver-SKILL.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------- hooks.json style (Claude Code and Codex)

def _add_pre_tool_hook(data: dict, matcher: str, command: str, extra: dict | None = None) -> dict:
    hooks = data.setdefault("hooks", {})
    groups = [g for g in hooks.get("PreToolUse", []) if isinstance(g, dict)]
    for g in groups:  # drop an older tokensaver entry, keep everything else
        g["hooks"] = [h for h in g.get("hooks", []) if not _is_ours(str(h.get("command", "")))]
    groups = [g for g in groups if g.get("hooks")]
    groups.append({"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": 10, **(extra or {})}]})
    hooks["PreToolUse"] = groups
    return data


def _remove_pre_tool_hook(data: dict) -> dict:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or "PreToolUse" not in hooks:
        return data
    groups = []
    for g in hooks["PreToolUse"]:
        kept = [h for h in g.get("hooks", []) if not _is_ours(str(h.get("command", "")))]
        if kept:
            groups.append({**g, "hooks": kept})
    if groups:
        hooks["PreToolUse"] = groups
    else:
        hooks.pop("PreToolUse")
    if not hooks:
        data.pop("hooks")
    return data


# --------------------------------------------------------------------- Claude Code

_RULE = re.compile(r"^Bash\((?P<cmd>.+?)(?P<suffix>:\*|\*)?\)$")


def mirrored_rules(allow: list[str]) -> list[str]:
    """For every existing allow rule on a noisy command, the same rule for its wrapped form."""
    out: list[str] = []
    for rule in allow:
        m = _RULE.match(rule)
        if not m or m.group("cmd").startswith("tokensaver"):
            continue
        cmd, suffix = m.group("cmd").strip(), m.group("suffix") or ""
        for prefix, preset in NOISY_COMMANDS:
            if cmd == prefix or cmd.startswith(prefix + " "):
                flag = f" --preset {preset}" if preset else ""
                new = f"Bash(tokensaver wrap{flag} -- {cmd}{suffix})"
                if new not in allow and new not in out:
                    out.append(new)
                break
    return out


def claude_paths(project: bool) -> dict[str, Path]:
    base = Path.cwd() / ".claude" if project else Path.home() / ".claude"
    return {"settings": base / "settings.json", "skill": base / "skills" / "token-saver" / "SKILL.md",
            "mcp_json": Path.cwd() / ".mcp.json"}


def plan_claude_install(project: bool = False, hook: bool = True, skill: bool = True, mcp: bool = False,
                        force: bool = False) -> Plan:
    paths = claude_paths(project)
    plan = Plan("claude-code")
    state: dict = {"project": project, "cwd": str(Path.cwd()) if project else None, "added_rules": []}

    if hook:
        settings = _load_json(plan.current(paths["settings"]), paths["settings"])
        _add_pre_tool_hook(settings, "Bash", hook_command("claude-code"))
        perms = settings.get("permissions") if isinstance(settings.get("permissions"), dict) else None
        if perms and isinstance(perms.get("allow"), list):
            new_rules = mirrored_rules(perms["allow"])
            perms["allow"].extend(new_rules)
            state["added_rules"] = new_rules
            if new_rules:
                plan.notes.append(f"mirrored {len(new_rules)} existing allow rule(s) for wrapped commands")
        plan.stage(paths["settings"], _dump_json(settings))
        plan.notes.append(f"PreToolUse hook in {paths['settings']}: noisy Bash commands go through tokensaver wrap")
        if not shutil.which("tokensaver"):
            plan.notes.append("tokensaver is not on PATH, so wrapped commands will start with the full python path "
                              "and your mirrored permission rules won't match them. Add your venv's Scripts (or bin) "
                              "folder to PATH to fix that.")

    if skill:
        existing = plan.current(paths["skill"])
        if existing is None or existing == skill_text() or force:
            plan.stage(paths["skill"], skill_text())
            state["skill"] = str(paths["skill"])
            plan.notes.append(f"skill at {paths['skill']}")
        else:
            plan.notes.append(f"skipped skill: {paths['skill']} exists and differs (use --force to replace)")

    if mcp:
        server = {"command": _python(), "args": ["-m", "tokensaver", "mcp"]}
        if project:
            data = _load_json(plan.current(paths["mcp_json"]), paths["mcp_json"])
            data.setdefault("mcpServers", {})["tokensaver"] = server
            plan.stage(paths["mcp_json"], _dump_json(data))
            state["mcp_json"] = str(paths["mcp_json"])
            plan.notes.append(f"MCP server in {paths['mcp_json']}")
        else:
            state["mcp_user"] = True
            plan.notes.append("MCP server: claude mcp add --scope user tokensaver -- " + " ".join(
                [server["command"], *server["args"]]))
    plan.state = state
    return plan


def _claude_mcp_cli(args: list[str]) -> str:
    exe = shutil.which("claude")
    if not exe:
        return "claude CLI not found; run this yourself: claude " + subprocess.list2cmdline(args)
    cmd = [exe, *args]
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd", "/c", *cmd]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return (proc.stdout + proc.stderr).strip() or f"claude {' '.join(args[:2])}: exit {proc.returncode}"


def install_claude(dry_run: bool = False, **kwargs) -> Plan:  # noqa: ANN003
    plan = plan_claude_install(**kwargs)
    if dry_run:
        return plan
    key = "claude-code-project" if plan.state["project"] else "claude-code"
    prev = load_state().get(key, {})
    for k in ("skill", "mcp_json", "mcp_user"):  # keep what an earlier install added
        if k in prev and k not in plan.state:
            plan.state[k] = prev[k]
    plan.state["added_rules"] = list(dict.fromkeys(prev.get("added_rules", []) + plan.state["added_rules"]))
    plan.apply()
    if plan.state.get("mcp_user"):
        plan.notes.append(_claude_mcp_cli(["mcp", "add", "--scope", "user", "tokensaver", "--", _python(),
                                           "-m", "tokensaver", "mcp"]))
    save_state(key, plan.state)
    return plan


def plan_claude_uninstall(project: bool = False) -> Plan:
    paths = claude_paths(project)
    plan = Plan("claude-code")
    st = load_state().get("claude-code-project" if project else "claude-code", {})
    text = plan.current(paths["settings"])
    if text:
        settings = _remove_pre_tool_hook(_load_json(text, paths["settings"]))
        added = set(st.get("added_rules", []))
        perms = settings.get("permissions")
        if added and isinstance(perms, dict) and isinstance(perms.get("allow"), list):
            perms["allow"] = [r for r in perms["allow"] if r not in added]
        plan.stage(paths["settings"], _dump_json(settings))
    if plan.current(paths["skill"]) == skill_text():
        plan.stage(paths["skill"], None)
    if project and paths["mcp_json"].is_file():
        data = _load_json(plan.current(paths["mcp_json"]), paths["mcp_json"])
        if data.get("mcpServers", {}).pop("tokensaver", None) is not None:
            plan.stage(paths["mcp_json"], _dump_json(data))
    plan.state = st
    return plan


def uninstall_claude(project: bool = False, dry_run: bool = False) -> Plan:
    plan = plan_claude_uninstall(project)
    if dry_run:
        return plan
    plan.apply()
    if plan.state.get("mcp_user"):
        plan.notes.append(_claude_mcp_cli(["mcp", "remove", "--scope", "user", "tokensaver"]))
    save_state("claude-code-project" if project else "claude-code", None)
    return plan


# --------------------------------------------------------------------- Codex

def codex_paths(project: bool) -> dict[str, Path]:
    base = Path.cwd() / ".codex" if project else Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    return {"config": base / "config.toml", "hooks": base / "hooks.json"}


def _toml_str(s: str) -> str:
    return "'" + s + "'" if "'" not in s else json.dumps(s)


def _strip_block(text: str) -> str:
    pattern = re.compile(rf"\n?{re.escape(TOML_BEGIN)}\n.*?{re.escape(TOML_END)}\n?", re.S)
    return pattern.sub("\n", text).rstrip("\n") + ("\n" if text.strip() else "")


def plan_codex_install(project: bool = False, mcp: bool = True, hook: bool = False) -> Plan:
    paths = codex_paths(project)
    plan = Plan("codex")
    if mcp:
        text = _strip_block(plan.current(paths["config"]) or "")
        try:
            existing = tomllib.loads(text) if text.strip() else {}
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{paths['config']} is not valid TOML ({exc}); fix it and run again") from exc
        if "tokensaver" in (existing.get("mcp_servers") or {}):
            plan.notes.append(f"skipped MCP: {paths['config']} already has [mcp_servers.tokensaver] that you wrote yourself")
        else:
            block = "\n".join([TOML_BEGIN, "[mcp_servers.tokensaver]", f"command = {_toml_str(_python())}",
                               'args = ["-m", "tokensaver", "mcp"]', TOML_END])
            new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
            tomllib.loads(new)  # never write a config Codex can't read
            plan.stage(paths["config"], new)
            plan.notes.append(f"MCP server [mcp_servers.tokensaver] in {paths['config']}")
    if hook:
        data = _load_json(plan.current(paths["hooks"]), paths["hooks"])
        _add_pre_tool_hook(data, "^Bash$", hook_command("codex"), {"statusMessage": "tokensaver"})
        plan.stage(paths["hooks"], _dump_json(data))
        plan.notes.append(f"PreToolUse hook in {paths['hooks']}. Codex needs you to trust it: open /hooks in Codex.")
        plan.notes.append("Codex only accepts a rewritten command together with an allow decision, so wrapped "
                          "commands (tests, builds, installs, git diff) run without Codex asking first.")
    plan.state = {"project": project, "cwd": str(Path.cwd()) if project else None, "hook": hook, "mcp": mcp}
    return plan


def install_codex(dry_run: bool = False, **kwargs) -> Plan:  # noqa: ANN003
    plan = plan_codex_install(**kwargs)
    if not dry_run:
        plan.apply()
        save_state("codex-project" if plan.state["project"] else "codex", plan.state)
    return plan


def plan_codex_uninstall(project: bool = False) -> Plan:
    paths = codex_paths(project)
    plan = Plan("codex")
    text = plan.current(paths["config"])
    if text and TOML_BEGIN in text:
        plan.stage(paths["config"], _strip_block(text))
    htext = plan.current(paths["hooks"])
    if htext:
        data = _remove_pre_tool_hook(_load_json(htext, paths["hooks"]))
        plan.stage(paths["hooks"], _dump_json(data) if data else None)
    return plan


def uninstall_codex(project: bool = False, dry_run: bool = False) -> Plan:
    plan = plan_codex_uninstall(project)
    if not dry_run:
        plan.apply()
        save_state("codex-project" if project else "codex", None)
    return plan
