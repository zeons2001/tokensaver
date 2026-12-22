"""Protected-Span Guard and safety fallback.

Every compressor reports the text it removed on purpose. The guard then checks:

1. Critical spans (exception classes, error codes, assertion lines, user-project
   file:line locations) found anywhere in the input are still in the output.
   No compressor is allowed to drop these, even if it says so.
2. Every other protected span (paths, URLs, IPs, versions, flags, identifiers)
   is still present unless it only lived in text the compressor declared dropped.
3. The number of ``` fences is unchanged.
4. Non-log text did not shrink by more than ``max_drop_ratio`` (default 92%).

If any check fails, the caller forwards the raw input and logs guardrail_fallback.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

_EXT = (
    r"py|pyi|js|jsx|ts|tsx|mjs|cjs|go|rs|java|kt|rb|php|cs|cpp|cc|c|h|hpp|swift|scala|"
    r"vue|svelte|json|ya?ml|toml|sql|sh|ps1|md|html|css|scss|lock|cfg|ini|txt|xml|gradle"
)
_PATH = rf"(?:[A-Za-z]:)?(?:[\w.@~-]+[\\/])*[\w.@-]+\.(?:{_EXT})\b"

PATTERNS: dict[str, re.Pattern[str]] = {
    # src/auth.py:142  src/auth.py:142:18  File "src/auth.py", line 142  src/app.ts(12,5)
    "file_line": re.compile(
        rf'File "[^"\n]+", line \d+|{_PATH}(?::\d+(?::\d+)?|\(\d+(?:,\d+)?\))(?!\d)'
    ),
    "file_path": re.compile(rf"(?<![\w/\\.-])(?:[\w.@~-]+[\\/])+[\w.@-]+\.(?:{_EXT})\b"),
    "error_class": re.compile(r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception|Failure|Fault|Panic)\b"),
    "error_code": re.compile(
        r"\b(?:E\d{3,5}|TS\d{4,5}|ERR_[A-Z0-9_]+|E(?:CONN|ADDR|ACCES|NOENT|TIMEDOUT|PIPE|EXIST|PERM)[A-Z]*|SQLSTATE\[?\w+\]?)\b"
    ),
    "http_status": re.compile(
        r"(?i)(?:HTTP/\d(?:\.\d)?\s+|status(?:_code)?[\"']?\s*[:=]\s*|\b)(?-i:[45]\d\d)\b(?=\s|[,;:)\]}\"']|$)"
    ),
    "assertion": re.compile(r"(?m)\bassert\b[^\n]{1,200}|^E {2,}\S[^\n]{0,200}|(?:Expected|Received)(?: value)?: [^\n]{1,200}"),
    "url": re.compile(r"\bhttps?://[^\s\"'<>)\]]+"),
    "ip": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"),
    "version": re.compile(r"(?<![\w.])v?\d+\.\d+\.\d+(?:[-+][\w.]+)?(?![\w.])"),
    "cli_flag": re.compile(r"(?<![\w-])--[a-zA-Z][\w-]+(?:=\S+)?"),
    "constant": re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]{2,}\b"),
    "identifier": re.compile(r"`[^`\n]{1,80}`|\b(?:def|class|function|interface|fn|func)\s+[A-Za-z_]\w*"),
}

CRITICAL_KINDS = {"error_class", "error_code", "assertion"}

_THIRD_PARTY = re.compile(
    r"site-packages|dist-packages|node_modules|[\\/]lib[\\/]python\d|[\\/]Lib[\\/](?!site)|<frozen|"
    r"node:internal|internal[\\/]|[\\/]usr[\\/]lib|rustc[\\/]|\.cargo[\\/]registry|<string>|<anonymous>"
)


def is_third_party(path_text: str) -> bool:
    return bool(_THIRD_PARTY.search(path_text))


@dataclass(frozen=True)
class Span:
    kind: str
    text: str

    @property
    def critical(self) -> bool:
        if self.kind in CRITICAL_KINDS:
            return True
        return self.kind == "file_line" and not is_third_party(self.text)


def extract_spans(text: str) -> set[Span]:
    spans: set[Span] = set()
    for kind, pattern in PATTERNS.items():
        for match in pattern.finditer(text):
            value = match.group(0).strip()
            if kind == "assertion":
                value = value.rstrip()
                if len(value) < 6:
                    continue
            if value:
                spans.add(Span(kind, value))
    return spans


_WS = re.compile(r"\s+")


def _present(span: Span, haystack: str, squashed: str) -> bool:
    if span.text in haystack:
        return True
    # JSON minification and re-indentation move whitespace around; that's not a loss.
    if squashed and _WS.sub("", span.text) in squashed:
        return True
    if span.kind == "assertion":
        # pytest "E   assert x" lines may be re-indented; compare without leading "E" + spaces.
        core = re.sub(r"^E\s+", "", span.text)
        return core in haystack or (bool(squashed) and _WS.sub("", core) in squashed)
    return False


@dataclass
class GuardResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    total_spans: int = 0          # protected spans found in the input
    retained_spans: int = 0       # ...still present in the output
    intentionally_dropped: int = 0  # ...gone, but only lived in declared-dropped text
    critical_spans: int = 0
    missing: list[Span] = field(default_factory=list)

    @property
    def required_spans(self) -> int:
        return self.total_spans - self.intentionally_dropped

    @property
    def retention_pct(self) -> float:
        """Retention of spans that had to survive. Anything below 100 means fallback."""
        req = self.required_spans
        return 100.0 if req == 0 else 100.0 * (req - len(self.missing)) / req

    @property
    def raw_retention_pct(self) -> float:
        """Retention of every protected span, including deliberately dropped noise."""
        return 100.0 if self.total_spans == 0 else 100.0 * self.retained_spans / self.total_spans


LOG_LIKE_TYPES = {"pytest", "jest", "traceback", "build_log", "git_diff", "git_status", "json"}
# In a diff, unchanged context lines and generated files are dropped by construction,
# so even "critical-looking" code in them (an assert, a raise FooError) may go if declared.
# Changed lines and hunk headers are never dropped, so they are still enforced.
DECLARED_DROP_OVERRIDES_CRITICAL = {"git_diff"}


def check(
    original: str,
    compressed: str,
    dropped: Iterable[str] = (),
    content_type: str = "text",
    max_drop_ratio: float = 0.92,
) -> GuardResult:
    reasons: list[str] = []
    original_spans = extract_spans(original)
    dropped_text = "\n".join(dropped)

    missing: list[Span] = []
    allowed_missing = 0
    squashed = _WS.sub("", compressed)
    override = content_type in DECLARED_DROP_OVERRIDES_CRITICAL
    for span in original_spans:
        if _present(span, compressed, squashed):
            continue
        if (override or not span.critical) and dropped_text and _present(span, dropped_text, ""):
            allowed_missing += 1
            continue
        missing.append(span)

    critical_missing = [s for s in missing if s.critical]
    if critical_missing:
        reasons.append(
            "lost critical span(s): " + ", ".join(sorted({f"{s.kind}:{s.text[:60]}" for s in critical_missing})[:5])
        )
    other_missing = [s for s in missing if not s.critical]
    if other_missing:
        reasons.append(
            "lost protected span(s) not declared as dropped: "
            + ", ".join(sorted({f"{s.kind}:{s.text[:60]}" for s in other_missing})[:5])
        )

    if original.count("```") != compressed.count("```"):
        reasons.append(f"code fence count changed ({original.count('```')} -> {compressed.count('```')})")

    if content_type not in LOG_LIKE_TYPES and original:
        drop = 1 - len(compressed) / len(original)
        if drop > max_drop_ratio:
            reasons.append(f"non-log text shrank {drop:.0%} (limit {max_drop_ratio:.0%})")

    total = len(original_spans)
    retained = total - len(missing) - allowed_missing
    return GuardResult(
        ok=not reasons,
        reasons=reasons,
        total_spans=total,
        retained_spans=retained,
        intentionally_dropped=allowed_missing,
        critical_spans=sum(1 for s in original_spans if s.critical),
        missing=missing,
    )
