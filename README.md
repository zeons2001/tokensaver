# tokensaver

[![CI](https://github.com/zeons2001/tokensaver/actions/workflows/ci.yml/badge.svg)](https://github.com/zeons2001/tokensaver/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A local tool that cuts the tokens you send to LLMs, without throwing away the facts
the model needs.

Coding agents burn through 5-hour and weekly limits mostly on noise: 40 passing
tests to show 2 failures, 30 library stack frames around the one line that matters,
a 400-line `package-lock.json` diff, the same file pasted into the chat for the fifth
time. tokensaver strips that out before it reaches the model. Every compressor is
checked by a guard: if a file:line, error name, error code or assertion would go
missing, the raw text goes through untouched.

Ways to use it:

- **`tokensaver wrap -- pytest`**: run a command and get compressed output. Works with
  any agent or chat app, including subscription apps with no API access.
- **`tokensaver install claude-code`**: a hook so Claude Code does that by itself for
  test runs, builds, installs and `git diff`. Also works for Codex.
- **`tokensaver mcp`**: an MCP server, so any MCP client can call the compressor as a tool.
- **`tokensaver proxy`**: a local OpenAI-compatible endpoint. Point your SDK or agent at
  `http://127.0.0.1:8787/v1` and every request is compressed on the way out. Works with
  OpenAI, Gemini, OpenRouter, DeepSeek, Ollama, and Anthropic's `/v1/messages`.
- **`tokensaver dashboard`**: a local page showing what you've saved.

## Measured results

Offline run on the five fixtures in `benchmarks/fixtures`. Token counts come from the
real `o200k_base` tokenizer (the one GPT-4o and later use). Required-span retention is
the share of protected facts that had to survive, and did. Reproduce with
`python benchmarks/compare_providers.py`.

| Fixture | Before | safe | balanced | aggressive | Facts kept | Median time |
|---|---:|---:|---:|---:|:-:|---:|
| pytest run, 42 tests, 2 deep failures | 4,078 | 1,295 (-68%) | 1,295 (-68%) | 1,295 (-68%) | 11/11 | 7 ms |
| git diff with lockfile + minified bundle | 6,430 | 858 (-87%) | 658 (-90%) | 559 (-91%) | 11/11 | 11 ms |
| paginated API JSON, 82 records, 2 anomalies | 12,071 | 803 (-93%) | 615 (-95%) | 522 (-96%) | 9/9 | 15 ms |
| 10-message coding chat, file re-pasted 4x | 12,493 | 5,441 (-56%) | 5,441 (-56%) | 5,441 (-56%) | 9/9 | 6 ms |
| wordy prompt with strict constraints | 576 | 576 (0%) | 518 (-10%) | 515 (-11%) | 13/13 | 1 ms |
| **Total** | **35,648** | **8,973 (-75%)** | **8,527 (-76%)** | **8,332 (-77%)** | | |

At GPT-6.3 Astra input prices ($8 per 1M tokens), sending all five fixtures once costs
$0.285 raw and $0.068 with `balanced`. That's input only. Output tokens are unchanged
unless you turn on output control.

Things worth knowing about these numbers:

- Prose barely shrinks, and that's deliberate. The prompt normalizer only removes
  greetings, filler and repeated sentences, and never touches a sentence with a
  constraint in it. It gets a WARN in the benchmark because it saves under 25%.
- The chat number comes from deduplication alone. Source code inside ``` fences is
  never compressed, only logs, diffs and JSON are.
- No live API numbers are in this table. Run `--live` with your own keys (see below)
  to measure provider token usage and check the model still finds the root cause.
  The harness skips providers without keys. It doesn't make up their results.

Full report: [benchmarks/results/comparison_report.md](benchmarks/results/comparison_report.md).

## How it works

```mermaid
flowchart LR
    A["Agent / SDK / terminal"] -->|"tokensaver wrap"| W["CLI wrapper"]
    A -->|"OpenAI-compatible HTTP"| P["Local proxy :8787"]
    W --> L1
    P --> B["Cache boundary<br/>(never touch the prefix)"]
    B --> D["Dedup + state ledger<br/>(Layer 2)"]
    D --> L1["Deterministic compressors<br/>ANSI, logs, diff, JSON, prose<br/>(Layer 1)"]
    L1 --> G{"Protected-span guard<br/>(Layer 6)"}
    G -->|"all facts present"| O["Output control + router<br/>(Layers 4-5)"]
    G -->|"anything lost"| R["Forward raw input<br/>+ log guardrail_fallback"]
    O --> U["OpenAI / Gemini / OpenRouter /<br/>DeepSeek / Ollama / Anthropic"]
    R --> U
    U -->|"SSE relayed byte for byte"| A
    P -.-> T[("~/.tokensaver/telemetry.db")]
    W -.-> T
```

| Layer | What it does | Where |
|---|---|---|
| 1. Compressors | ANSI/spinner stripping; pytest, jest, build log and traceback folding; git diff/status; JSON array sampling; conservative prose cleanup | `compressors/` |
| 2. Multi-turn | Repeated blocks become `[DEDUP ref=... source=... lines=...]` pointers to the first copy; optional deterministic state ledger | `dedup.py` |
| 3. Cache boundary | Leading system/developer messages and anything up to the last `cache_control` marker are never modified; cached-token drops are flagged | `dedup.py`, `telemetry.py` |
| 4. Router | Scores complexity (size, diffs, traces, keywords) and picks a tier, only for requests to `tokensaver-auto` | `router.py` |
| 5. Output control | Optional "diff, not whole file; no filler" directive on the last user turn, switched off for full-file or essay requests | `output_control.py` |
| 6. Guardrails + telemetry | Protected-span guard, fallback to raw, SQLite metadata log, `tokensaver gain` | `guardrails.py`, `telemetry.py` |

## The four ways token savers go wrong, and what stops each one here

**1. Breaking the provider's prompt cache.** Cached input is often 75-90% cheaper, so a
"saver" that rewrites earlier messages can cost you money. Three rules stop it:
the prefix (system messages, anything marked `cache_control`, plus
`cache.static_prefix_messages`) is never touched, and `prefix_unchanged()` checks that
on every request; compression is deterministic and per message, so turn N's compressed
history is a byte-for-byte prefix of turn N+1's (tested in
`test_compression_is_stable_across_turns`); and deduplication keeps the *first* copy of
a block and replaces *later* copies, because replacing the older copy would rewrite
history the provider already cached. The proxy also compares `cached_tokens` between
requests with the same prefix and records a `cache_regression` event when it drops.

**2. Losing the root cause in a stack trace.** Folding keeps the first frame, the last
frame, every frame in your own code, every `E` line, and chained-exception markers.
Only runs of `site-packages` / `node_modules` / runtime frames in the middle are folded,
and the marker names the libraries (`27 third-party frames folded (starlette, httpx,
anyio)`). On top of that, the guard treats exception class names, error codes,
assertion lines and project `file:line` locations as critical: if any of them disappears,
the whole block is sent raw.

**3. Mangling code.** Fenced code is never compressed unless it is detected as a log,
diff or JSON. The guard aborts if the number of ``` fences changes, if non-log text
shrinks more than 92%, or if any protected span (paths, URLs, versions, flags,
identifiers) vanishes without being declared as dropped noise. Diffs keep every `+`/`-`
line and every `@@` header.

**4. Spending more tokens than you save.** Everything is deterministic regex and
parsing, about 1-15 ms per request, with no LLM calls. The ledger is built without a
model. If you ever add LLM summarisation, `should_llm_summarize()` only allows it when
the saving is at least 3x the cost of the summary call (`llm_summary_min_ratio`).

## Install (Windows PowerShell)

```powershell
git clone https://github.com/zeons2001/tokensaver.git
cd tokensaver
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install -U pip
pip install -e ".[dev,mcp]"           # drop ",mcp" if you don't need the MCP server
pytest                                 # 126 tests, all offline
```

macOS / Linux: same commands with `python3 -m venv .venv` and `source .venv/bin/activate`.
The first run downloads tiktoken's encoding files once. Without network access it falls
back to a clearly labelled estimate.

## Use it

```powershell
# Wrap noisy commands. Exit codes are preserved.
tokensaver wrap -- pytest -q
tokensaver wrap -- npm test
tokensaver wrap --preset aggressive -- cargo test

# Compress something you are about to paste into ChatGPT / Claude / Codex
git diff | tokensaver compress
tokensaver compress .\build.log --preset safe
Get-Content .\response.json -Raw | tokensaver compress -t json

# See what you've saved
tokensaver gain
tokensaver gain --daily
tokensaver gain --by-type --format json
```

Each run prints one line to stderr, for example on the pytest fixture:
`[tokensaver] pytest/balanced: 4,025 -> 1,242 tokens (-69%) in 7 ms` (`wrap` adds the exit code).

### Proxy

```powershell
Copy-Item .env.example .env   # add the keys you have
tokensaver proxy --host 127.0.0.1 --port 8787
```

OpenAI SDK, or any tool that honours `OPENAI_BASE_URL`:

```powershell
$env:OPENAI_BASE_URL = "http://127.0.0.1:8787/v1"
```

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:8787/v1")
client.chat.completions.create(model="gpt-6.3-astra", messages=[...])           # -> OpenAI
client.chat.completions.create(model="gemini-2.5-flash", messages=[...])        # -> Gemini
client.chat.completions.create(model="deepseek/deepseek-chat", messages=[...])  # -> OpenRouter
client.chat.completions.create(model="tokensaver-auto", messages=[...])         # -> router picks a tier
```

Codex CLI with an API key: add a provider to `%USERPROFILE%\.codex\config.toml`:

```toml
model = "gpt-6.3-astra"
model_provider = "tokensaver"

[model_providers.tokensaver]
name = "tokensaver"
base_url = "http://127.0.0.1:8787/v1"
env_key = "OPENAI_API_KEY"
wire_api = "responses"
```

This only helps when Codex bills an API key. If you sign in with a ChatGPT plan, Codex
talks to ChatGPT's own backend and never goes through the proxy. In that case use
`tokensaver wrap` on the commands it runs instead (the Claude skill below shows how).

The proxy only listens on 127.0.0.1. It refuses `--host 0.0.0.0` or a LAN address
unless you also pass `--allow-remote`, because anyone who can reach it can spend your
API keys. If you do open it up, set `TOKENSAVER_PROXY_TOKEN` and have clients send the
same value in an `X-TokenSaver-Token` header (with the OpenAI SDK:
`OpenAI(base_url=..., default_headers={"X-TokenSaver-Token": "..."})`).

Routing is by model name and is configured in `routes:` in `tokensaver.yaml`. If a provider
key isn't in the environment, the client's own `Authorization` header is passed through.

Per-request headers:

| Header | Effect |
|---|---|
| `X-TokenSaver-Preset: safe \| balanced \| aggressive \| off` | compression level for this request |
| `X-TokenSaver-Bypass: true` | forward the request untouched |
| `X-TokenSaver-Force-Model: <model>` | override the model (and therefore the provider) |
| `X-TokenSaver-Strict-Quality: true` | the router always picks the flagship tier |

Responses carry `x-tokensaver-raw-tokens`, `x-tokensaver-compressed-tokens` and
`x-tokensaver-guardrail` headers. Streaming responses are relayed chunk by chunk without
buffering. For providers that support it (OpenAI, OpenRouter, DeepSeek) the proxy adds
`stream_options: {"include_usage": true}`, so real token and `cached_tokens` counts come
back and get logged. `GET /stats` returns the same numbers as `tokensaver gain`.

## Let your agent use it automatically

### Claude Code

```powershell
tokensaver install claude-code --dry-run    # see exactly what would change
tokensaver install claude-code              # hook + skill in %USERPROFILE%\.claude
tokensaver install claude-code --mcp        # also register the MCP server
tokensaver uninstall claude-code            # undo all of it
```

This adds a `PreToolUse` hook to `~/.claude/settings.json`. When Claude is about to run a
noisy command (pytest, npm/pnpm/yarn test, build and install, cargo, go test, mvn, gradle,
dotnet, make, docker build, `git diff`), the hook rewrites it to
`tokensaver wrap -- <the same command>`. Commands with pipes, redirects, `&&` or `;` are
left alone, because there the output was already narrowed on purpose. Set
`TOKENSAVER_HOOK=off` to switch it off for a session.

The hook never approves anything. Claude Code still checks its permission rules, but
against the rewritten command. So if you had allowed `Bash(pytest:*)`, the installer adds
`Bash(tokensaver wrap -- pytest:*)` next to it, so nothing that ran without asking before
starts asking now. Those mirrored rules are the only permission change, and uninstall
removes them.

Every file it touches gets a `.tokensaver-bak` copy first. Running install twice changes
nothing the second time. If you edited the skill yourself, it is left alone unless you
pass `--force`.

`--project` writes to `.claude/settings.json` and `.mcp.json` in the current folder
instead, for a whole team. Claude Code ignores hooks in a project's `.claude` folder until
you trust that folder, so open it in Claude Code once and accept the prompt.

### Codex

```powershell
tokensaver install codex            # MCP server in %USERPROFILE%\.codex\config.toml
tokensaver install codex --hook     # also the command-rewriting hook (read below first)
tokensaver uninstall codex
```

By default this only registers the MCP server, inside a marked block in `config.toml`
that uninstall removes cleanly. The hook is opt-in for a reason: Codex only accepts a
rewritten command together with an "allow" decision, so a wrapped test run or install
skips Codex's approval prompt. Only add `--hook` if you're fine with those commands
running without being asked. Codex also asks you to trust new hooks: open `/hooks` in
Codex after installing.

## MCP server

```powershell
pip install -e ".[mcp]"
tokensaver mcp                      # stdio; your MCP client starts this for you
claude mcp add --scope user tokensaver -- tokensaver mcp
```

Tools:

| Tool | What it does |
|---|---|
| `run_command` | Runs a command without a shell (`pytest -q`, `npm test`, `git diff`) and returns the exit code plus compressed output |
| `compress_text` | Compresses a log, diff, JSON payload or prompt you already have |
| `compress_file` | Same, for a file on disk (up to 20 MB), instead of reading it whole |
| `token_savings` | Today's and total savings as JSON |

The server sends short instructions telling the model when to use `run_command` and when
not to (when it needs output verbatim). `run_command` is marked as not read-only, so
clients that ask before running tools will still ask.

## Dashboard

```powershell
tokensaver dashboard        # opens http://127.0.0.1:8788/dashboard
```

The proxy serves the same page at `http://127.0.0.1:8787/dashboard`. It shows tokens saved
per day, savings by content type, the provider cache hit rate (cached input tokens as a
share of what the proxy sent, so proxy traffic only), guardrail fallbacks and the last 25
requests. Every chart has a table view. It reads the local SQLite telemetry, makes no
outside requests, and follows your system's light or dark mode.

## Presets

| | safe | balanced | aggressive |
|---|---|---|---|
| diff context lines | 3 | 1 | 0 |
| JSON items kept per repeated array | 5 | 3 | 2 |
| lines kept around build-log errors | 3 | 2 | 1 |
| user stack-frame source (long frames) | all | +/-2 lines | the failing line |
| prose cleanup | off | filler only | filler + hedges |

Every preset keeps failing tests, errors, `file:line` locations, changed diff lines and
anomalous JSON records. They differ only in how much context they keep around those.

## Live benchmark against real providers

```powershell
Copy-Item .env.example .env      # fill in any of OPENAI_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY
tokensaver bench --live                                     # every provider with a key
tokensaver bench --live --providers gemini,openai,openrouter --presets safe,balanced,aggressive
tokensaver bench --live --judge                             # also score before vs after answers 1-5
```

Pick models in `.env` (`BENCH_OPENAI_MODEL=gpt-6.3-astra`, `BENCH_GEMINI_MODEL=gemini-2.5-pro`,
`BENCH_OPENROUTER_MODELS=deepseek/deepseek-chat,anthropic/claude-sonnet-5.5`).

Each fixture is sent raw and in each preset, and the report records:
- prompt, cached and output tokens as the provider reports them
- latency
- whether the answer still names the root cause (e.g. `tokens.py:142`, `txn_0047`, the
  offset bug)
- cost, if you've filled in `pricing:` in `tokensaver.yaml`

The verdict is FAIL if the model gets a fixture right from the raw input and wrong from
the compressed one.

## Claude Code skill

`.claude/skills/token-saver/SKILL.md` teaches Claude Code (and anything else that reads
skills) to run noisy commands through `tokensaver wrap`, read files narrowly, write lean
prompts and keep the cacheable prefix stable. It's picked up automatically when you work
inside this repo, and `tokensaver install claude-code` puts it in `~/.claude/skills/` so
it works everywhere.

## Project layout

```
tokensaver/
  .claude/skills/token-saver/SKILL.md   Claude skill
  .github/workflows/ci.yml              lint, tests, offline benchmark, package smoke test
  .github/workflows/release.yml         tag v* to publish to PyPI and create a release
  benchmarks/
    fixtures/                           5 fixtures + generate_fixtures.py
    assertions.py                       input and answer checks per fixture
    compare_providers.py                offline + live benchmark, writes results/
    results/                            comparison_report.md / .json
  src/tokensaver/
    compressors/                        ansi, logs, git_diff, json_payload, prompt_text, pipeline
    config.py                           tokensaver.yaml loading
    tokenizer.py                        tiktoken with labelled fallback
    guardrails.py                       protected-span guard
    dedup.py                            cache boundary, dedup, state ledger
    session.py                          request transform shared by proxy and benchmark
    router.py                           complexity scoring and tiers
    output_control.py                   patch-only / no-filler directive
    telemetry.py                        SQLite log and gain analytics
    proxy.py                            FastAPI proxy
    runner.py                           run a command and compress its output (wrap, MCP)
    hooks.py                            PreToolUse hooks for Claude Code and Codex (stdlib only)
    installers.py                       tokensaver install / uninstall
    mcp_server.py                       MCP tools: run_command, compress_text, compress_file, token_savings
    dashboard.py                        /dashboard page and its data endpoint
    data/                               dashboard.html, bundled copy of the skill
    cli.py                              compress, wrap, proxy, gain, bench, mcp, dashboard, install
  tests/                                126 tests (proxy, MCP and telemetry run offline)
  scripts/smoke_test.py                 checks an installed wheel from outside the repo
  tokensaver.yaml                       config with comments
  .env.example
```

## Configuration

Copy `tokensaver.yaml` next to where you run tokensaver, or put it at
`~/.tokensaver/config.yaml`, or point `TOKENSAVER_CONFIG` at it. Anything you leave out
falls back to the defaults.

The pricing table ships with list prices checked on 2026-12-21 for GPT-6.3 Astra, GPT-6.1
Sol/Terra, GPT-6 Luna, GPT-4o-mini, Gemini 2.5 Flash/Pro, Claude Opus 5.5 / Sonnet 5.5 and
DeepSeek V4 Flash. Prices move, so check them before trusting the dollar figures. A model
that isn't in the table shows "n/a" instead of a guessed cost. Set `quota.five_hour_tokens`
to your plan's rough 5-hour budget and `tokensaver gain` will show savings in windows.

Benchmark runs are logged as `mode=bench` and kept out of `tokensaver gain` unless you
pass `--include-bench`.

Telemetry stores metadata only (token counts, timings, content types). Prompt text is
stored only if you set `telemetry.debug_store_payloads: true`. Rows older than
`telemetry.retention_days` (90 by default) are deleted. See [SECURITY.md](SECURITY.md)
for the full picture.

## Roadmap

Done in 0.2: MCP server, hook installers for Claude Code and Codex, local dashboard.

- **Router:** learn tier thresholds from your own telemetry (which requests needed the
  flagship model), and add a cost ceiling per session.
- **More compressors:** Go test, JUnit XML, Docker build, Terraform plan, Kubernetes
  events.
- **More agents:** installers for Gemini CLI, Cursor and Aider once their hook APIs can
  rewrite a command without auto-approving it.
- **Rust core:** Layer 1 is pure functions with no I/O, so it can be ported to Rust
  (PyO3) if latency ever matters.

## Why Python

Python 3.11 got the MVP done fastest: tiktoken is native, FastAPI and httpx make
streaming easy, and setup on Windows is one venv. TypeScript would suit a VS Code
extension but its tokenizer ports lag behind. Rust would be fastest but slowest to
iterate on. The compressors are pure functions with clean boundaries, so swapping
in a Rust core later is straightforward.

## Contributing

Bug reports with the log that tripped it up are the most useful thing you can send.
See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks, and
[CHANGELOG.md](CHANGELOG.md) for what changed between versions.

## License

MIT
