from __future__ import annotations

import asyncio
import json
from importlib.metadata import version

import httpx
from fastmcp import Client

from zendesk_mcp.api import ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.server import create_server
from zendesk_mcp.transport import Transport


async def main() -> None:
    package = version("zendesk-mcp")
    ticket = {
        "id": 1, "result_type": "ticket", "subject": "Falha de exemplo",
        "status": "open", "priority": "high", "description": "Descrição operacional. " * 180,
        "organization_id": 3, "requester_id": 2,
        "custom_fields": [{"id": i, "value": "x" * 1200} for i in range(1, 51)],
    }
    transferred = 0
    reads = 0

    def mock(request: httpx.Request) -> httpx.Response:
        nonlocal transferred, reads
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "mock-token", "token_type": "bearer"})
        if request.url.path.endswith("/search"):
            size = int(request.url.params["per_page"])
            payload = {"results": [{**ticket, "id": item + 1} for item in range(size)], "count": 100}
        else:
            payload = {"ticket": ticket}
        response = httpx.Response(200, json=payload)
        transferred += len(response.content)
        reads += 1
        return response

    http = Transport(Settings("example", "mock-client", "mock-secret"), httpx.MockTransport(mock))
    try:
        options = {} if package == "0.1.0" else {"limit": 5}
        async with Client(create_server(ZendeskAPI(http))) as client:
            for tool, params in (
                ("search_tickets", {"query": "status:open", **options}),
                ("get_ticket", {"ticket_id": 1}),
            ):
                transferred = reads = 0
                result = await client.call_tool(tool, params)
                payload = result.structured_content
                encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                print({"version": package, "tool": tool, "records": len(payload.get("items", [None])),
                       "http_reads": reads, "upstream_bytes": transferred,
                       "response_bytes": len(encoded.encode())})
    finally:
        await http.close()


if __name__ == "__main__":
    asyncio.run(main())
