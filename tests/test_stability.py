import json
from importlib.metadata import version

import httpx
import pytest

from test_operational import BEARER, SECRET, fake


async def test_offset_deduplicates_during_concurrent_inserts_and_reports_cap() -> None:
    pages = []

    def read(req: httpx.Request) -> httpx.Response:
        page = int(req.url.params["page"])
        pages.append(page)
        assert req.url.params["sort_by"] == "created_at"
        assert req.url.params["sort_order"] == "desc"
        assert req.url.params["query"] == "type:ticket status:open group:operations"
        assert req.url.params["per_page"] == "5"
        ids = [5, 4, 3, 2, 1] if page == 1 else [3, 2, 1, 8, 7]
        return httpx.Response(200, json={
            "count": 2750, "next_page": f"/api/v2/search?page={page + 1}",
            "results": [{"id": number, "result_type": "ticket"} for number in ids],
        })

    async with fake(read) as (client, _):
        args = {"query": "status:open group:operations", "limit": 5}
        first = (await client.call_tool("search_tickets", args)).structured_content
        assert first["search_limit_exceeded"] and not first["search_limit_reached"]
        assert first["total_matches"] == 2750 and first["pagination_strategy"] == "search_offset"
        token = first["next_page_token"]
        tampered = ("a" if token[0] != "a" else "b") + token[1:]
        for changed in (
            {"page_token": tampered},
            {"page_token": token, "query": "status:closed"},
            {"page_token": token, "search_mode": "export"},
        ):
            error = await client.call_tool("search_tickets", {**args, **changed}, raise_on_error=False)
            assert error.is_error and error.structured_content["request_count"] == 0
        last = (await client.call_tool("search_tickets", {**args, "page_token": token})).structured_content
        assert [item["id"] for item in last["items"]] == [8, 7]
        assert last["duplicate_count"] == 3 and last["has_more"]
        assert last["request_count"] == 1
    assert pages == [1, 2]


async def test_export_cursor_passes_1000_without_total_and_never_changes_query() -> None:
    pages = []

    def read(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/v2/search/export"
        assert req.url.params["filter[type]"] == "ticket"
        assert req.url.params["query"] == "status:open priority:high"
        assert req.url.params["page[size]"] == "100"
        assert "sort_by" not in req.url.params
        page = int(req.url.params.get("page[after]", "0"))
        pages.append(page)
        ids = list(range(page * 100 + 1, page * 100 + 101))
        if page == 2:
            ids[0] = 200  # Previously returned, even though the upstream uses a cursor.
        meta = {"has_more": page < 10, "after_cursor": str(page + 1)}
        return httpx.Response(200, json={
            "count": 999999, "meta": meta, "results": [{"id": row, "subject": "Exemplo"} for row in ids],
            "links": {"next": f"/api/v2/search/export?query=changed&page[after]={page + 1}&page[size]=1"},
        })

    async with fake(read) as (client, _):
        token = None
        returned = []
        duplicates = 0
        for _ in range(11):
            data = (await client.call_tool("search_tickets", {
                "query": "status:open priority:high", "search_mode": "export", "limit": 100,
                "page_token": token,
            })).structured_content
            assert "total_matches" not in data and "reported_count" not in data
            assert data["pagination_strategy"] == "search_export_cursor"
            assert data["returned_count"] <= 100
            returned.extend(item["id"] for item in data["items"])
            duplicates += data["duplicate_count"]
            token = data["next_page_token"]
        assert data["has_more"] is False and token is None
    assert duplicates == 1
    assert len(returned) == len(set(returned)) == 1099
    assert pages == list(range(11))


@pytest.mark.parametrize("link", [
    "https://outside.example/api/v2/search/export?page[after]=two",
    "/api/v2/tickets?page[after]=two",
])
async def test_export_rejects_bad_continuation_origins(link: str) -> None:
    def read(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/v2/search/export"
        return httpx.Response(200, json={
            "results": [{"id": 1}], "meta": {"has_more": True, "after_cursor": "two"},
            "links": {"next": link},
        })

    async with fake(read) as (client, _):
        error = await client.call_tool("search_tickets", {
            "query": "x", "search_mode": "export",
        }, raise_on_error=False)
        assert error.is_error and error.structured_content["api_request_count"] == 1
        assert "rota permitida" in error.structured_content["error"]["message"]


@pytest.mark.parametrize("different", [False, True])
async def test_only_exact_aliases_are_normalized(different: bool) -> None:
    canonical = [{"id": 1, "value": False, "additional": "valid"}]
    # False and 0 compare equal in Python, but they are distinct JSON values.
    legacy = [{"id": 1, "value": 0, "additional": "valid"}] if different else canonical

    def read(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ticket": {
            "id": 2, "description": "Operação", "fields": legacy, "custom_fields": canonical,
        }})

    async with fake(read) as (client, _):
        full = (await client.call_tool("get_ticket", {"ticket_id": 2, "detail_level": "full"})).structured_content
        assert full["data"]["custom_fields"] == canonical
        if different:
            assert full["data"]["fields"] == legacy
            assert type(full["data"]["fields"][0]["value"]) is int
        else:
            assert "fields" not in full["data"]
            assert "duplicate_ticket_fields_normalized" in full["warnings"]
        standard = (await client.call_tool("get_ticket", {"ticket_id": 2})).structured_content
        assert standard["data"] == {"id": 2, "description": "Operação"}
        explicit = (await client.call_tool("get_ticket", {
            "ticket_id": 2, "fields": ["fields", "missing", "id"],
        })).structured_content
        assert explicit["data"] == {"fields": legacy, "id": 2}
        assert explicit["requested_fields"] == ["fields", "missing", "id"]
        assert explicit["missing_fields"] == ["missing"]


async def test_custom_field_report_distinguishes_null_missing_and_budget() -> None:
    ids = list(range(1, 25))
    fields = [{"id": 1, "value": None}, {"id": 2, "value": False}, {"id": 3, "value": 0},
              {"id": 4, "value": [False, 0]}, {"id": 5},
              *({"id": key, "value": "x" * 1300} for key in range(6, 24))]

    def read(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ticket": {"id": 2, "custom_fields": fields}})

    async with fake(read) as (client, _):
        value = (await client.call_tool("get_ticket", {
            "ticket_id": 2, "custom_field_ids": ids,
        })).structured_content
        report = value["custom_field_status"]
        assert report["requested_ids"] == ids
        assert report["found_ids"] == ids[:-1]
        assert report["no_value_ids"] == [1, 5]
        assert report["missing_ids"] == [24]
        assert report["omitted_by_budget_ids"]
        assert [row["value"] for row in value["data"]["custom_fields"][:3]] == [False, 0, [False, 0]]

        page = (await client.call_tool("get_ticket_custom_fields", {
            "ticket_id": 2, "field_ids": ids, "limit": 24,
        })).structured_content
        assert page["custom_field_status"]["omitted_by_budget_ids"]
        assert page["custom_field_status"]["no_value_ids"] == [1, 5]
        assert page["has_more"]
        explicit_null = (await client.call_tool("get_ticket_custom_fields", {
            "ticket_id": 2, "field_ids": [1], "detail_level": "full",
        })).structured_content
        assert explicit_null["items"] == [{"id": 1, "value": None}]


async def test_field_recovery_and_exact_response_sizes() -> None:
    description = "Ação 🔥\\\n" * 1400

    def read(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ticket": {
            "id": 2, "subject": "Falha", "description": description,
            "via": {"source": {"extra": [description, {"safe": "dados", "client_secret": SECRET}]}},
            "custom_fields": [{"id": 20, "value": [description, {"safe": 2}]}],
            "access_token": BEARER,
        }})

    async with fake(read) as (client, _):
        full = (await client.call_tool("get_ticket", {"ticket_id": 2, "detail_level": "full"})).structured_content
        assert "via" in full["omitted_fields"] and "description" in full["omitted_fields"]
        path = ["via", "source", "extra"]
        raw = await client.call_tool("get_ticket", {"ticket_id": 2, "field_path": path, "field_limit": 1})
        assert raw.structured_content["data"] == [{"key": 0, "select_child": True}]
        assert raw.structured_content["next_field_offset"] == 1
        combined = ""
        offset = 0
        while offset is not None:
            result = await client.call_tool("get_ticket", {
                "ticket_id": 2, "field_path": [*path, 0], "field_offset": offset,
            })
            payload = result.structured_content
            line = result.content[0].text
            assert json.loads(line) == payload
            assert payload["response_size_chars"] == len(line)
            assert payload["response_size_bytes"] == len(line.encode("utf-8"))
            assert payload["response_size_bytes"] > payload["response_size_chars"]
            assert payload["server_version"] == version("zendesk-mcp")
            assert payload["pagination_strategy"] == "field_offset"
            combined += payload["data"]
            offset = payload["next_field_offset"]
        assert combined == description
        value = (await client.call_tool("get_ticket_custom_fields", {
            "ticket_id": 2, "field_ids": [20], "value_path": [1, "safe"],
        })).structured_content
        assert value["data"] == 2
        credential = await client.call_tool("get_ticket", {
            "ticket_id": 2, "field_path": ["access_token"],
        }, raise_on_error=False)
        assert credential.is_error and credential.structured_content["error"]["code"] == "field_not_found"
        assert all(item not in str(raw.structured_content) + str(credential.structured_content) for item in (BEARER, SECRET))


async def test_cache_hit_can_coexist_with_oauth_and_two_attempts() -> None:
    calls = []
    seconds = 0.0

    def read(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith("show_many"):
            assert req.url.params["ids"] == "2,3"
            return httpx.Response(200, json={"ticket_fields": [
                {"id": 2, "title": "Dois"}, {"id": 3, "title": "Três"},
            ]})
        return httpx.Response(200, json={"ticket": {"custom_fields": [
            {"id": 3, "value": True}, {"id": 2, "value": "um"},
        ]}})

    async with fake(read) as (client, api):
        api.oauth.clock = lambda: seconds
        api._cache.clock = lambda: 0
        args = {"ticket_id": 2, "field_ids": [3, 2], "resolve_names": True}
        cold = (await client.call_tool("get_ticket_custom_fields", args)).structured_content
        hot = (await client.call_tool("get_ticket_custom_fields", {**args, "field_ids": [2, 3]})).structured_content
        seconds = 3601
        renewed = (await client.call_tool("get_ticket_custom_fields", args)).structured_content
    assert (cold["request_count"], cold["oauth_request_count"], cold["metadata_request_count"]) == (3, 1, 1)
    assert (hot["request_count"], hot["oauth_request_count"], hot["metadata_request_count"]) == (1, 0, 0)
    assert (renewed["request_count"], renewed["oauth_request_count"], renewed["metadata_request_count"]) == (2, 1, 0)
    assert hot["cache_hits"] == renewed["cache_hits"] == 1
    assert cold["cache_misses"] == 1 and hot["cache_misses"] == 0
    assert calls.count("/api/v2/ticket_fields/show_many") == 1
    assert calls.count("/api/v2/tickets/2") == 3


async def test_forbidden_differs_from_empty_and_health_has_package_version() -> None:
    calls = []

    def read(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if "/tickets/2/" in req.url.path:
            return httpx.Response(403, json={"error": "private"})
        if req.url.path == "/api/v2/groups":
            return httpx.Response(200, json={"groups": []})
        return httpx.Response(200, json={"side_conversations": []})

    async with fake(read) as (client, _):
        denied = await client.call_tool("get_side_conversations", {"ticket_id": 2}, raise_on_error=False)
        assert denied.is_error and denied.structured_content["error"]["code"] == "forbidden"
        empty = (await client.call_tool("get_side_conversations", {"ticket_id": 3})).structured_content
        assert empty["success"] and empty["http_status"] == 200 and empty["items"] == []
        health = (await client.call_tool("health_check", {})).structured_content
        assert health["server_version"] == version("zendesk-mcp")
        assert health["http_status"] == 200
    assert calls == ["/api/v2/tickets/2/side_conversations", "/api/v2/tickets/3/side_conversations",
                     "/api/v2/groups"]
