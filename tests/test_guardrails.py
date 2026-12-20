from tokensaver.compressors import compress
from tokensaver.compressors import pipeline
from tokensaver.compressors.base import Output
from tokensaver.guardrails import check, extract_spans, is_third_party


def kinds(text):
    return {(s.kind, s.text) for s in extract_spans(text)}


def test_extracts_protected_spans():
    text = (
        'File "src/auth.py", line 142, in refresh\n'
        "src/auth.py:142:18 KeyError E0432 TS2345 ERR_INVALID_ARG\n"
        "HTTP/1.1 503 Service Unavailable  https://api.example.com/v1/x  10.0.0.12:8080  v1.24.3 --max-retries=3\n"
        "E       assert 3 == 4\n"
    )
    k = kinds(text)
    assert ("file_line", 'File "src/auth.py", line 142') in k
    assert ("file_line", "src/auth.py:142:18") in k
    assert ("error_class", "KeyError") in k
    assert ("error_code", "E0432") in k and ("error_code", "TS2345") in k and ("error_code", "ERR_INVALID_ARG") in k
    assert ("url", "https://api.example.com/v1/x") in k
    assert ("ip", "10.0.0.12:8080") in k
    assert ("version", "v1.24.3") in k
    assert ("cli_flag", "--max-retries=3") in k
    assert any(kind == "assertion" for kind, _ in k)


def test_third_party_detection():
    assert is_third_party(".venv/lib/python3.11/site-packages/httpx/_client.py:914")
    assert is_third_party("node_modules/jest-circus/build/run.js:316:40")
    assert not is_third_party("src/api/routes/auth.py:57")


def test_losing_a_critical_span_fails_even_if_declared_dropped():
    original = "noise\nsrc/app.py:10: ValueError: bad input\n"
    r = check(original, "noise\n", dropped=["src/app.py:10: ValueError: bad input"], content_type="build_log")
    assert not r.ok
    assert any("critical" in reason for reason in r.reasons)


def test_declared_drop_of_non_critical_span_is_fine():
    original = "Downloading https://files.example.com/pkg-1.2.3.tar.gz\nerror: build failed\n"
    r = check(original, "error: build failed\n", dropped=["Downloading https://files.example.com/pkg-1.2.3.tar.gz"], content_type="build_log")
    assert r.ok, r.reasons
    assert r.intentionally_dropped >= 1
    assert r.retention_pct == 100.0


def test_undeclared_loss_fails():
    r = check("see https://example.com/docs for details " * 5, "see for details", content_type="build_log")
    assert not r.ok


def test_code_fence_change_fails():
    r = check("```py\nx = 1\n```\n" + "text " * 50, "x = 1\n" + "text " * 50)
    assert not r.ok and any("fence" in reason for reason in r.reasons)


def test_non_log_text_drop_limit():
    r = check("word " * 1000, "word", content_type="text")
    assert not r.ok and any("shrank" in reason for reason in r.reasons)


def test_pipeline_falls_back_to_raw_when_compressor_breaks_things(monkeypatch):
    text = ("ok line\n" * 80) + "src/billing/proration.py:88: ZeroDivisionError: division by zero\n"

    def broken(t, p):  # pretends the error line was noise
        return Output("\n".join(line for line in t.split("\n") if "Error" not in line), dropped=[])

    monkeypatch.setitem(pipeline._SPECIALISED, "build_log", broken)
    r = compress(text, "aggressive", content_type="build_log")
    assert r.guardrail_triggered
    assert r.text == text  # raw input forwarded untouched
    assert "guardrail_fallback" in r.notes
