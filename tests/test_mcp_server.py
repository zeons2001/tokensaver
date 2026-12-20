import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.client.client import Client  # noqa: E402

from tokensaver.mcp_server import build_server  # noqa: E402
from tokensaver.telemetry import Telemetry  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "01_pytest_traceback.txt"


async def test_lists_tools_with_annotations(cfg):
    async with Client(build_server(cfg)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {"run_command", "compress_text", "compress_file", "token_savings"}
        assert tools["compress_text"].annotations.read_only_hint is True
        assert tools["run_command"].annotations.read_only_hint is False
        assert "run_command" in (client.instructions or "")


async def test_compress_file_and_text_keep_the_facts(cfg):
    async with Client(build_server(cfg)) as client:
        r = await client.call_tool("compress_file", {"path": str(FIXTURE), "preset": "balanced"})
        text = r.content[0].text
        assert not r.is_error
        assert "src/auth/tokens.py:142" in text and "test_login_ok PASSED" not in text
        assert "[tokensaver] pytest/balanced:" in text
        r = await client.call_tool("compress_text", {"text": FIXTURE.read_bytes().decode(), "content_type": "pytest"})
        assert "KeyError" in r.content[0].text
    assert Telemetry(cfg=cfg).gain()["total"]["n"] == 2


async def test_run_command_returns_exit_code_and_compressed_output(cfg, tmp_path):
    script = tmp_path / "noisy.py"
    script.write_text(
        "for i in range(80): print(f'Collecting package{i}==1.0.{i}')\n"
        "print('ERROR: Could not build wheels for lxml')\n"
        "raise SystemExit(3)\n", encoding="utf-8")
    async with Client(build_server(cfg)) as client:
        r = await client.call_tool("run_command", {"command": f'"{sys.executable}" {script.name}',
                                                   "cwd": str(tmp_path)})
        text = r.content[0].text
    assert text.startswith("exit code: 3")
    assert "Could not build wheels for lxml" in text
    assert text.count("Collecting package") < 20


async def test_bad_arguments_come_back_as_tool_errors(cfg):
    async with Client(build_server(cfg)) as client:
        r = await client.call_tool("compress_text", {"text": "hello", "preset": "extreme"})
        assert r.is_error and "preset must be one of" in r.content[0].text
        r = await client.call_tool("compress_file", {"path": "does/not/exist.log"})
        assert r.is_error and "not a file" in r.content[0].text
        r = await client.call_tool("run_command", {"command": "surely-not-a-real-program --flag"})
        assert r.content[0].text.startswith("exit code: 127")


async def test_token_savings(cfg):
    async with Client(build_server(cfg)) as client:
        r = await client.call_tool("token_savings", {})
        assert '"total"' in r.content[0].text
