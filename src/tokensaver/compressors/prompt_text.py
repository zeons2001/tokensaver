"""Conservative natural-language prompt normalizer.

Only touches prose outside code fences and inline code. Removes greetings,
pleasantries, filler phrases and exact duplicate sentences. Sentences that carry
a constraint (must, never, only, exactly, at most...) are never removed, only
de-duplicated if repeated word for word.
"""

from __future__ import annotations

import re

from ..config import Preset
from .base import Output

_FENCE_SPLIT = re.compile(r"(```.*?```|`[^`\n]+`)", re.S)

# (pattern, replacement). Order matters: longer phrases first.
_FILLER: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p, re.I), r)
    for p, r in [
        (r"^\s*(hi|hello|hey)( there| team| all| everyone)?[!,.]*\s*", ""),
        (r"\bI hope (you are|you're|this finds you) (doing )?(well|great|good)[^.!?\n]*[.!?]\s*", ""),
        (r"\b(thanks|thank you)( so much| very much| a lot)?( in advance)?( for (your|the) help)?[!.]*\s*$", ""),
        (r"\bI would (really |truly )?(appreciate|love) it if you could\s+", "please "),
        (r"^(could|can|would) you (please |kindly )?(help me )?(?=\w)", "please "),
        (r"\bI was wondering if you could\s+", "please "),
        (r"\bif (it's|it is) not too much trouble,?\s*", ""),
        (r"\bas I (mentioned|said) (before|earlier|above),?\s*", ""),
        (r"^(just )?to be (completely |totally )?(clear|honest),?\s*", ""),
        (r"^please note that\s+", "note: "),
        (r"^it is (very |really )?important (to note )?that\s+", "important: "),
        (r"\bin order to\b", "to"),
        (r"\bat this point in time\b", "now"),
        (r"\bdue to the fact that\b", "because"),
        (r"\bfor all intents and purposes,?\s*", ""),
        (r"\bneedless to say,?\s*", ""),
        (r"\bany help (would be|is) (greatly |much )?appreciated[.!]*\s*", ""),
        (r"\blet me know if you (need|have) any (more |other )?(info|information|questions|details)[^.!?\n]*[.!?]?\s*", ""),
    ]
]
_AGGRESSIVE: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p, re.I), r)
    for p, r in [
        (r"\b(basically|actually|literally|honestly|essentially|obviously|simply),?\s+", ""),
        (r"\b(really|very|quite|extremely|super)\s+(?=\w)", ""),
        (r"\b(kind of|sort of)\s+", ""),
        (r"^I think (that )?", ""),
    ]
]
_AGGRESSIVE_PATTERNS = {p for p, _ in _AGGRESSIVE}
_CONSTRAINT = re.compile(
    r"(?i)\b(must|never|always|only|exactly|at (least|most)|do not|don't|cannot|can't|should not|shouldn't|"
    r"required?|forbidden|no more than|no less than|limit|maximum|minimum|max|min|strict(ly)?|"
    r"under|below|above|within|without)\b|\d"
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(\[])")


def _normalize_prose(prose: str, aggressive: bool, seen: set[str], dropped: list[str]) -> str:
    out_lines = []
    for line in prose.split("\n"):
        if not line.strip() or re.match(r"^\s*([-*+]|\d+[.)])\s", line) is None and line.startswith(("    ", "\t")):
            out_lines.append(line)
            continue
        sentences = _SENTENCE.split(line)
        kept = []
        for sentence in sentences:
            original = sentence
            for pat, rep in _FILLER + (_AGGRESSIVE if aggressive else []):
                if pat in _AGGRESSIVE_PATTERNS and _CONSTRAINT.search(sentence):
                    continue  # never trim wording inside a sentence that states a constraint
                sentence = pat.sub(rep, sentence.lstrip())
            sentence = re.sub(r"\s{2,}", " ", sentence).strip()
            if sentence and sentence[0].islower() and original.strip()[:1].isupper():
                sentence = sentence[0].upper() + sentence[1:]
            key = re.sub(r"\W+", " ", sentence.lower()).strip()
            if not key:
                if original.strip():
                    dropped.append(original)
                continue
            if key in seen and len(key) > 20:
                dropped.append(original)
                continue
            seen.add(key)
            kept.append(sentence)
        new_line = " ".join(kept)
        indent = re.match(r"^\s*", line).group(0)  # type: ignore[union-attr]
        if new_line or not line.strip():
            out_lines.append(indent + new_line if not new_line.startswith(indent) else new_line)
    text = "\n".join(out_lines)
    return re.sub(r"\n{3,}", "\n\n", text)


def compress_prompt(text: str, preset: Preset) -> Output:
    if not preset.prompt_normalize:
        return Output(text)
    dropped: list[str] = []
    seen: set[str] = set()
    parts = _FENCE_SPLIT.split(text)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:  # code fence or inline code: untouched
            out.append(part)
            continue
        m = re.match(r"^(\s*)(.*?)(\s*)$", part, re.S)
        lead, body, trail = m.group(1), m.group(2), m.group(3)  # type: ignore[union-attr]
        body = _normalize_prose(body, preset.prompt_aggressive, seen, dropped) if body else body
        out.append(lead + body + trail)
    return Output("".join(out), dropped)
