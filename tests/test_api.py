import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

from zendesk_mcp.api import Collection, ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.oauth import OAuth
from zendesk_mcp.transport import Transport, ZendeskError, retry_after

GROUPS = Collection("/api/v2/groups", "groups")
SETTINGS = Settings("sample", "demo-client-id", "demo-client-secret")


def token(value: str = "demo-access-token", expires: int = 3600) -> httpx.Response:
    return httpx.Response(200, json={"access_token": value, "token_type": "bearer", "expires_in": expires})


@asynccontextmanager
async def fake_api(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: object,
) -> AsyncIterator[ZendeskAPI]:
    transport = Transport(SETTINGS, httpx.MockTransport(handler), **kwargs)
    try:
        yield ZendeskAPI(transport)
    finally:
        await transport.close()


async def test_oauth_cache_under_concurrency_and_early_renewal() -> None:
    issued = 0
    now = 0.0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal issued
        assert req.method == "POST"
        assert req.url == "https://sample.zendesk.com/oauth/tokens"
        assert "authorization" not in req.headers
        assert json.loads(req.content) == {
            "client_id": SETTINGS.client_id, "client_secret": SETTINGS.client_secret,
            "grant_type": "client_credentials", "scope": SETTINGS.scope, "expires_in": 3600,
        }
        issued += 1
        return token(f"token-{issued}", 300)

    async with fake_api(handler) as api:
        oauth = OAuth(api.http, clock=lambda: now)
        values = await asyncio.gather(*(oauth.get() for _ in range(8)))
        assert issued == 1 and all(value is values[0] for value in values)
        now = 269
        assert await oauth.get() is values[0]
        now = 270
        assert (await oauth.get()).value == "token-2"


async def test_401_reauth_then_invalidation() -> None:
    issued = 0
    auth_headers = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal issued
        if req.method == "POST":
            issued += 1
            return token(f"token-{issued}")
        auth_headers.append(req.headers["Authorization"])
        return httpx.Response(401, json={"error": "private"})

    async with fake_api(handler) as api:
        with pytest.raises(ZendeskError, match="HTTP 401"):
            await api.health()
        assert auth_headers == ["Bearer token-1", "Bearer token-2"]
        assert (await api.oauth.get()).value == "token-3"


@pytest.mark.parametrize("header,expected", [("2", [2]), ("100", []), ("oops", [1])])
async def test_rate_limit(header: str, expected: list[int]) -> None:
    waits = []
    gets = 0

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal gets
        if req.method == "POST":
            return token()
        gets += 1
        if gets == 1:
            return httpx.Response(429, headers={"Retry-After": header})
        return httpx.Response(200, json={"groups": []})

    async with fake_api(handler, sleep=sleep) as api:
        if expected:
            assert (await api.health())["status"] == "ok"
        else:
            with pytest.raises(ZendeskError, match="HTTP 429"):
                await api.health()
    assert waits == expected


def test_retry_after_http_date() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert retry_after(format_datetime(now, usegmt=True), now.timestamp() - 5) == 5
    assert retry_after("Infinity", 0) is None


async def test_cursor_continuation_and_scope_to_route() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return token()
        if req.url.params.get("page[after]") == "cursor":
            return httpx.Response(200, json={"groups": [{"id": 2}], "meta": {"has_more": False}})
        assert req.url.params["page[size]"] == "2"
        return httpx.Response(200, json={
            "groups": [{"id": 1}],
            "meta": {"has_more": True},
            "links": {"next": "/api/v2/groups.json?page[size]=2&page[after]=cursor"},
        })

    async with fake_api(handler) as api:
        first = await api.collection(GROUPS, page_size=2)
        handle = first["next_page_token"]
        assert isinstance(handle, str) and "cursor" not in handle
        with pytest.raises(ZendeskError, match="indisponível"):
            await api.collection(Collection("/api/v2/views", "views"), page_token=handle)
        second = await api.collection(GROUPS, page_token=handle)
        assert second["items"] == [{"id": 2}]
        assert second["next_page_token"] is None


async def test_side_conversation_offset_link() -> None:
    path = "/api/v2/tickets/1/side_conversations"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return token()
        assert req.url.path == path
        page = req.url.params.get("page")
        return httpx.Response(200, json={
            "side_conversations": [{"id": "second" if page == "2" else "first"}],
            "next_page": None if page else f"{path}?page=2",
        })

    async with fake_api(handler) as api:
        collection = Collection(path, "side_conversations", "links")
        first = await api.collection(collection)
        assert first["items"] == [{"id": "first"}]
        second = await api.collection(collection, page_token=first["next_page_token"])
        assert second["items"] == [{"id": "second"}]
        assert second["next_page_token"] is None


@pytest.mark.parametrize("link", [
    "https://external.example/api/v2/groups",
    "https://other.zendesk.com/api/v2/groups",
    "http://sample.zendesk.com/api/v2/groups",
    "https://sample.zendesk.com:444/api/v2/groups",
    "https://user@sample.zendesk.com/api/v2/groups",
    "/api/v2/users",
])
async def test_pagination_rejects_wrong_origin_or_path(link: str) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return token()
        assert req.url.host == "sample.zendesk.com" and req.url.path == "/api/v2/groups"
        return httpx.Response(200, json={"groups": [], "next_page": link})

    async with fake_api(handler) as api:
        with pytest.raises(ZendeskError, match="rota permitida"):
            await api.collection(GROUPS)


async def test_search_filters_result_types_and_caps_pages() -> None:
    pages = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return token()
        page = int(req.url.params["page"])
        pages.append(page)
        assert req.url.params["query"] == "type:ticket status:open"
        assert req.url.params["per_page"] == "100"
        return httpx.Response(200, json={
            "count": 1012, "results": [{"result_type": "user"}, {"result_type": "ticket", "id": page}],
            "next_page": f"/api/v2/search?page={page + 1}",
        })

    async with fake_api(handler) as api:
        search = Collection("/api/v2/search", "results", "search")
        handle = None
        for page in range(1, 11):
            result = await api.collection(search, query="status:open", limit=100, page_token=handle)
            assert result["items"] == [{"result_type": "ticket", "id": page}]
            handle = result["next_page_token"]
        assert handle is None and result["search_limit_reached"] is True
        assert pages == list(range(1, 11))


@pytest.mark.parametrize("status", [302, 403, 404, 422, 503])
async def test_http_errors_never_echo_response(status: int, caplog: pytest.LogCaptureFixture) -> None:
    async def sleep(_: float) -> None:
        pass

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "sample.zendesk.com"
        if req.method == "POST":
            return token()
        return httpx.Response(status, headers={"Location": "https://external.example"}, json={
            "error": "sensitive-query demo-client-secret demo-access-token",
        })

    async with fake_api(handler, sleep=sleep) as api:
        with caplog.at_level("INFO", logger="zendesk_mcp"):
            with pytest.raises(ZendeskError, match=f"HTTP {status}") as failure:
                await api.health()
    for value in ("sensitive-query", "demo-client-secret", "demo-access-token"):
        assert value not in str(failure.value)
        assert value not in caplog.text


async def test_oauth_failure_is_safe_and_not_cached() -> None:
    attempts = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        assert req.method == "POST"
        attempts += 1
        if attempts == 1:
            return httpx.Response(400, json={"error": "demo-client-secret"})
        return token()

    async with fake_api(handler) as api:
        with pytest.raises(ZendeskError, match="OAuth recusado") as failure:
            await api.oauth.get()
        assert "demo-client-secret" not in str(failure.value)
        assert (await api.oauth.get()).value == "demo-access-token"
    assert attempts == 2


async def test_timeouts_and_malformed_success() -> None:
    attempts = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if req.method == "POST":
            return token()
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("demo-access-token", request=req)
        return httpx.Response(200, content=b"not-json demo-access-token")

    async with fake_api(handler) as api:
        with pytest.raises(ZendeskError, match="Tempo limite"):
            await api.health()
        with pytest.raises(ZendeskError, match="JSON inválido"):
            await api.health()
