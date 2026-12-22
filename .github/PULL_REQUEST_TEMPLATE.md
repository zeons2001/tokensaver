## What this changes

## How I checked it

- [ ] `ruff check src tests benchmarks scripts`
- [ ] `pytest -q`
- [ ] `python benchmarks/compare_providers.py --out /tmp/bench` (if a compressor changed)
- [ ] CHANGELOG.md updated under Unreleased
