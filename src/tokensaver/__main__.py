"""Allow `python -m tokensaver ...` when the console script isn't on PATH."""

from .cli import app

app(prog_name="tokensaver")
