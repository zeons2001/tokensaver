from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Output:
    """What every compressor returns.

    ``dropped`` holds the raw text the compressor removed on purpose (passing test
    lines, third-party frames, lockfile hunks, duplicate JSON items...). The guard
    uses it to tell deliberate removals apart from accidental damage.
    """

    text: str
    dropped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def marker(message: str) -> str:
    """Uniform, greppable marker so the model (and you) can see what was removed."""
    return f"[tokensaver: {message}]"
