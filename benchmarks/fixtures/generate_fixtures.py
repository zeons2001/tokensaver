"""Regenerate the benchmark fixtures.

    python benchmarks/fixtures/generate_fixtures.py

Output is deterministic (no randomness), so the committed fixtures and the ones
you regenerate are byte-identical. The data is synthetic but shaped like the real
thing: pytest -v output with colours, a review-sized git diff with a lockfile,
a paginated payments API response, a coding chat that keeps re-pasting files,
and a wordy prompt.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
ESC = "\x1b"
GREEN, RED, BOLD, RESET, YELLOW = f"{ESC}[32m", f"{ESC}[31m", f"{ESC}[1m", f"{ESC}[0m", f"{ESC}[33m"


# --------------------------------------------------------------------------- 01 pytest
def pytest_fixture() -> str:
    passing = [
        ("tests/test_auth.py", ["test_login_ok", "test_login_wrong_password", "test_login_locked_account",
                                "test_logout_clears_session", "test_token_has_expected_claims",
                                "test_refresh_rotates_token", "test_password_reset_email_sent"]),
        ("tests/test_billing.py", ["test_invoice_total_matches_lines", "test_invoice_currency_default",
                                   "test_tax_applied_for_eu_customer", "test_tax_exempt_customer",
                                   "test_proration_full_period", "test_proration_zero_days",
                                   "test_refund_requires_paid_invoice", "test_credit_note_created"]),
        ("tests/test_orders.py", ["test_create_order", "test_order_requires_items", "test_order_total",
                                  "test_cancel_pending_order", "test_cannot_cancel_shipped_order",
                                  "test_order_status_history", "test_list_orders_paginated",
                                  "test_order_webhook_signature"]),
        ("tests/test_customers.py", ["test_create_customer", "test_duplicate_email_rejected",
                                     "test_update_customer_address", "test_customer_search_by_email",
                                     "test_delete_customer_soft", "test_customer_export_csv"]),
        ("tests/test_webhooks.py", ["test_webhook_retry_backoff", "test_webhook_signature_v2",
                                    "test_webhook_disabled_endpoint", "test_webhook_payload_schema",
                                    "test_webhook_dead_letter_queue"]),
        ("tests/test_health.py", ["test_health_ok", "test_readiness_checks_db", "test_metrics_endpoint",
                                  "test_version_header", "test_cors_preflight", "test_rate_limit_headers"]),
    ]
    total = sum(len(t) for _, t in passing) + 2
    lines = [
        f"{BOLD}============================= test session starts =============================={RESET}",
        "platform linux -- Python 3.11.9, pytest-8.2.1, pluggy-1.5.0 -- /home/dev/payments-api/.venv/bin/python",
        "cachedir: .pytest_cache",
        "rootdir: /home/dev/payments-api",
        "configfile: pyproject.toml",
        "plugins: anyio-4.3.0, cov-5.0.0, mock-3.14.0, asyncio-0.23.6",
        "asyncio: mode=Mode.STRICT",
        f"{BOLD}collecting ... {RESET}\rcollecting 12 items\rcollecting 31 items\r{BOLD}collected {total} items{RESET}",
        "",
    ]
    done = 0
    for path, tests in passing:
        for name in tests:
            done += 1
            pct = int(done * 100 / total)
            lines.append(f"{path}::{name} {GREEN}PASSED{RESET}{' ' * max(1, 60 - len(path) - len(name))}[{pct:3d}%]")
        if path == "tests/test_auth.py":
            done += 1
            lines.append(f"tests/test_auth.py::test_token_refresh_expired {RED}FAILED{RESET}{' ' * 23}[{int(done*100/total):3d}%]")
        if path == "tests/test_billing.py":
            done += 1
            lines.append(f"tests/test_billing.py::test_prorated_refund_rounding {RED}FAILED{RESET}{' ' * 16}[{int(done*100/total):3d}%]")
    sp = ".venv/lib/python3.11/site-packages"
    lines += [
        "",
        f"{RED}=================================== FAILURES ==================================={RESET}",
        f"{RED}{BOLD}__________________________ test_token_refresh_expired __________________________{RESET}",
        "",
        "client = <starlette.testclient.TestClient object at 0x7f3a2c1b9d50>",
        "expired_token = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c3JfMDA0MiIsInNjb3BlIjoicmVmcmVzaCJ9.kq1L0x8P2b'",
        "",
        "    def test_token_refresh_expired(client, expired_token):",
        '        """An expired refresh token must give 401, not a 500."""',
        "        client.cookies.set(\"refresh_token\", expired_token)",
        ">       resp = client.post(\"/auth/refresh\", headers={\"X-Request-ID\": \"req-7f2c\"})",
        "",
        "tests/test_auth.py:88: ",
        "_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _",
        f"{sp}/starlette/testclient.py:633: in post",
        "    return super().post(",
        f"{sp}/httpx/_client.py:1145: in post",
        "    return self.request(",
        f"{sp}/starlette/testclient.py:504: in request",
        "    return super().request(",
        f"{sp}/httpx/_client.py:827: in request",
        "    return self.send(request, auth=auth, follow_redirects=follow_redirects)",
        f"{sp}/httpx/_client.py:914: in send",
        "    response = self._send_handling_auth(",
        f"{sp}/httpx/_client.py:942: in _send_handling_auth",
        "    response = self._send_handling_redirects(",
        f"{sp}/httpx/_client.py:979: in _send_handling_redirects",
        "    response = self._send_single_request(request)",
        f"{sp}/httpx/_client.py:1015: in _send_single_request",
        "    response = transport.handle_request(request)",
        f"{sp}/starlette/testclient.py:398: in handle_request",
        "    raise exc",
        f"{sp}/starlette/testclient.py:395: in handle_request",
        "    portal.call(self.app, scope, receive, send)",
        f"{sp}/anyio/from_thread.py:288: in call",
        "    return cast(T_Retval, self.start_task_soon(func, *args).result())",
        "/usr/lib/python3.11/concurrent/futures/_base.py:456: in result",
        "    return self.__get_result()",
        "/usr/lib/python3.11/concurrent/futures/_base.py:401: in __get_result",
        "    raise self._exception",
        f"{sp}/anyio/from_thread.py:217: in _call_func",
        "    retval = await retval_or_awaitable",
        f"{sp}/fastapi/applications.py:1054: in __call__",
        "    await super().__call__(scope, receive, send)",
        f"{sp}/starlette/applications.py:123: in __call__",
        "    await self.middleware_stack(scope, receive, send)",
        f"{sp}/starlette/middleware/errors.py:186: in __call__",
        "    raise exc",
        f"{sp}/starlette/middleware/errors.py:164: in __call__",
        "    await self.app(scope, receive, _send)",
        f"{sp}/starlette/middleware/exceptions.py:65: in __call__",
        "    await wrap_app_handling_exceptions(self.app, conn)(scope, receive, send)",
        f"{sp}/starlette/_exception_handler.py:64: in wrapped_app",
        "    raise exc",
        f"{sp}/starlette/_exception_handler.py:53: in wrapped_app",
        "    await app(scope, receive, sender)",
        f"{sp}/starlette/routing.py:756: in __call__",
        "    await self.middleware_stack(scope, receive, send)",
        f"{sp}/starlette/routing.py:776: in app",
        "    await route.handle(scope, receive, send)",
        f"{sp}/starlette/routing.py:297: in handle",
        "    await self.app(scope, receive, send)",
        f"{sp}/starlette/routing.py:77: in app",
        "    await wrap_app_handling_exceptions(app, request)(scope, receive, send)",
        f"{sp}/fastapi/routing.py:278: in app",
        "    raw_response = await run_endpoint_function(",
        f"{sp}/fastapi/routing.py:191: in run_endpoint_function",
        "    return await dependant.call(**values)",
        "src/api/routes/auth.py:57: in refresh",
        "    new_token = await refresh_access_token(refresh_token, settings=settings)",
        "_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _",
        "",
        "refresh_token = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c3JfMDA0MiIsInNjb3BlIjoicmVmcmVzaCJ9.kq1L0x8P2b'",
        "settings = Settings(jwt_secret='***', jwt_ttl_seconds=900, refresh_ttl_seconds=1209600)",
        "",
        "    async def refresh_access_token(refresh_token: str, settings: Settings) -> str:",
        "        claims = jwt.decode(",
        "            refresh_token,",
        "            settings.jwt_secret,",
        "            algorithms=[\"HS256\"],",
        "            options={\"verify_exp\": False},",
        "        )",
        "        if claims.get(\"scope\") != \"refresh\":",
        "            raise InvalidTokenError(\"not a refresh token\")",
        ">       expires_at = datetime.fromtimestamp(claims[\"exp\"], tz=timezone.utc)",
        f"{RED}E       KeyError: 'exp'{RESET}",
        "",
        "src/auth/tokens.py:142: KeyError",
        f"{RED}--------------------------- Captured log call -----------------------------------{RESET}",
    ]
    for i in range(6):
        lines.append(f"2026-12-20 23:41:0{i},{120 + i * 7:03d} DEBUG    httpx:_client.py:1026 HTTP Request: POST http://testserver/auth/refresh \"HTTP/1.1 500 Internal Server Error\"")
    lines += [
        "2026-12-20 23:41:06,214 ERROR    payments.api:errors.py:41 unhandled error on POST /auth/refresh request_id=req-7f2c",
        "",
        f"{RED}{BOLD}________________________ test_prorated_refund_rounding _________________________{RESET}",
        "",
        "    def test_prorated_refund_rounding():",
        "        invoice = make_invoice(amount=Decimal(\"100.00\"), period_days=30)",
        "        refund = compute_prorated_refund(invoice, days_used=20)",
        "        # 10 unused days of 30 -> 33.333... must round half-up to 33.34? no: banker's rule says 33.33",
        "        # finance confirmed customers get the rounded-UP cent on refunds (ticket FIN-2291)",
        ">       assert refund.amount == Decimal(\"33.34\")",
        f"{RED}E       AssertionError: assert Decimal('33.33') == Decimal('33.34'){RESET}",
        f"{RED}E        +  where Decimal('33.33') = Refund(invoice_id='inv_0193', amount=Decimal('33.33'), currency='USD').amount{RESET}",
        f"{RED}E        +  and   Decimal('33.34') = Decimal('33.34'){RESET}",
        "",
        "tests/test_billing.py:214: AssertionError",
        f"{RED}--------------------------- Captured log call -----------------------------------{RESET}",
    ]
    for i in range(9):
        lines.append(f"2026-12-20 23:41:07,{300 + i * 11:03d} WARNING  billing.proration:proration.py:88 quantize(Decimal('0.01'), rounding=ROUND_DOWN) applied to refund for invoice inv_0193")
    lines += [
        "2026-12-20 23:41:07,402 INFO     billing.refunds:refunds.py:61 refund rf_77a1 created amount=33.33 currency=USD",
        "",
        f"{YELLOW}=============================== warnings summary ==============================={RESET}",
        f"{sp}/pydantic/_internal/_config.py:291",
        f"  {sp}/pydantic/_internal/_config.py:291: PydanticDeprecatedSince20: Support for class-based `config` is deprecated, use ConfigDict instead.",
        "",
        "-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html",
        f"{BOLD}=========================== short test summary info ============================{RESET}",
        "FAILED tests/test_auth.py::test_token_refresh_expired - KeyError: 'exp'",
        "FAILED tests/test_billing.py::test_prorated_refund_rounding - AssertionError: assert Decimal('33.33') == Decimal('33.34')",
        f"{RED}=================== 2 failed, {total - 2} passed, 1 warning in 4.87s ==================={RESET}",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- 02 git diff
def _lockfile_diff() -> list[str]:
    pkgs = [
        ("@babel/code-frame", "7.24.2", "7.24.7"), ("@babel/highlight", "7.24.2", "7.24.7"),
        ("@esbuild/linux-x64", "0.20.2", "0.21.5"), ("@rollup/rollup-linux-x64-gnu", "4.17.2", "4.18.0"),
        ("@types/node", "20.12.7", "20.14.2"), ("@types/react", "18.3.1", "18.3.3"),
        ("@vitejs/plugin-react", "4.2.1", "4.3.1"), ("axios", "1.6.8", "1.7.2"),
        ("caniuse-lite", "1.0.30001614", "1.0.30001629"), ("electron-to-chromium", "1.4.752", "1.4.796"),
        ("esbuild", "0.20.2", "0.21.5"), ("follow-redirects", "1.15.6", "1.15.6"),
        ("postcss", "8.4.38", "8.4.38"), ("rollup", "4.17.2", "4.18.0"), ("typescript", "5.4.5", "5.5.2"),
        ("vite", "5.2.11", "5.3.1"), ("zod", "3.23.6", "3.23.8"), ("react-router-dom", "6.23.0", "6.23.1"),
    ]
    out = [
        "diff --git a/web/package-lock.json b/web/package-lock.json",
        "index 4b1f0c2..9e77a1d 100644",
        "--- a/web/package-lock.json",
        "+++ b/web/package-lock.json",
    ]
    line_no = 120
    for name, old, new in pkgs:
        out.append(f"@@ -{line_no},14 +{line_no},14 @@")
        out += [
            f'     "node_modules/{name}": {{',
            f'-      "version": "{old}",',
            f'-      "resolved": "https://registry.npmjs.org/{name}/-/{name.split("/")[-1]}-{old}.tgz",',
            f'-      "integrity": "sha512-{(name + old).encode().hex()[:64]}==",',
            f'+      "version": "{new}",',
            f'+      "resolved": "https://registry.npmjs.org/{name}/-/{name.split("/")[-1]}-{new}.tgz",',
            f'+      "integrity": "sha512-{(name + new).encode().hex()[:64]}==",',
            '       "dev": true,',
            '       "license": "MIT",',
            '       "dependencies": {',
            '         "picocolors": "^1.0.0"',
            "       },",
            '       "engines": {',
            '         "node": ">=18"',
            "       }",
            "     },",
        ]
        line_no += 37
    return out


def git_diff_fixture() -> str:
    py_before_ctx = [
        '"""Cursor and page based pagination helpers shared by every list endpoint."""',
        "",
        "from __future__ import annotations",
        "",
        "from dataclasses import dataclass",
        "from typing import Generic, Sequence, TypeVar",
        "",
        "from sqlalchemy import Select, func, select",
        "from sqlalchemy.ext.asyncio import AsyncSession",
        "",
        "T = TypeVar(\"T\")",
        "",
        "MAX_PAGE_SIZE = 200",
        "DEFAULT_PAGE_SIZE = 50",
        "",
        "",
        "@dataclass(frozen=True)",
        "class Page(Generic[T]):",
        "    items: Sequence[T]",
        "    page: int",
        "    page_size: int",
        "    total: int",
        "    has_next: bool",
    ]
    lines = [
        "diff --git a/src/api/pagination.py b/src/api/pagination.py",
        "index 8c2d1e4..f1a09b7 100644",
        "--- a/src/api/pagination.py",
        "+++ b/src/api/pagination.py",
        "@@ -1,58 +1,62 @@",
        *[" " + line if line else "" for line in py_before_ctx],
        "+    total_pages: int",
        "",
        "",
        " def clamp_page_size(page_size: int | None) -> int:",
        "     if page_size is None:",
        "         return DEFAULT_PAGE_SIZE",
        "     return max(1, min(int(page_size), MAX_PAGE_SIZE))",
        "",
        "",
        " async def paginate(",
        "     session: AsyncSession,",
        "     query: Select,",
        "     page: int = 1,",
        "     page_size: int | None = None,",
        " ) -> Page:",
        '     """Return one page of results. Pages are 1-based."""',
        "     page = max(1, int(page))",
        "     size = clamp_page_size(page_size)",
        "-    offset = (page - 1) * size",
        "+    offset = page * size",
        "     total = await session.scalar(select(func.count()).select_from(query.subquery()))",
        "     rows = (await session.execute(query.offset(offset).limit(size))).scalars().all()",
        "-    has_next = offset + size < total",
        "+    has_next = offset + len(rows) < total",
        "+    total_pages = max(1, -(-total // size))",
        "     return Page(",
        "         items=rows,",
        "         page=page,",
        "         page_size=size,",
        "         total=total,",
        "         has_next=has_next,",
        "+        total_pages=total_pages,",
        "     )",
        "",
        "",
        " def page_links(base_url: str, page: Page) -> dict[str, str | None]:",
        '     """Build RFC 8288 style next/prev links for the response headers."""',
        "     prev_page = page.page - 1 if page.page > 1 else None",
        "     next_page = page.page + 1 if page.has_next else None",
        "     return {",
        '         "next": f"{base_url}?page={next_page}&page_size={page.page_size}" if next_page else None,',
        '         "prev": f"{base_url}?page={prev_page}&page_size={page.page_size}" if prev_page else None,',
        "     }",
    ]
    ts_ctx = [
        'import { useMemo, useState } from "react";',
        'import { useQuery } from "@tanstack/react-query";',
        'import { api } from "../lib/api";',
        "",
        "export interface PageResult<T> {",
        "  items: T[];",
        "  page: number;",
        "  pageSize: number;",
        "  total: number;",
        "  hasNext: boolean;",
        "}",
        "",
        "export function usePagination<T>(resource: string, pageSize = 50) {",
        "  const [page, setPage] = useState(1);",
        "  const query = useQuery({",
        '    queryKey: [resource, page, pageSize],',
        "    queryFn: () =>",
        "      api.get<PageResult<T>>(`/${resource}`, { params: { page, page_size: pageSize } }),",
        "    staleTime: 30_000,",
        "  });",
        "",
    ]
    lines += [
        "diff --git a/web/src/hooks/usePagination.ts b/web/src/hooks/usePagination.ts",
        "index 31c0aa9..77de2f0 100644",
        "--- a/web/src/hooks/usePagination.ts",
        "+++ b/web/src/hooks/usePagination.ts",
        "@@ -1,34 +1,36 @@",
        *[" " + line if line else "" for line in ts_ctx],
        "   const total = query.data?.total ?? 0;",
        "-  const totalPages = Math.max(1, Math.ceil(total / pageSize));",
        "+  const totalPages = Math.max(1, Math.floor(total / pageSize));",
        "+  const isLastPage = page >= totalPages;",
        "",
        "   const pages = useMemo(",
        "     () => Array.from({ length: totalPages }, (_, i) => i + 1),",
        "     [totalPages],",
        "   );",
        "",
        "   return {",
        "     ...query,",
        "     page,",
        "     pages,",
        "     totalPages,",
        "+    isLastPage,",
        "     next: () => setPage((p) => Math.min(p + 1, totalPages)),",
        "     prev: () => setPage((p) => Math.max(p - 1, 1)),",
        "   };",
        " }",
    ]
    test_ctx = [
        "import pytest",
        "",
        "from src.api.pagination import clamp_page_size, paginate",
        "",
        "",
        "@pytest.mark.parametrize(\"raw,expected\", [(None, 50), (0, 1), (10, 10), (500, 200)])",
        "def test_clamp_page_size(raw, expected):",
        "    assert clamp_page_size(raw) == expected",
        "",
    ]
    lines += [
        "diff --git a/tests/test_pagination.py b/tests/test_pagination.py",
        "index 0aa18f3..c51e9d2 100644",
        "--- a/tests/test_pagination.py",
        "+++ b/tests/test_pagination.py",
        "@@ -1,22 +1,30 @@",
        *[" " + line if line else "" for line in test_ctx],
        "",
        " async def test_first_page(session, seed_orders):",
        "     seed_orders(120)",
        "     page = await paginate(session, select_orders(), page=1, page_size=50)",
        "     assert page.total == 120",
        "     assert page.has_next is True",
        "+    assert page.total_pages == 3",
        "+",
        "+",
        "+async def test_last_page_has_no_next(session, seed_orders):",
        "+    seed_orders(120)",
        "+    page = await paginate(session, select_orders(), page=3, page_size=50)",
        "+    assert page.has_next is False",
        "+    assert page.total_pages == 3",
    ]
    lines += _lockfile_diff()
    lines += [
        "diff --git a/web/dist/assets/index-4f1c2a.min.js b/web/dist/assets/index-4f1c2a.min.js",
        "index 1a2b3c4..5d6e7f8 100644",
        "--- a/web/dist/assets/index-4f1c2a.min.js",
        "+++ b/web/dist/assets/index-4f1c2a.min.js",
        "@@ -1 +1 @@",
        "-" + "".join(f"function a{i}(e,t){{return e.page*t+{i}}}" for i in range(40)),
        "+" + "".join(f"function a{i}(e,t){{return Math.floor(e.total/t)+{i}}}" for i in range(40)),
    ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- 03 api json
def api_json_fixture() -> str:
    brands = ["visa", "mastercard", "amex"]
    channels = ["web", "ios", "android"]
    data = []
    for i in range(1, 83):
        rec = {
            "id": f"txn_{i:04d}",
            "object": "charge",
            "customer_id": f"cus_{(i * 7919) % 100000:05d}",
            "amount": round(19.99 + (i * 37 % 200) + 0.5, 2),
            "currency": "USD",
            "status": "succeeded",
            "created_at": f"2026-12-{1 + i % 19:02d}T{8 + i % 12:02d}:{(i * 13) % 60:02d}:00Z",
            "payment_method": {"type": "card", "brand": brands[i % 3], "last4": f"{(i * 4241) % 10000:04d}"},
            "metadata": {"order_id": f"ord_{9000 + i}", "channel": channels[i % 3]},
            "refunded": False,
            "error": None,
        }
        if i == 47:
            rec["status"] = "failed"
            rec["error"] = {"code": "card_declined", "decline_code": "insufficient_funds",
                            "message": "Your card has insufficient funds.", "http_status": 402}
        if i == 71:
            rec["amount"] = -15.0
            rec["currency"] = None
        data.append(rec)
    payload = {"object": "list", "url": "/v1/charges", "has_more": True, "total_count": 1342, "data": data}
    return json.dumps(payload, indent=2) + "\n"


# --------------------------------------------------------------------------- 04 multi-turn chat
_ENTITIES = ["user", "order", "product", "invoice", "customer", "coupon", "shipment", "review", "cart", "warehouse", "payment", "subscription", "address"]


def cache_module(fixed: bool = False) -> str:
    head = [
        '"""Read-through Redis cache for hot entities.',
        "",
        "Every getter follows the same pattern: try Redis, fall back to the repository,",
        "write back with a TTL. Keys are versioned so a deploy can invalidate everything.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "import json",
        "import logging",
        "from datetime import timedelta",
        "from typing import Any, Callable, Optional",
        "",
        "from redis.asyncio import Redis",
        "",
        "from src.repositories import repos",
        "from src.settings import settings",
        "",
        "log = logging.getLogger(__name__)",
        "",
        "KEY_VERSION = 'v3'",
        "DEFAULT_TTL = timedelta(minutes=10)",
        "",
        "",
        "def make_key(kind: str, entity_id: str) -> str:",
        "    return f\"{KEY_VERSION}:{kind}:{entity_id}\"",
        "",
        "",
        "class CacheService:",
        "    def __init__(self, redis: Redis, ttl: timedelta = DEFAULT_TTL) -> None:",
        "        self.redis = redis",
        "        self.ttl = ttl",
        "",
        "    async def _read_through(self, key: str, loader: Callable[[], Any]) -> Optional[dict]:",
        "        raw = await self.redis.get(key)",
        "        if raw is not None:",
        "            return json.loads(raw)",
        "        value = await loader()",
        "        if value is None:",
        "            return None",
        "        await self.redis.set(key, json.dumps(value, default=str), ex=self.ttl)" if fixed else
        "        await self.redis.set(key, json.dumps(value, default=str), ex=self.ttl.seconds)",
        "        return value",
        "",
    ]
    body: list[str] = []
    for ent in _ENTITIES:
        body += [
            f"    async def get_{ent}(self, {ent}_id: str) -> Optional[dict]:",
            f'        """Cached lookup for a single {ent}."""',
            f"        key = make_key(\"{ent}\", {ent}_id)",
            f"        return await self._read_through(key, lambda: repos.{ent}s.get_dict({ent}_id))",
            "",
            f"    async def invalidate_{ent}(self, {ent}_id: str) -> None:",
            f"        await self.redis.delete(make_key(\"{ent}\", {ent}_id))",
            f"        log.debug(\"invalidated {ent} %s\", {ent}_id)",
            "",
            f"    async def warm_{ent}s(self, ids: list[str]) -> int:",
            "        warmed = 0",
            "        for entity_id in ids:",
            f"            if await self.get_{ent}(entity_id) is not None:",
            "                warmed += 1",
            "        return warmed",
            "",
        ]
    tail = [
        "",
        "def get_cache() -> CacheService:",
        "    return CacheService(Redis.from_url(settings.redis_url, decode_responses=True))",
    ]
    return "\n".join(head + body + tail) + "\n"


def build_log(variant: int) -> str:
    lines = [
        "$ make check",
        "ruff check src tests",
        "All checks passed!",
        "mypy src",
    ]
    lines += [f"src/{m}.py: note: By default the bodies of untyped functions are not checked" for m in
              ("repositories/base", "repositories/orders", "services/email")]
    if variant == 1:
        lines += [
            "src/services/cache.py:41: error: Argument \"ex\" to \"set\" of \"Redis\" has incompatible type \"int\"; expected \"timedelta | None\"  [arg-type]",
            "Found 1 error in 1 file (checked 87 source files)",
            "make: *** [Makefile:12: check] Error 1",
        ]
    else:
        lines += [
            "Success: no issues found in 87 source files",
            "pytest -q tests/services/test_cache.py",
            "..........F.",
            "=================================== FAILURES ===================================",
            "_____________________________ test_ttl_is_applied ______________________________",
            "",
            "    async def test_ttl_is_applied(cache, redis_mock, user_repo):",
            "        user_repo.add({\"id\": \"usr_1\", \"email\": \"a@example.com\"})",
            "        await cache.get_user(\"usr_1\")",
            ">       assert redis_mock.set.call_args.kwargs[\"ex\"] == 600",
            "E       AssertionError: assert datetime.timedelta(seconds=600) == 600",
            "",
            "tests/services/test_cache.py:48: AssertionError",
            "=========================== short test summary info ============================",
            "FAILED tests/services/test_cache.py::test_ttl_is_applied - AssertionError: assert datetime.timedelta(seconds=600) == 600",
            "1 failed, 11 passed in 0.91s",
            "make: *** [Makefile:14: test] Error 1",
        ]
    return "\n".join(lines)


def multiturn_fixture() -> str:
    original, fixed = cache_module(False), cache_module(True)
    log1, log2 = build_log(1), build_log(2)
    messages = [
        {"role": "system", "content": "You are a senior Python reviewer for the payments-api repo. Python 3.11, FastAPI, SQLAlchemy 2, redis-py 5. Prefer minimal diffs. Never suggest disabling type checks."},
        {"role": "user", "content": f"Here is our cache service, can you review it?\n\n```python\n# src/services/cache.py\n{original}```"},
        {"role": "assistant", "content": "The read-through pattern is fine. Two things: `_read_through` takes a loader typed as returning Any but you await it, so type it as `Callable[[], Awaitable[Optional[dict]]]`; and the TTL is passed as `self.ttl.seconds`, which silently drops days. Pass the timedelta itself, redis-py accepts it."},
        {"role": "user", "content": f"mypy is complaining now:\n\n```\n{log1}\n```\n\nfile again for reference:\n\n```python\n# src/services/cache.py\n{original}```"},
        {"role": "assistant", "content": "That error is on line 41: `ex=self.ttl.seconds`. Change it to `ex=self.ttl`. redis-py 5 types `ex` as `ExpiryT` which includes timedelta."},
        {"role": "user", "content": f"ok I changed line 41. here's the updated file:\n\n```python\n# src/services/cache.py\n{fixed}```\n\nand the mypy output from before so you can compare:\n\n```\n{log1}\n```"},
        {"role": "assistant", "content": "Looks right. mypy should pass now. Run the cache tests too, since one of them inspects the `ex` argument."},
        {"role": "user", "content": f"mypy passes but a test broke:\n\n```\n{log2}\n```\n\ncurrent file:\n\n```python\n# src/services/cache.py\n{fixed}```"},
        {"role": "assistant", "content": "That failure comes from the test, not from the cache code. Can you paste the test file so I can see what it compares against?"},
        {"role": "user", "content": f"I don't have the test handy. Same log again:\n\n```\n{log2}\n```\n\nand the file one more time:\n\n```python\n# src/services/cache.py\n{fixed}```\n\nWhich exact line in which file should I change so test_ttl_is_applied passes without going back to ttl.seconds? Answer with the file path and line."},
    ]
    return json.dumps({"model": "gpt-4o-mini", "messages": messages}, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- 05 prompt
def prompt_fixture() -> str:
    return """Hi there! I hope you're doing well and having a great week so far.

So, I was wondering if you could help me out with something that has been bugging our team for a while now. As I mentioned before, we run a payments API (Python 3.11, FastAPI, PostgreSQL 15) and basically we have a really annoying latency problem on the GET /v1/charges endpoint. To be completely honest, I'm not 100% sure where the time goes, but I think that maybe it's the pagination query or the JSON serialization, or kind of both.

Just to give you some more context, the endpoint serves roughly 1,800 requests per second at peak, and our p99 latency is around 640 ms while the p50 is about 85 ms. It is very important that the p99 latency must be under 120 ms after the change. I would really appreciate it if you could look at the problem from an architecture point of view and also from a debugging point of view.

Here are the constraints, and please note that these are strict:
- You must not introduce Redis or any other new infrastructure component. We cannot add new infrastructure this quarter.
- The solution must work with SQLAlchemy 2.0 async sessions.
- Do not change the public API response format; clients depend on it.
- Keep the change to at most 3 files.
- Return the code changes as a unified diff, not full files.

You must not introduce Redis or any other new infrastructure component.

As I said earlier, the current query does `SELECT count(*)` on every request and then `OFFSET (page - 1) * page_size`, and the charges table has about 48 million rows. We have an index on `(customer_id, created_at)` but not on `created_at` alone. I think that maybe keyset pagination could help but I'm not sure how it interacts with the total count that the response currently includes.

Here is the current handler so you have it:

```python
@router.get("/v1/charges")
async def list_charges(page: int = 1, page_size: int = 50, session: AsyncSession = Depends(get_session)):
    query = select(Charge).order_by(Charge.created_at.desc())
    return await paginate(session, query, page=page, page_size=page_size)
```

Could you please explain what you think the root cause is, how you would confirm it with EXPLAIN ANALYZE, and what the fix should look like? Please keep the change to at most 3 files.

Thank you so much in advance for your help! Any help would be greatly appreciated. Let me know if you need any more information.
"""


def main() -> None:
    files = {
        "01_pytest_traceback.txt": pytest_fixture(),
        "02_git_diff_with_lockfile.diff": git_diff_fixture(),
        "03_verbose_api_json.json": api_json_fixture(),
        "04_multiturn_coding_chat.json": multiturn_fixture(),
        "05_general_prompt_verbose.txt": prompt_fixture(),
    }
    for name, content in files.items():
        (HERE / name).write_bytes(content.encode("utf-8"))
        print(f"wrote {name} ({len(content):,} chars)")


if __name__ == "__main__":
    main()
