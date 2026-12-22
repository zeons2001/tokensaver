# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `tokensaver proxy` and `tokensaver dashboard` refuse to listen on anything but
  loopback unless you pass `--allow-remote`.
- Optional shared secret for the proxy: set `TOKENSAVER_PROXY_TOKEN` (or
  `proxy.auth_token`) and every request except `/health` must send it as
  `X-TokenSaver-Token`.
- `telemetry.retention_days` (default 90) prunes old telemetry rows.
- Ruff lint, a package build check and a clean-venv smoke test in CI.
- Tag-triggered release workflow with PyPI trusted publishing.
- CONTRIBUTING, SECURITY, issue and pull request templates, Dependabot.

### Changed
- Package metadata: license expression, authors, classifiers, project URLs.
- The sdist now includes the benchmark fixtures, so the tests run from it.
- `tokensaver mcp` without the `mcp` extra prints how to install it instead of a traceback.

## [0.2.0] - 2026-12-21

### Added
- MCP server (`tokensaver mcp`) with `run_command`, `compress_text`,
  `compress_file` and `token_savings`.
- `tokensaver install claude-code` and `tokensaver install codex`, with
  `--dry-run`, backups and a matching `tokensaver uninstall`.
- PreToolUse hooks that route noisy commands through `tokensaver wrap`.
- Local dashboard at `/dashboard` on the proxy, or `tokensaver dashboard`.
- `python -m tokensaver` entry point.

### Fixed
- Quoted arguments on Windows (`-k "a and b"`) are passed through correctly.
- A missing program under `cmd.exe` is reported as "command not found".

## [0.1.0] - 2026-12-21

### Added
- Deterministic compressors for pytest, jest, tracebacks, build logs, git diff,
  git status, JSON payloads and prose, behind a protected-span guard.
- Cache-safe multi-turn handling: prefix boundary, deduplication, state ledger.
- OpenAI-compatible proxy with streaming, routing and output control.
- `tokensaver compress`, `wrap`, `proxy`, `gain` and `bench`.
- Offline and live benchmark harness with five fixtures.
- Claude Code skill for token-lean work.

[Unreleased]: https://github.com/zeons2001/tokensaver/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/zeons2001/tokensaver/releases/tag/v0.2.0
[0.1.0]: https://github.com/zeons2001/tokensaver/commits/main
