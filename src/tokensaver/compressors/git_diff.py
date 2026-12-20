"""git diff / git status compression.

Kept: every file header, every @@ hunk header, every added/removed line, and the
configured number of unchanged context lines around each change. Lockfiles,
minified bundles, source maps and build output are reduced to one line each.
"""

from __future__ import annotations

import fnmatch
import re

from ..config import Preset
from .base import Output, marker

GENERATED_PATTERNS = (
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
    "poetry.lock", "Pipfile.lock", "uv.lock", "Cargo.lock", "Gemfile.lock", "composer.lock",
    "go.sum", "*.min.js", "*.min.css", "*.map", "*.snap", "dist/*", "build/*", "*/dist/*",
    "*/build/*", "*.pb.go", "*_pb2.py", "*.generated.*",
)

_FILE_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")


def is_generated(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(name, pat) for pat in GENERATED_PATTERNS)


def _split_files(lines: list[str]) -> list[list[str]]:
    files: list[list[str]] = []
    for line in lines:
        if _FILE_HEADER.match(line) or not files:
            files.append([line])
        else:
            files[-1].append(line)
    return files


def _trim_hunk(body: list[str], context: int, dropped: list[str]) -> list[str]:
    change_idx = [i for i, ln in enumerate(body) if ln.startswith(("+", "-"))]
    keep = set(change_idx)
    for i in change_idx:
        keep.update(range(max(0, i - context), min(len(body), i + context + 1)))
    out: list[str] = []
    skipped: list[str] = []
    for i, ln in enumerate(body):
        if i in keep or ln.startswith("\\"):  # "\ No newline at end of file"
            if skipped:
                dropped.extend(skipped)
                out.append(" " + marker(f"{len(skipped)} unchanged lines"))
                skipped = []
            out.append(ln)
        else:
            skipped.append(ln)
    if skipped:
        dropped.extend(skipped)
        out.append(" " + marker(f"{len(skipped)} unchanged lines"))
    return out


def compress_git_diff(text: str, preset: Preset) -> Output:
    dropped: list[str] = []
    out: list[str] = []
    for file_lines in _split_files(text.split("\n")):
        header = _FILE_HEADER.match(file_lines[0])
        if not header:
            out.extend(file_lines)  # preamble such as "commit ..." lines
            continue
        path = header.group(2)
        if is_generated(path):
            added = sum(1 for ln in file_lines if ln.startswith("+") and not ln.startswith("+++"))
            removed = sum(1 for ln in file_lines if ln.startswith("-") and not ln.startswith("---"))
            out.append(file_lines[0])
            out.append(marker(f"omitted generated/lock file {path}: +{added}/-{removed} lines"))
            dropped.extend(file_lines[1:])
            continue
        i = 0
        while i < len(file_lines):
            ln = file_lines[i]
            if _HUNK.match(ln):
                j = i + 1
                while j < len(file_lines) and not _HUNK.match(file_lines[j]):
                    j += 1
                out.append(ln)
                out.extend(_trim_hunk(file_lines[i + 1 : j], preset.diff_context, dropped))
                i = j
                continue
            if preset.drop_diff_index_lines and ln.startswith("index ") and i < 4:
                dropped.append(ln)
            else:
                out.append(ln)
            i += 1
    return Output("\n".join(out), dropped)


_STATUS_HINT = re.compile(r'^\s*\(use "git .+?"(?: or "git .+?")*(?: to .+)?\)\s*$')


def compress_git_status(text: str, preset: Preset) -> Output:
    dropped: list[str] = []
    out: list[str] = []
    for line in text.split("\n"):
        if _STATUS_HINT.match(line) or line.strip() == 'no changes added to commit (use "git add" and/or "git commit -a")':
            dropped.append(line)
            continue
        out.append(line)
    # Collapse long untracked lists that sit in the same directory.
    result: list[str] = []
    i = 0
    while i < len(out):
        line = out[i]
        m = re.match(r"^\t(.+/)[^/]+$", line)
        if m:
            j = i
            while j < len(out) and out[j].startswith("\t" + m.group(1)) and not re.search(r":\s", out[j]):
                j += 1
            if j - i > 8:
                dropped.extend(out[i:j])
                result.append(f"\t{m.group(1)} " + marker(f"{j - i} files"))
                i = j
                continue
        result.append(line)
        i += 1
    return Output("\n".join(result), dropped)
