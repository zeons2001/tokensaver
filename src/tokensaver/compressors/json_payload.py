"""JSON / API payload compression.

Arrays of same-shaped objects are cut down to a few representative items, every
anomalous item (nulls, error-ish fields, rare enum values, flipped signs, odd
shape) and a count of what was left out. Output is always valid JSON.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from ..config import Preset
from .base import Output

_ERRORISH_KEY = re.compile(r"(?i)error|err_|exception|fail|warning|reject|declin|invalid|fault")
_ERRORISH_VALUE = re.compile(
    r"(?i)\b(error|failed|failure|exception|timeout|timed out|declined|rejected|invalid|denied|refused|"
    r"unauthori[sz]ed|forbidden|not found|panic|fatal)\b|\b[45]\d\d\b"
)
MIN_ARRAY = 8  # don't bother with short arrays


def _shape(item: dict) -> tuple[str, ...]:
    return tuple(sorted(item.keys()))


def _scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool)) or v is None


def _has_errorish(value: Any, depth: int = 0) -> bool:
    if depth > 4:
        return False
    if isinstance(value, dict):
        for k, v in value.items():
            if _ERRORISH_KEY.search(k) and v not in (None, False, "", 0, [], {}):
                return True
            if _has_errorish(v, depth + 1):
                return True
        return False
    if isinstance(value, list):
        return any(_has_errorish(v, depth + 1) for v in value[:50])
    if isinstance(value, str):
        return bool(_ERRORISH_VALUE.search(value))
    return False


def _anomalies(items: list[dict]) -> set[int]:
    """Indexes of items that look different from the crowd."""
    n = len(items)
    flagged: set[int] = set()
    shapes = Counter(_shape(it) for it in items)
    main_shape = shapes.most_common(1)[0][0]
    keys = {k for it in items for k in it}

    # A null is only suspicious in a field that is normally filled in
    # (APIs love "error": null on every record).
    usually_set = {k for k in keys if sum(1 for it in items if it.get(k) is not None) >= 0.8 * n}
    for idx, it in enumerate(items):
        if _shape(it) != main_shape:
            flagged.add(idx)
        if any(it.get(k, 0) is None for k in usually_set):
            flagged.add(idx)
        if _has_errorish(it):
            flagged.add(idx)

    for key in keys:
        values = [it.get(key) for it in items]
        scalars = [v for v in values if _scalar(v) and v is not None]
        if not scalars:
            continue
        # rare enum value: low-cardinality field where one value is < 5% of items
        if all(isinstance(v, (str, bool)) for v in scalars):
            counts = Counter(scalars)
            if 1 < len(counts) <= max(3, n // 10):
                for idx, v in enumerate(values):
                    if v is not None and counts[v] <= max(1, n // 20):
                        flagged.add(idx)
        # sign flip / zero in a numeric field that is otherwise consistently signed
        nums = [v for v in scalars if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(nums) >= n * 0.8:
            pos = sum(1 for v in nums if v > 0)
            neg = sum(1 for v in nums if v < 0)
            if pos >= 0.95 * len(nums) or neg >= 0.95 * len(nums):
                majority_positive = pos >= neg
                for idx, v in enumerate(values):
                    is_num = isinstance(v, (int, float)) and not isinstance(v, bool)
                    if is_num and ((majority_positive and v <= 0) or (not majority_positive and v >= 0)):
                        flagged.add(idx)
    return flagged


def _compress_value(value: Any, keep: int, dropped: list[str]) -> Any:
    if isinstance(value, dict):
        return {k: _compress_value(v, keep, dropped) for k, v in value.items()}
    if isinstance(value, list):
        items = [_compress_value(v, keep, dropped) for v in value]
        if len(items) < MIN_ARRAY or not all(isinstance(v, dict) for v in items):
            return items
        anomalous = _anomalies(items)
        main_shape = Counter(_shape(it) for it in items).most_common(1)[0][0]
        kept_idx = sorted(set(range(min(keep, len(items)))) | anomalous)
        if len(kept_idx) >= len(items) - 1:
            return items
        result = [items[i] for i in kept_idx]
        omitted = [items[i] for i in range(len(items)) if i not in set(kept_idx)]
        dropped.extend(json.dumps(o, ensure_ascii=False) for o in omitted)
        note = (
            f"... +{len(omitted)} more items with same schema "
            f"(keys: {', '.join(main_shape)}; {len(items)} total, {len(anomalous)} anomalous kept)"
        )
        result.append(note)
        return result
    return value


def compress_json(text: str, preset: Preset) -> Output:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return Output(text)
    dropped: list[str] = []
    compressed = _compress_value(data, max(1, preset.json_keep_items), dropped)
    return Output(json.dumps(compressed, ensure_ascii=False, separators=(",", ":")), dropped)
