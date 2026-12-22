"""Config loading.

Order (later wins): bundled defaults -> ~/.tokensaver/config.yaml -> ./tokensaver.yaml
-> file named by TOKENSAVER_CONFIG. Every key is optional in user files.
"""

from __future__ import annotations

import copy
import fnmatch
import os
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

PRESET_NAMES = ("safe", "balanced", "aggressive")


@dataclass(frozen=True)
class Preset:
    name: str
    diff_context: int = 3
    json_keep_items: int = 5
    log_context: int = 3
    frame_source_context: int = -1
    prompt_normalize: bool = False
    prompt_aggressive: bool = False
    drop_diff_index_lines: bool = False


@dataclass(frozen=True)
class Provider:
    name: str
    kind: str
    base_url: str
    api_key_env: str | None
    stream_usage: bool = False

    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None


def is_loopback(host: str | None) -> bool:
    """True for addresses only this machine can reach (127.0.0.0/8, ::1, localhost)."""
    import ipaddress

    h = (host or "").strip().strip("[]").lower()
    if h in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def proxy_token(cfg: Config) -> str | None:
    """Shared secret clients must send as X-TokenSaver-Token, if one is configured."""
    return os.environ.get("TOKENSAVER_PROXY_TOKEN") or cfg.get("proxy.auth_token") or None


def home_dir() -> Path:
    return Path(os.environ.get("TOKENSAVER_HOME", Path.home() / ".tokensaver"))


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be a mapping")
    return data


class Config:
    def __init__(self, data: dict[str, Any]):
        self.data = data

    # -- generic access -------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    # -- typed helpers --------------------------------------------------
    @property
    def default_preset(self) -> str:
        return str(self.get("default_preset", "balanced"))

    def preset(self, name: str | None) -> Preset:
        name = (name or self.default_preset).lower()
        if name not in PRESET_NAMES:
            raise ValueError(f"unknown preset {name!r}, expected one of {PRESET_NAMES} or 'off'")
        raw = self.get(f"presets.{name}", {}) or {}
        fields = Preset.__dataclass_fields__
        return Preset(name=name, **{k: v for k, v in raw.items() if k in fields and k != "name"})

    def providers(self) -> dict[str, Provider]:
        out = {}
        for name, raw in (self.get("providers", {}) or {}).items():
            out[name] = Provider(
                name=name,
                kind=raw.get("kind", "openai"),
                base_url=str(raw["base_url"]).rstrip("/"),
                api_key_env=raw.get("api_key_env"),
                stream_usage=bool(raw.get("stream_usage", False)),
            )
        return out

    def provider_for_model(self, model: str) -> Provider:
        providers = self.providers()
        for route in self.get("routes", []) or []:
            if fnmatch.fnmatchcase(model or "", route["match"]):
                return providers[route["provider"]]
        return providers["openai"]

    def price(self, model: str) -> dict[str, float] | None:
        prices = self.get("pricing", {}) or {}
        entry = prices.get(model)
        if not entry or entry.get("input") is None:
            return None
        return {
            "input": float(entry["input"]),
            "output": float(entry.get("output") or 0.0),
            "cached_input": float(entry.get("cached_input") if entry.get("cached_input") is not None else entry["input"]),
        }

    def telemetry_path(self) -> Path:
        raw = str(self.get("telemetry.path", "~/.tokensaver/telemetry.db"))
        if os.environ.get("TOKENSAVER_HOME") and raw.startswith("~/.tokensaver"):
            return home_dir() / Path(raw).name
        return Path(os.path.expanduser(raw))


def default_data() -> dict:
    text = resources.files("tokensaver").joinpath("default_config.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def candidate_files() -> list[Path]:
    files = [home_dir() / "config.yaml", Path.cwd() / "tokensaver.yaml"]
    env = os.environ.get("TOKENSAVER_CONFIG")
    if env:
        files.append(Path(env))
    return files


def load_config(extra_file: str | os.PathLike | None = None) -> Config:
    data = default_data()
    files = candidate_files() + ([Path(extra_file)] if extra_file else [])
    for path in files:
        if path.is_file():
            data = _deep_merge(data, _read_yaml(path))
    return Config(data)


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()
