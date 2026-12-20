"""Test runner and build log compression.

What is kept, always: failing test names, every "E" / assertion line, the error
message, every frame that points into your project, the first and last frame of
every traceback, summary lines. What goes: passing-test chatter, progress bars,
download/install noise, runs of third-party frames, duplicate log lines.
"""

from __future__ import annotations

import re
from collections import Counter

from ..config import Preset
from ..guardrails import is_third_party
from .base import Output, marker

# ---------------------------------------------------------------- shared helpers

_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?|\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"
)


def collapse_repeats(lines: list[str], dropped: list[str]) -> list[str]:
    """Collapse runs of identical lines (ignoring timestamps) into one line + count."""
    out: list[str] = []
    i = 0
    while i < len(lines):
        key = _TIMESTAMP.sub("<ts>", lines[i]).strip()
        j = i + 1
        while j < len(lines) and key and _TIMESTAMP.sub("<ts>", lines[j]).strip() == key:
            j += 1
        run = j - i
        out.append(lines[i])
        if run > 2:
            dropped.extend(lines[i + 1 : j])
            out.append(marker(f"previous line repeated {run - 1} more times"))
        else:
            out.extend(lines[i + 1 : j])
        i = j
    return out


# ---------------------------------------------------------------- pytest

_PYTEST_RESULT = re.compile(r"^(\S+::\S.*?)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b(?:\s+\[\s*\d+%\])?\s*$")
_PYTEST_PROGRESS = re.compile(r"^(\S+\.py)\s+([.sxXFE]+)\s*(?:\[\s*\d+%\])?\s*$")
_PYTEST_SECTION = re.compile(r"^=+ (.+?) =+$")
_PYTEST_FAIL_HEADER = re.compile(r"^_{3,} (.+?) _{3,}$")
_FRAME_SEP = re.compile(r"^(?:_ ){5,}_?\s*$")
_PYTEST_LOC = re.compile(r"^(\S[^:\n]*?):(\d+):(?: (?:in \S+|[A-Za-z_][\w.]*))?\s*$")
_CAPTURED = re.compile(r"^-{3,} Captured (?:stdout|stderr|log) \w+ -{3,}$")
_FINAL_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors|skipped|xfailed|xpassed|warnings?)")


def _frames_from_chunk(chunk: list[str]) -> list[list[str]]:
    """A chunk between '_ _ _' separators holds one long frame or several short ones."""
    first = next((ln for ln in chunk if ln.strip()), "")
    if not _PYTEST_LOC.match(first):
        return [chunk]
    frames: list[list[str]] = []
    for line in chunk:
        if _PYTEST_LOC.match(line) or not frames:
            frames.append([line])
        else:
            frames[-1].append(line)
    return frames


def _frame_location(frame: list[str]) -> str | None:
    for line in reversed(frame):
        m = _PYTEST_LOC.match(line)
        if m:
            return m.group(1)
    return None


def _frame_is_pinned(frame: list[str]) -> bool:
    return any(
        ln.startswith("E ")
        or "During handling of the above exception" in ln
        or "The above exception was the direct cause" in ln
        for ln in frame
    )


def _trim_user_frame(frame: list[str], context: int, dropped: list[str]) -> list[str]:
    """Keep the '>' line +/- context, all E lines and the location line."""
    if context < 0 or len(frame) <= 12:
        return frame  # short frames (typically the test itself) stay whole
    focus = [i for i, ln in enumerate(frame) if ln.startswith(">")]
    if not focus:
        return frame
    keep: set[int] = set()
    for f in focus:
        keep.update(range(max(0, f - context), min(len(frame), f + context + 1)))
    out: list[str] = []
    skipped = 0
    for i, ln in enumerate(frame):
        if not ln.strip() and skipped:
            dropped.append(ln)
            continue  # blank lines inside an omitted run go with it
        if i in keep or ln.startswith("E ") or _PYTEST_LOC.match(ln) or not ln.strip():
            if skipped:
                out.append(f"    {marker(f'{skipped} source lines omitted')}")
                skipped = 0
            out.append(ln)
        else:
            dropped.append(ln)
            skipped += 1
    if skipped:
        out.append(f"    {marker(f'{skipped} source lines omitted')}")
    return out


def _fold_traceback_frames(frames: list[list[str]], preset: Preset, dropped: list[str]) -> list[str]:
    n = len(frames)
    out: list[str] = []
    pending: list[list[str]] = []

    def flush() -> None:
        if not pending:
            return
        locs = [_frame_location(f) or "?" for f in pending]
        mods = list(dict.fromkeys(_short_module(l) for l in locs))
        for f in pending:
            dropped.extend(f)
        out.append(marker(f"{len(pending)} third-party frames folded ({', '.join(mods[:4])})"))
        pending.clear()

    for i, frame in enumerate(frames):
        loc = _frame_location(frame)
        third = bool(loc and is_third_party(loc))
        edge = i == 0 or i == n - 1
        if third and not edge and not _frame_is_pinned(frame):
            pending.append(frame)
            continue
        flush()
        if out and out[-1] != "":
            out.append("_ _ _ _ _ _ _ _ _ _")
        if not third and not edge:
            frame = _trim_user_frame(frame, preset.frame_source_context, dropped)
        elif not third and i == 0 and n > 1:
            frame = _trim_user_frame(frame, preset.frame_source_context, dropped)
        out.extend(frame)
    flush()
    return out


def _short_module(path: str) -> str:
    p = path.replace("\\", "/")
    for anchor in ("site-packages/", "dist-packages/", "node_modules/"):
        if anchor in p:
            return p.split(anchor, 1)[1].split("/", 1)[0]
    return p.rsplit("/", 1)[-1]


def _compress_failure_block(block: list[str], preset: Preset, dropped: list[str]) -> list[str]:
    # Separate the traceback part from trailing "Captured ..." sections.
    cap_idx = next((i for i, ln in enumerate(block) if _CAPTURED.match(ln)), len(block))
    tb, captured = block[:cap_idx], block[cap_idx:]
    chunks: list[list[str]] = [[]]
    for line in tb:
        if _FRAME_SEP.match(line):
            chunks.append([])
        else:
            chunks[-1].append(line)
    frames = [f for chunk in chunks for f in _frames_from_chunk(chunk) if any(x.strip() for x in f)]
    out = _fold_traceback_frames(frames, preset, dropped)
    if captured:
        out.extend(collapse_repeats(captured, dropped))
    return out


def compress_pytest(text: str, preset: Preset) -> Output:
    lines = text.split("\n")
    dropped: list[str] = []
    out: list[str] = []
    counts: Counter[str] = Counter()
    summary_counts: dict[str, int] = {}

    for line in lines:
        for num, word in _FINAL_SUMMARY.findall(line) if _PYTEST_SECTION.match(line) else []:
            summary_counts[word.rstrip("s") if word.startswith("error") else word] = int(num)

    section = "header"
    i = 0
    collected_idx: int | None = None
    while i < len(lines):
        line = lines[i]
        sec = _PYTEST_SECTION.match(line)
        if sec:
            title = sec.group(1).lower()
            if title in ("failures", "errors"):
                section = "failures"
            elif "short test summary" in title or "warnings summary" in title:
                section = "summary"
            elif "test session starts" in title:
                section = "header"
            out.append(line)
            i += 1
            continue

        if section == "header":
            m = _PYTEST_RESULT.match(line)
            if m:
                counts[m.group(2)] += 1
                if m.group(2) in ("PASSED", "SKIPPED", "XFAIL", "XPASS"):
                    dropped.append(line)
                    i += 1
                    continue
            p = _PYTEST_PROGRESS.match(line)
            if p:
                for ch in p.group(2):
                    counts[{".": "PASSED", "F": "FAILED", "E": "ERROR", "s": "SKIPPED"}.get(ch, "OTHER")] += 1
                if not set(p.group(2)) & {"F", "E"}:
                    dropped.append(line)
                    i += 1
                    continue
            if line.startswith(("collecting", "collected")) or re.match(r"^collected \d+ items", line):
                collected_idx = len(out)
            out.append(line)
            i += 1
            continue

        if section == "failures":
            if _PYTEST_FAIL_HEADER.match(line):
                out.append(line)
                j = i + 1
                while j < len(lines) and not _PYTEST_FAIL_HEADER.match(lines[j]) and not _PYTEST_SECTION.match(lines[j]):
                    j += 1
                out.extend(_compress_failure_block(lines[i + 1 : j], preset, dropped))
                i = j
                continue
            out.append(line)
            i += 1
            continue

        # summary / anything else: keep as is
        out.append(line)
        i += 1

    passed = summary_counts.get("passed", counts["PASSED"])
    failed = summary_counts.get("failed", counts["FAILED"])
    errors = summary_counts.get("error", counts["ERROR"])
    note = f"{passed} passed, {failed} failed" + (f", {errors} errors" if errors else "") + "; passing test lines omitted"
    insert_at = (collected_idx + 1) if collected_idx is not None else min(len(out), 1)
    if counts["PASSED"] or any("PASSED" in d for d in dropped):
        out.insert(insert_at, marker(note))
    return Output("\n".join(out), dropped)


# ---------------------------------------------------------------- jest / vitest

_JEST_PASS_FILE = re.compile(r"^\s*(PASS|✓)\s+\S+")
_JEST_PASS_TEST = re.compile(r"^\s*(?:✓|√|✔)\s+.+?(?:\(\d+(?:\.\d+)?\s*m?s\))?\s*$")
# "at fn (path:line:col)", "at path:line:col", "at new Promise (<anonymous>)", "at node:internal/..."
_JS_AT = re.compile(r"^\s*at\s+(?:.+?\()?(?P<loc>[^()\s]+?)(?::\d+:\d+)?\)?\s*$")


def _fold_js_stack(lines: list[str], dropped: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not _JS_AT.match(lines[i]):
            out.append(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and _JS_AT.match(lines[j]):
            j += 1
        stack = lines[i:j]
        kept: list[str] = []
        pending: list[str] = []
        for k, frame in enumerate(stack):
            loc = _JS_AT.match(frame).group("loc")  # type: ignore[union-attr]
            if is_third_party(loc) and 0 < k < len(stack) - 1:
                pending.append(frame)
                continue
            if pending:
                dropped.extend(pending)
                kept.append(f"    {marker(f'{len(pending)} node_modules/internal frames folded')}")
                pending = []
            kept.append(frame)
        if pending:
            dropped.extend(pending)
            kept.append(f"    {marker(f'{len(pending)} node_modules/internal frames folded')}")
        out.extend(kept)
        i = j
    return out


def compress_jest(text: str, preset: Preset) -> Output:
    dropped: list[str] = []
    out: list[str] = []
    passed_tests = passed_files = 0
    for line in text.split("\n"):
        if _JEST_PASS_TEST.match(line):
            passed_tests += 1
            dropped.append(line)
            continue
        if re.match(r"^\s*PASS\s+\S+", line):
            passed_files += 1
            dropped.append(line)
            continue
        out.append(line)
    out = _fold_js_stack(out, dropped)
    out = collapse_repeats(out, dropped)
    if passed_tests or passed_files:
        out.insert(0, marker(f"{passed_files} passing suites / {passed_tests} passing tests omitted"))
    return Output("\n".join(out), dropped)


# ---------------------------------------------------------------- plain Python tracebacks

_PY_FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (\d+), in (\S+)')


def fold_python_tracebacks(text: str, dropped: list[str]) -> str:
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not lines[i].startswith("Traceback (most recent call last)"):
            out.append(lines[i])
            i += 1
            continue
        out.append(lines[i])
        i += 1
        frames: list[list[str]] = []
        while i < len(lines) and _PY_FRAME.match(lines[i]):
            frame = [lines[i]]
            i += 1
            while i < len(lines) and lines[i].startswith("    ") and not _PY_FRAME.match(lines[i]):
                frame.append(lines[i])
                i += 1
            frames.append(frame)
        pending: list[list[str]] = []
        for k, frame in enumerate(frames):
            path = _PY_FRAME.match(frame[0]).group("path")  # type: ignore[union-attr]
            if is_third_party(path) and 0 < k < len(frames) - 1:
                pending.append(frame)
                continue
            if pending:
                for f in pending:
                    dropped.extend(f)
                mods = list(dict.fromkeys(_short_module(_PY_FRAME.match(f[0]).group("path")) for f in pending))  # type: ignore[union-attr]
                note = f"{len(pending)} third-party frames folded ({', '.join(mods[:4])})"
                out.append("  " + marker(note))
                pending = []
            out.extend(frame)
        if pending:
            for f in pending:
                dropped.extend(f)
            out.append(f"  {marker(f'{len(pending)} third-party frames folded')}")
    return "\n".join(out)


# ---------------------------------------------------------------- generic build logs

_SIGNAL = re.compile(
    r"(?i)\b(error|errors|failed|failure|fatal|exception|traceback|panic|cannot|could not|undefined|"
    r"not found|denied|refused|timed? ?out|segmentation|abort|assert)\b|ERR!|\bE\d{3,5}\b|\bTS\d{4,5}\b|"
    r"error\[E\d+\]|^\s*-->\s|^\s*File \"|^\s*at\s+\S+.*:\d+|warning:"
)
_NOISE = re.compile(
    r"(?i)^\s*(Collecting|Downloading|Using cached|Requirement already satisfied|Installing collected|"
    r"Obtaining|Preparing metadata|Building wheel|Created wheel|Stored in directory|Successfully (built|installed)|"
    r"npm (http|timing|sill|verb)|added \d+ packages|up to date|audited \d+|found 0 vulnerabilities|"
    r"Compiling\s+\S+ v\d|Downloaded\s+\S+ v\d|Fresh\s+\S+|Checking\s+\S+ v\d|"
    r"\[\s*=*>?\s*\]|\d+%\s*\||\[webpack|asset \S+ \d|cacheable modules|orphan modules|runtime modules|"
    r"built modules|modules by path|\s*\|\s*\d+(\.\d+)? ?[kKMG]?B)"
)


def compress_build_log(text: str, preset: Preset) -> Output:
    dropped: list[str] = []
    text = fold_python_tracebacks(text, dropped)
    lines = collapse_repeats(text.split("\n"), dropped)
    n = len(lines)
    ctx = max(0, preset.log_context)
    keep = [False] * n
    for i, line in enumerate(lines):
        if _SIGNAL.search(line) or line.startswith("[tokensaver:") or "third-party frames folded" in line:
            for k in range(max(0, i - ctx), min(n, i + ctx + 1)):
                keep[k] = True
        elif not _NOISE.search(line) and preset.name == "safe":
            keep[i] = True
    # Always keep the first and last few lines: commands and final status live there.
    for k in list(range(min(3, n))) + list(range(max(0, n - 3), n)):
        keep[k] = True
    out: list[str] = []
    run: list[str] = []
    for i, line in enumerate(lines):
        if keep[i]:
            if run:
                if len(run) <= 2:
                    out.extend(run)
                else:
                    dropped.extend(run)
                    out.append(marker(f"{len(run)} lines of progress/install/build output omitted"))
                run = []
            out.append(line)
        else:
            run.append(line)
    if run:
        dropped.extend(run)
        out.append(marker(f"{len(run)} lines omitted"))
    return Output("\n".join(out), dropped)


def compress_traceback(text: str, preset: Preset) -> Output:
    dropped: list[str] = []
    return Output(fold_python_tracebacks(text, dropped), dropped)
