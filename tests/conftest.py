import pytest

from tokensaver import config as config_mod


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own ~/.tokensaver and the bundled default config."""
    monkeypatch.setenv("TOKENSAVER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("TOKENSAVER_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    config_mod.get_config.cache_clear()
    yield
    config_mod.get_config.cache_clear()


@pytest.fixture
def cfg():
    return config_mod.load_config()


def make_cfg(**overrides):
    """Default config with dotted-key overrides, e.g. make_cfg(**{"router.enabled": True})."""
    c = config_mod.load_config()
    for key, value in overrides.items():
        node = c.data
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return c
