import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from fastmcp import Client

from zendesk_mcp.api import ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.payload import MAX_WIRE_BYTES, MAX_WIRE_CHARS
from zendesk_mcp.server import create_server
from zendesk_mcp.transport import Transport

SECRET = "fictional-client-secret"
BEARER = "fictional-bearer-token"


@asynccontextmanager
async def fake(handler: Callable[[httpx.Request], httpx.Response]) -> AsyncIterator[tuple[Client, ZendeskAPI]]:
    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/tokens":
            assert json.loads(request.content)["client_secret"] == SECRET
            return httpx.Response(200, json={"access_token": BEARER, "token_type": "bearer"})
        assert request.headers["Authorization"] == f"Bearer {BEARER}"
        return handler(request)

    async def skip_wait(_: float) -> None:
        pass

    transport = Transport(
        Settings("sample", "fictional-client-id", SECRET, scope="read", cache_entries=2, cache_ttl=20),
        httpx.MockTransport(upstream), sleep=skip_wait,
    )
    api = ZendeskAPI(transport)
    try:
        async with Client(create_server(api)) as client:
            yield client, api
    finally:
        await transport.close()


async def test_search_limit_and_continuation() -> None:
    pages = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        pages.append(page)
        assert request.url.params["per_page"] == "5"
        assert request.url.params["query"] == "type:ticket status:open"
        records = [{"id": item, "result_type": "ticket", "subject": "teste",
                    "description": "large" * 1000, "custom_fields": [{"id": 4, "value": "value"}]}
                   for item in range((page - 1) * 5, page * 5)]
        return httpx.Response(200, json={
            "results": records, "count": 10, "next_page": "/api/v2/search?page=2" if page == 1 else None,
        })

    async with fake(handler) as (client, _):
        args = {"query": "status:open", "limit": 5}
        first = (await client.call_tool("search_tickets", args)).structured_content
        assert first["returned_count"] == len(first["items"]) == 5
        assert first["total_matches"] == 10 and first["has_more"] is True
        assert first["request_count"] == 2 and first["http_status"] == 200
        assert 0 <= first["http_duration_ms"] <= first["duration_ms"]
        assert first["detail_level"] == "summary"
        assert all("description" not in item and "custom_fields" not in item for item in first["items"])
        continuation = {"page_token": first["next_page_token"], "query": "status:open"}
        invalid = await client.call_tool("search_tickets", {**continuation, "limit": 4}, raise_on_error=False)
        assert invalid.is_error and invalid.structured_content["request_count"] == 0
        last = (await client.call_tool("search_tickets", continuation)).structured_content
        assert last["returned_count"] == 5 and last["has_more"] is False
        assert last["request_count"] == 1
    assert pages == [1, 2]


async def test_search_stops_at_native_cap_with_non_divisor_limit() -> None:
    pages = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        pages.append(page)
        assert request.url.params["per_page"] == "99"
        records = [{"id": index, "result_type": "ticket"}
                   for index in range((page - 1) * 99 + 1, page * 99 + 1)]
        return httpx.Response(200, json={
            "results": records, "count": 1100, "next_page": f"/api/v2/search?page={page + 1}",
        })

    async with fake(handler) as (client, _):
        handle = None
        count = 0
        for _ in range(11):
            result = (await client.call_tool("search_tickets", {
                "query": "status:open", "limit": 99, "page_token": handle,
            })).structured_content
            handle = result["next_page_token"]
            count += result["returned_count"]
        assert count == 1000 and result["total_matches"] == 1100
        assert result["items"][-1]["id"] == 1000
        assert result["search_limit_reached"] and not handle
    assert pages == list(range(1, 12))


@pytest.mark.parametrize("limit", [0, -1, 101, True, "5"])
async def test_invalid_limit_is_safe(limit: object) -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        pytest.fail("Argumento inválido acionou o Zendesk.")

    async with fake(unexpected) as (client, _):
        result = await client.call_tool("get_groups", {"limit": limit}, raise_on_error=False)
    assert result.is_error and result.structured_content["error"]["code"] == "invalid_arguments"
    assert result.structured_content["request_count"] == 0


async def test_standard_full_and_custom_fields() -> None:
    requests = []
    long_value = "Valor segmentado " * 350
    fields = [
        {"id": 1, "value": None}, {"id": 2, "value": False}, {"id": 3, "value": 0},
        {"id": 4, "value": ["opcao"]}, {"id": 5, "value": []}, {"id": 6, "value": long_value},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/show_many"):
            assert request.url.params["ids"] == "2,3,4"
            return httpx.Response(200, json={"ticket_fields": [{"id": i, "title": f"Campo {i}"} for i in (2, 3, 4)]})
        return httpx.Response(200, json={"ticket": {
            "id": 21, "subject": "Exemplo", "description": f"Descrição {SECRET} {BEARER}",
            "status": "pending", "requester_id": 7, "custom_fields": fields,
            "access_token": BEARER, "unprojected": True,
        }})

    async with fake(handler) as (client, _):
        args = {"ticket_id": 21}
        standard = (await client.call_tool("get_ticket", args)).structured_content
        assert standard["data"]["status"] == "pending"
        assert standard["data"]["requester_id"] == 7
        assert standard["data"]["description"].startswith("Descrição ")
        assert "custom_fields" not in standard["data"]
        selected = (await client.call_tool("get_ticket", {**args, "custom_field_ids": [1, 2, 3]})).structured_content
        assert selected["data"]["custom_fields"] == fields[1:3]
        full = (await client.call_tool("get_ticket", {**args, "detail_level": "full"})).structured_content
        assert full["data"]["unprojected"] is True
        assert full["data"]["custom_fields"][0]["value"] is None
        assert SECRET not in str(full) and BEARER not in str(full) and "access_token" not in str(full)
        custom = (await client.call_tool("get_ticket_custom_fields", {
            **args, "field_ids": [1, 2, 3, 4, 5], "resolve_names": True,
        })).structured_content
        assert [item["name"] for item in custom["items"]] == ["Campo 2", "Campo 3", "Campo 4"]
        assert [item["value"] for item in custom["items"]] == [False, 0, ["opcao"]]
        assert custom["request_count"] == 2
        args["field_ids"] = [6]
        initial = (await client.call_tool("get_ticket_custom_fields", args)).structured_content
        offset = initial["next_value_offset"]
        following = (await client.call_tool("get_ticket_custom_fields", {
            **args, "value_offset": offset,
        })).structured_content
        assert initial["items"][0]["value"] + following["items"][0]["value"] == long_value[:following["next_value_offset"]]
    assert len([req for req in requests if not req.url.path.endswith("/show_many")]) == 6


async def test_large_full_responses_and_local_split_keep_valid_mcp_json() -> None:
    request_sizes = []
    long_text = ('🔥á"\\\n' * 1800)

    def handler(request: httpx.Request) -> httpx.Response:
        request_sizes.append(request.url.params["page[size]"])
        return httpx.Response(200, json={"comments": [
            {"id": i, "body": long_text, "html_body": long_text, "extra": long_text}
            for i in range(1, 7)
        ], "meta": {"has_more": False}})

    async with fake(handler) as (client, _):
        pages = []
        handle = None
        while True:
            result = await client.call_tool("get_ticket_comments", {
                "ticket_id": 1, "limit": 6, "detail_level": "full", "page_token": handle,
            })
            payload = result.structured_content
            text = result.content[0].text
            assert json.loads(text) == payload
            envelope = json.dumps({"content": [{"type": "text", "text": text}],
                                   "structuredContent": payload})
            assert len(envelope) <= MAX_WIRE_CHARS and len(envelope.encode()) <= MAX_WIRE_BYTES
            assert payload["truncated"] is True and "text_shortened" in payload["warnings"]
            pages.extend(item["id"] for item in payload["items"])
            handle = payload["next_page_token"]
            if not handle:
                break
            assert len(pages) < 6
        assert pages == [1, 2, 3, 4, 5, 6]
        initial = (await client.call_tool("get_ticket_comments", {
            "ticket_id": 1, "limit": 1, "detail_level": "standard",
        })).structured_content
        follow = (await client.call_tool("get_ticket_comments", {
            "ticket_id": 1, "limit": 1, "detail_level": "standard",
            "body_offset": initial["next_body_offset"],
        })).structured_content
        assert initial["items"][0]["body"] + follow["items"][0]["body"] == long_text[:follow["next_body_offset"]]
    assert request_sizes.count("6") > 1


@pytest.mark.parametrize("status,code,attempts", [
    (400, "invalid_parameters", 1), (401, "authentication", 2), (403, "forbidden", 1),
    (404, "not_found", 1), (429, "rate_limit", 3), (503, "service_unavailable", 3),
])
async def test_safe_http_errors_and_isolation(
    status: int, code: str, attempts: int, caplog: pytest.LogCaptureFixture,
) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/groups":
            return httpx.Response(200, json={"groups": []})
        calls.append(request.url.path)
        return httpx.Response(status, json={"error": f"private {SECRET} {BEARER}"})

    with caplog.at_level(logging.INFO, logger="zendesk_mcp"):
        async with fake(handler) as (client, _):
            error = await client.call_tool("get_side_conversations", {"ticket_id": 21}, raise_on_error=False)
            payload = error.structured_content
            assert error.is_error and payload["success"] is False
            assert payload["http_status"] == status and payload["error"]["code"] == code
            assert payload["request_count"] == attempts + (2 if status == 401 else 1)
            assert "items" not in payload
            assert (await client.call_tool("health_check", {})).structured_content["success"] is True
    assert len(calls) == attempts
    for sensitive in ("private", SECRET, BEARER):
        assert sensitive not in str(payload) and sensitive not in caplog.text


async def test_cache_hit_expiry_eviction_and_fresh_tickets() -> None:
    now = 0
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        hits.append(path)
        resource = path.split("/")[3]
        body = {"groups": [], "views": [], "user": {"id": 1}, "ticket": {"id": 1}}
        key = {"users": "user", "tickets": "ticket"}.get(resource, resource)
        return httpx.Response(200, json={key: body[key]})

    async with fake(handler) as (client, api):
        api._cache.clock = lambda: now
        for tool, args in [("get_groups", {}), ("get_groups", {})]:
            cached = (await client.call_tool(tool, args)).structured_content
        assert cached["cache_hits"] == 1 and cached["request_count"] == 0
        assert "http_status" not in cached and "http_duration_ms" not in cached
        now = 21
        await client.call_tool("get_groups", {})
        await client.call_tool("get_views", {})
        await client.call_tool("get_user", {"user_id": 1})
        await client.call_tool("get_groups", {})
        for _ in range(2):
            await client.call_tool("get_ticket", {"ticket_id": 1})
    assert hits.count("/api/v2/groups") == 3
    assert hits.count("/api/v2/tickets/1") == 2
