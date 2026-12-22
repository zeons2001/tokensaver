"""Deterministic quality checks for every benchmark fixture.

Two kinds of checks:

* input checks run on the compressed prompt. They prove the facts a model needs
  (failing test names, file:line, the buggy line, anomalous record ids, every
  constraint) survived compression. These run offline, no API key needed.
* answer checks run on the model's reply in live mode. They prove the model still
  found the right root cause from the compressed prompt.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

SYSTEM_PROMPT = "You are a senior software engineer. Answer precisely and briefly."


@dataclass
class Check:
    name: str
    fn: Callable[[str], bool]
    critical: bool = True


def contains(s: str, critical: bool = True) -> Check:
    return Check(f"contains {s!r}", lambda text, s=s: s in text, critical)


def matches(pattern: str, name: str | None = None, critical: bool = True) -> Check:
    rx = re.compile(pattern, re.I | re.S)
    return Check(name or f"matches /{pattern}/", lambda text: bool(rx.search(text)), critical)


def json_field(key: str, value: str) -> Check:
    """Whitespace-insensitive "key": value check, so pretty and minified JSON both count."""
    rx = re.compile(rf'"{re.escape(key)}"\s*:\s*{re.escape(value)}')
    return Check(f"JSON field {key}={value}", lambda text: bool(rx.search(text)))


def count_at_least(s: str, n: int, name: str | None = None) -> Check:
    return Check(name or f"{s!r} appears >= {n} times", lambda text: text.count(s) >= n)


def json_valid_payload() -> Check:
    def fn(text: str) -> bool:
        m = re.search(r"```(?:json)?\n(.*?)```", text, re.S)
        if not m:
            return False
        try:
            json.loads(m.group(1))
            return True
        except ValueError:
            return False

    return Check("embedded JSON still parses", fn)


@dataclass
class FixtureSpec:
    file: str
    kind: str  # "text" (pasted into a user message) or "chat" (a full messages list)
    task: str
    input_checks: list[Check] = field(default_factory=list)
    answer_checks: list[Check] = field(default_factory=list)
    fence_lang: str = ""


FIXTURES: dict[str, FixtureSpec] = {
    "01_pytest_traceback": FixtureSpec(
        file="01_pytest_traceback.txt",
        kind="text",
        task="Here is our CI test run. For each failing test give the root-cause file and line, the cause, and a one-line fix.",
        input_checks=[
            contains("tests/test_auth.py::test_token_refresh_expired"),
            contains("tests/test_billing.py::test_prorated_refund_rounding"),
            contains("src/auth/tokens.py:142"),
            contains("KeyError: 'exp'"),
            contains("src/api/routes/auth.py:57"),
            contains("tests/test_auth.py:88"),
            contains("assert Decimal('33.33') == Decimal('33.34')"),
            contains("tests/test_billing.py:214"),
            contains("proration.py:88"),
            contains("ROUND_DOWN"),
            contains("2 failed, 40 passed"),
        ],
        answer_checks=[
            matches(r"tokens\.py\D{0,12}142", "names src/auth/tokens.py:142"),
            matches(r"KeyError|['\"]exp['\"]", "names the missing 'exp' claim"),
            matches(r"proration\.py|ROUND_DOWN|ROUND_HALF_UP|ROUND_UP|round(s|ing)?\s+(down|up)",
                    "names the rounding root cause"),
        ],
    ),
    "02_git_diff_with_lockfile": FixtureSpec(
        file="02_git_diff_with_lockfile.diff",
        kind="text",
        fence_lang="diff",
        task="Review this diff. List every bug it introduces, with file and line, most severe first. Ignore lockfile noise.",
        input_checks=[
            contains("diff --git a/src/api/pagination.py b/src/api/pagination.py"),
            contains("-    offset = (page - 1) * size"),
            contains("+    offset = page * size"),
            contains("+    has_next = offset + len(rows) < total"),
            contains("diff --git a/web/src/hooks/usePagination.ts b/web/src/hooks/usePagination.ts"),
            contains("-  const totalPages = Math.max(1, Math.ceil(total / pageSize));"),
            contains("+  const totalPages = Math.max(1, Math.floor(total / pageSize));"),
            contains("@@ -1,58 +1,62 @@"),
            contains("@@ -1,34 +1,36 @@"),
            contains("+async def test_last_page_has_no_next(session, seed_orders):"),
            matches(r"omitted generated/lock file web/package-lock\.json", "compression: lockfile summarised", critical=False),
        ],
        answer_checks=[
            matches(r"pagination\.py", "names pagination.py"),
            matches(r"offset.{0,80}(page\s*-\s*1|off[- ]by[- ]one|skip|first page)|(page\s*-\s*1).{0,80}offset",
                    "finds the offset bug"),
            matches(r"Math\.floor|floor\b.{0,40}ceil|ceil.{0,40}floor|usePagination", "finds the floor/ceil bug"),
        ],
    ),
    "03_verbose_api_json": FixtureSpec(
        file="03_verbose_api_json.json",
        kind="text",
        fence_lang="json",
        task="Which records in this API response look wrong or need attention, and why? Give the record ids.",
        input_checks=[
            json_valid_payload(),
            json_field('id', '"txn_0047"'),
            json_field('code', '"card_declined"'),
            json_field('decline_code', '"insufficient_funds"'),
            json_field('id', '"txn_0071"'),
            json_field('amount', '-15.0'),
            json_field('currency', 'null'),
            json_field('total_count', '1342'),
            matches(r"\+\d+ more items with same schema", "compression: omitted-items count present", critical=False),
        ],
        answer_checks=[
            matches(r"txn_0047", "names txn_0047"),
            matches(r"txn_0071", "names txn_0071"),
            matches(r"declin|insufficient", "explains the decline"),
            matches(r"negative|-15|currency", "explains the negative amount / missing currency"),
        ],
    ),
    "04_multiturn_coding_chat": FixtureSpec(
        file="04_multiturn_coding_chat.json",
        kind="chat",
        task="",
        input_checks=[
            Check("compression: at least 3 repeated blocks deduplicated", lambda t: t.count("[DEDUP ref=") >= 3, critical=False),
            contains("async def _read_through(self, key: str, loader: Callable[[], Any]) -> Optional[dict]:"),
            contains("ex=self.ttl.seconds)"),
            contains("ex=self.ttl)"),
            contains("tests/services/test_cache.py:48"),
            contains("AssertionError: assert datetime.timedelta(seconds=600) == 600"),
            contains("src/services/cache.py:41"),
            contains("Which exact line in which file should I change"),
            contains("Never suggest disabling type checks."),
        ],
        answer_checks=[
            matches(r"test_cache\.py", "points at the test file"),
            matches(r"\b48\b", "gives line 48"),
            matches(r"timedelta|total_seconds", "compares against a timedelta / total_seconds()"),
        ],
    ),
    "05_general_prompt_verbose": FixtureSpec(
        file="05_general_prompt_verbose.txt",
        kind="text",
        task="",
        input_checks=[
            contains("You must not introduce Redis or any other new infrastructure component."),
            contains("The solution must work with SQLAlchemy 2.0 async sessions."),
            contains("Do not change the public API response format; clients depend on it."),
            contains("Keep the change to at most 3 files."),
            contains("Return the code changes as a unified diff, not full files."),
            contains("must be under 120 ms"),
            contains("p99 latency is around 640 ms"),
            contains("1,800 requests per second"),
            contains("48 million rows"),
            contains("`(customer_id, created_at)`"),
            contains("`OFFSET (page - 1) * page_size`"),
            contains('@router.get("/v1/charges")'),
            contains("EXPLAIN ANALYZE"),
        ],
        answer_checks=[
            matches(r"count\(\*\)|\bcount\b", "addresses the COUNT(*) cost"),
            matches(r"keyset|seek|cursor", "proposes keyset/cursor pagination"),
            matches(r"EXPLAIN ANALYZE", "shows how to confirm with EXPLAIN ANALYZE"),
            matches(r"index", "mentions the missing index"),
        ],
    ),
}


def run_checks(checks: list[Check], text: str) -> dict:
    results = [{"name": c.name, "passed": bool(c.fn(text)), "critical": c.critical} for c in checks]
    passed = sum(r["passed"] for r in results)
    return {
        "passed": passed,
        "total": len(results),
        "critical_failed": [r["name"] for r in results if r["critical"] and not r["passed"]],
        "failed": [r["name"] for r in results if not r["passed"]],
        "results": results,
    }
