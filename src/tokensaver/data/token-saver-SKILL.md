---
name: token-saver
description: Keep coding sessions cheap without losing accuracy. Use when running tests, builds, git diff or other noisy commands, reading large files or JSON, working in long sessions near a usage limit, or when the user asks to save tokens or quota.
---

# Token saver

Tokens spent on noise are tokens you can't spend on the actual problem. Most waste
in a coding session comes from four places: passing-test spam, third-party stack
frames, lockfile diffs, and the same file or log pasted into the context again and
again. Cut those, keep every fact that matters.

## 1. Run noisy commands through tokensaver

If `tokensaver` is installed (`tokensaver --version` works), wrap commands whose
output is long and mostly noise:

```bash
tokensaver wrap -- pytest -q
tokensaver wrap -- npm test
tokensaver wrap -- cargo test
tokensaver wrap -- pip install -r requirements.txt
git diff | tokensaver compress
curl -s https://api.example.com/items | tokensaver compress
```

It keeps failing test names, assertion diffs, error messages, file:line locations
and every stack frame in the project, and drops passing tests, progress bars,
third-party frames and lockfile hunks. The exit code of the wrapped command is
preserved. If the output says `guardrail fallback`, the raw output was kept on
purpose; read it as is.

Use `--preset safe` when you are debugging something subtle and want more context,
`--preset aggressive` for huge logs where only the failure matters. Do not wrap
commands whose full output you need verbatim (generating a file, printing source
code you are about to edit).

If the tokensaver hook is installed (`tokensaver install claude-code`), this already
happens for you: you'll see `tokensaver wrap --` in front of test, build and install
commands. Don't remove it. If the `tokensaver` MCP server is connected, its
`run_command` and `compress_file` tools do the same job as `wrap` and `compress`.

If tokensaver isn't installed, get the same effect by hand:

- `pytest -q --tb=short -x` or `pytest --lf` instead of a full verbose run
- `git diff -- . ':!package-lock.json' ':!*.lock' ':!dist'` to skip generated files
- `git diff --stat` first, then diff only the files that matter
- `| tail -n 80` or `| grep -n -E "error|fail|Error" -A 5` on long build logs
- `jq '.data[:3], (.data | length)'` instead of dumping a whole API response

## 2. Read narrowly

- Search before reading: `grep -n` / `rg -n` for the symbol, then read that range
  of lines, not the whole file.
- Don't re-read a file you already read this session unless it changed. Refer to it
  by path and line instead.
- For big JSON or CSV, look at the shape and a few rows, plus anything that looks
  off (nulls, error fields, odd values), not every record.

## 3. Write lean prompts and answers

When writing a prompt for another model or agent, or summarising for the user:

- Keep every hard constraint word for word: versions, limits, "must not", output
  format, file names, numbers. Those are the parts that change the answer.
- Drop greetings, thanks, hedging ("I think maybe"), and repeated instructions.
- Point to code by `path:line` instead of pasting it again.
- For code changes, give a unified diff or search/replace blocks, not the whole
  file, unless the user asked for the full file.
- No intro or outro. Lead with the answer.

## 4. Long sessions

- Before the context gets long, write a short state note: current goal, hard
  constraints, files changed, open errors, decisions made. Keep it to facts.
- Never summarise away an error message, a file path or a line number. Those are
  exactly what you'll need later.
- Stable instructions (system prompt, project rules) should stay byte-identical
  from turn to turn so provider prompt caching keeps working. Put changing content
  at the end.

## What never gets cut

Exact error and exception names, error codes, HTTP status codes, file paths with
line numbers, failing test names, assertion values, identifiers you are about to
edit, version numbers, CLI flags, and code inside fences the user wants changed.
If cutting something might hide the root cause, keep it.
