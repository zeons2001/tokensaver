# Contributing

Thanks for taking a look. Bug reports with a real log attached are the most useful
thing you can send: if tokensaver dropped something it shouldn't have, the input that
caused it is worth more than any description.

## Set up

```bash
git clone https://github.com/zeons2001/tokensaver.git
cd tokensaver
python -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp]"
```

## Before you open a pull request

```bash
ruff check src tests benchmarks scripts
pytest -q
python benchmarks/compare_providers.py --out /tmp/bench   # offline, no API keys needed
```

The benchmark fails if any preset loses a protected fact or breaks the cached prefix,
so run it whenever you touch a compressor.

## Adding or changing a compressor

- Every compressor returns `Output(text, dropped)`. Put everything you removed on
  purpose in `dropped`, or the guard will treat it as accidental loss and fall back.
- Never drop exception names, error codes, assertion lines or project `file:line`
  locations. The guard enforces this, but tests should too.
- Add a test with a real-looking input. If you add a fixture, generate it from
  `benchmarks/fixtures/generate_fixtures.py` so it stays deterministic, then commit
  both the generator change and the regenerated file. CI checks they match.

## Releasing (maintainers)

1. On pypi.org, add a trusted publisher for this repository: workflow `release.yml`,
   environment `pypi`. This only has to be done once.
2. Update the version in `pyproject.toml` and `src/tokensaver/__init__.py`.
3. Move the `Unreleased` notes in `CHANGELOG.md` under the new version.
4. Commit, then tag and push: `git tag v0.3.0 && git push origin v0.3.0`.

The release workflow checks the tag matches the version, builds, publishes to PyPI and
creates the GitHub release with the changelog notes.
