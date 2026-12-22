# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use GitHub's private
vulnerability reporting instead: the "Report a vulnerability" button under the
Security tab of this repository. I'll reply within a week.

## What tokensaver does with your data

- Everything runs on your machine. tokensaver makes no network calls of its own
  except forwarding proxy requests to the provider you configured, and tiktoken
  downloading its encoding files once.
- Telemetry is a local SQLite file (`~/.tokensaver/telemetry.db`) with token counts,
  timings and content types. Prompt text is stored only if you turn on
  `telemetry.debug_store_payloads`. Rows older than `telemetry.retention_days` are
  deleted.
- The proxy reads provider API keys from environment variables and adds them to
  upstream requests. It listens on 127.0.0.1 and refuses other addresses unless you
  pass `--allow-remote`. If you do, set `TOKENSAVER_PROXY_TOKEN` so only clients that
  send the matching `X-TokenSaver-Token` header can use it.

## Things to be aware of

- The MCP `run_command` tool runs programs with your permissions, like any shell tool
  an agent has. It is marked as not read-only so MCP clients ask before calling it.
- `compress_file` reads any file your user can read.
- The Codex hook (`tokensaver install codex --hook`) returns an "allow" decision for
  the commands it rewrites, because Codex requires that. Those commands then run
  without Codex asking first. It is off by default.
