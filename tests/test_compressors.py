import json
from pathlib import Path

import pytest

from tokensaver.compressors import compress, detect_content_type
from tokensaver.compressors.ansi import clean_terminal, finalize, strip_ansi
from tokensaver.compressors.git_diff import compress_git_diff, compress_git_status, is_generated
from tokensaver.compressors.json_payload import compress_json
from tokensaver.compressors.logs import compress_build_log, compress_jest, compress_pytest, fold_python_tracebacks
from tokensaver.compressors.prompt_text import compress_prompt
from tokensaver.config import load_config

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8")


def preset(name="balanced"):
    return load_config().preset(name)


# ----------------------------------------------------------------- ansi
def test_strip_ansi_and_spinners():
    raw = "\x1b[32mPASSED\x1b[0m\nDownloading |\rDownloading /\rDownloading done\n\x1b]0;title\x07ok"
    out = clean_terminal(raw).text
    assert out == "PASSED\nDownloading done\nok"
    assert strip_ansi("\x1b[1;31mE   KeyError\x1b[0m") == "E   KeyError"


def test_finalize_drops_banners_and_blank_runs_but_not_titled_rules():
    text = "a\n====================================\n\n\n\nb\n===== FAILURES =====\n"
    out = finalize(text).text
    assert "=====" * 4 not in out.replace("===== FAILURES =====", "")
    assert "===== FAILURES =====" in out
    assert "\n\n\n" not in out


# ----------------------------------------------------------------- pytest
def test_pytest_keeps_failures_and_folds_third_party():
    raw = clean_terminal(fixture("01_pytest_traceback.txt")).text
    out = compress_pytest(raw, preset()).text
    assert "tests/test_auth.py::test_token_refresh_expired" in out
    assert "tests/test_billing.py::test_prorated_refund_rounding" in out
    assert "src/auth/tokens.py:142: KeyError" in out
    assert "src/api/routes/auth.py:57: in refresh" in out  # user frame in the middle survives
    assert "E       KeyError: 'exp'" in out
    assert "assert Decimal('33.33') == Decimal('33.34')" in out
    assert "third-party frames folded" in out
    assert "httpx/_client.py:1145" not in out  # middle library frame folded
    assert "test_login_ok PASSED" not in out
    assert "[tokensaver: 40 passed, 2 failed; passing test lines omitted]" in out


@pytest.mark.parametrize("name", ["safe", "balanced", "aggressive"])
def test_pytest_fixture_never_falls_back(name):
    r = compress(fixture("01_pytest_traceback.txt"), name)
    assert not r.guardrail_triggered, r.notes
    assert r.pct_saved > 50


def test_python_traceback_keeps_first_last_and_user_frames():
    tb = "\n".join([
        "Traceback (most recent call last):",
        '  File "app/main.py", line 10, in <module>',
        "    run()",
        '  File "/venv/lib/python3.11/site-packages/click/core.py", line 1157, in __call__',
        "    return self.main(*args, **kwargs)",
        '  File "/venv/lib/python3.11/site-packages/click/core.py", line 1078, in main',
        "    rv = self.invoke(ctx)",
        '  File "app/service.py", line 42, in run',
        "    data = load()",
        '  File "/venv/lib/python3.11/site-packages/yaml/__init__.py", line 81, in load',
        "    return loader.get_single_data()",
        "yaml.scanner.ScannerError: mapping values are not allowed here",
    ])
    dropped: list[str] = []
    out = fold_python_tracebacks(tb, dropped)
    assert 'File "app/main.py", line 10' in out
    assert 'File "app/service.py", line 42' in out
    assert 'yaml/__init__.py", line 81' in out  # last frame kept even though it is third-party
    assert "click/core.py" not in out
    assert "2 third-party frames folded (click)" in out
    assert "ScannerError" in out


# ----------------------------------------------------------------- jest
def test_jest_drops_passing_and_folds_node_modules():
    log = "\n".join([
        "PASS src/utils/date.test.ts",
        "  ✓ formats ISO dates (3 ms)",
        "  ✓ parses offsets (1 ms)",
        "FAIL src/cart/total.test.ts",
        "  ● cart total › applies discount",
        "    expect(received).toBe(expected)",
        "    Expected: 90",
        "    Received: 100",
        "      at Object.<anonymous> (src/cart/total.test.ts:14:23)",
        "      at Promise.then.completed (node_modules/jest-circus/build/utils.js:298:28)",
        "      at new Promise (<anonymous>)",
        "      at callAsyncCircusFn (node_modules/jest-circus/build/utils.js:231:10)",
        "      at _runTest (node_modules/jest-circus/build/run.js:316:40)",
        "Tests: 1 failed, 2 passed, 3 total",
    ])
    out = compress_jest(log, preset()).text
    assert "formats ISO dates" not in out
    assert "Expected: 90" in out and "Received: 100" in out
    assert "src/cart/total.test.ts:14:23" in out
    assert "node_modules/jest-circus/build/run.js:316:40" in out  # last frame kept
    assert "utils.js:298" not in out
    assert "Tests: 1 failed, 2 passed, 3 total" in out


# ----------------------------------------------------------------- build logs
def test_build_log_keeps_errors_with_context():
    lines = [f"Collecting dep{i}==1.{i}" for i in range(40)]
    lines += ["  error: subprocess-exited-with-error", "  × Building wheel for lxml (pyproject.toml) did not run successfully."]
    lines += [f"Downloading dep{i}.whl (12 kB)" for i in range(30)] + ["Successfully installed nothing"]
    out = compress_build_log("\n".join(lines), preset()).text
    assert "error: subprocess-exited-with-error" in out
    assert "Building wheel for lxml" in out
    assert "lines of progress/install/build output omitted" in out
    assert out.count("Collecting dep") < 10


# ----------------------------------------------------------------- git diff
def test_git_diff_omits_lockfiles_and_trims_context():
    out = compress_git_diff(fixture("02_git_diff_with_lockfile.diff"), preset("aggressive")).text
    assert "[tokensaver: omitted generated/lock file web/package-lock.json: +54/-54 lines]" in out
    assert "omitted generated/lock file web/dist/assets/index-4f1c2a.min.js" in out
    assert "-    offset = (page - 1) * size" in out and "+    offset = page * size" in out
    assert "@@ -1,58 +1,62 @@" in out
    assert "registry.npmjs.org" not in out
    assert "unchanged lines" in out


@pytest.mark.parametrize("name,ctx", [("safe", 3), ("balanced", 1), ("aggressive", 0)])
def test_git_diff_context_per_preset(name, ctx):
    body = [" ctx%d" % i for i in range(10)] + ["-old", "+new"] + [" tail%d" % i for i in range(10)]
    diff = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,21 +1,21 @@\n" + "\n".join(body)
    out = compress_git_diff(diff, preset(name)).text
    kept_before = [ln for ln in out.split("\n") if ln.startswith(" ctx")]
    assert len(kept_before) == ctx


def test_is_generated():
    assert is_generated("web/package-lock.json") and is_generated("pnpm-lock.yaml")
    assert is_generated("static/app.min.js") and is_generated("dist/bundle.js")
    assert not is_generated("src/lock.py")


def test_git_status_drops_hints():
    status = 'On branch main\nChanges not staged for commit:\n  (use "git add <file>..." to update what will be committed)\n\tmodified:   src/app.py\n'
    out = compress_git_status(status, preset()).text
    assert "use \"git add" not in out and "modified:   src/app.py" in out


# ----------------------------------------------------------------- json
def test_json_keeps_anomalies_and_stays_valid():
    out = compress_json(fixture("03_verbose_api_json.json"), preset()).text
    data = json.loads(out)
    ids = [d["id"] for d in data["data"] if isinstance(d, dict)]
    assert "txn_0047" in ids and "txn_0071" in ids
    assert len(ids) == 5  # 3 representatives + 2 anomalies
    assert data["data"][-1].startswith("... +77 more items with same schema")
    assert data["total_count"] == 1342


def test_json_short_arrays_untouched_and_invalid_json_passthrough():
    small = json.dumps({"items": [{"a": i} for i in range(5)]})
    assert json.loads(compress_json(small, preset()).text) == json.loads(small)
    assert compress_json("{not json", preset()).text == "{not json"


# ----------------------------------------------------------------- prompt text
def test_prompt_keeps_constraints_and_code():
    out = compress_prompt(fixture("05_general_prompt_verbose.txt"), preset("aggressive")).text
    for must in [
        "You must not introduce Redis or any other new infrastructure component.",
        "Keep the change to at most 3 files.",
        "Return the code changes as a unified diff, not full files.",
        '@router.get("/v1/charges")',
        "does `SELECT count(*)` on every request",
    ]:
        assert must in out
    assert "I hope you're doing well" not in out
    assert "Thank you so much" not in out
    assert out.count("You must not introduce Redis") == 1  # duplicate instruction removed


def test_prompt_safe_preset_is_noop():
    text = "Hi there! Could you please fix this?"
    assert compress_prompt(text, preset("safe")).text == text


# ----------------------------------------------------------------- detection
@pytest.mark.parametrize("name,expected", [
    ("01_pytest_traceback.txt", "pytest"),
    ("02_git_diff_with_lockfile.diff", "git_diff"),
    ("03_verbose_api_json.json", "json"),
    ("05_general_prompt_verbose.txt", "text"),
])
def test_detect(name, expected):
    assert detect_content_type(fixture(name)) == expected


def test_compression_is_deterministic():
    text = fixture("01_pytest_traceback.txt")
    assert compress(text, "balanced").text == compress(text, "balanced").text
