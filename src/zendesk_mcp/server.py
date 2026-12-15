from __future__ import annotations

from collections.abc import Awaitable
from importlib.metadata import PackageNotFoundError, version
from time import perf_counter
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import NotFoundError, ValidationError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools.base import ToolResult
from mcp.types import CallToolRequestParams, ToolAnnotations
from pydantic import Field, ValidationError as PydanticValidationError

from .api import DATA_NOTICE, Collection, ZendeskAPI
from .detection.scan import ScanService
from .logging import event
from .observability import Metrics, active_metrics
from .payload import MAX_WIRE_BYTES, MAX_WIRE_CHARS, Detail, encoded_size, json_line, redact
from .transport import JsonObject, ZendeskError

PositiveID = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=100)]
PageToken = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{32}$")]
SideID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Query = Annotated[str, Field(min_length=1, max_length=1000)]
FieldIDs = Annotated[list[PositiveID], Field(min_length=1, max_length=100)]
TextOffset = Annotated[int, Field(strict=True, ge=0, le=10000000)]
SearchMode = Literal["search", "export"]
FieldName = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9]{0,79}$")]
FieldNames = Annotated[list[FieldName], Field(min_length=1, max_length=30)]
PathKey = Annotated[str, Field(min_length=1, max_length=128)]
Path = Annotated[list[PathKey | TextOffset], Field(max_length=32)]
READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True,
)

try:
    SERVER_VERSION = version("zendesk-mcp")
except PackageNotFoundError:
    SERVER_VERSION = None


def response(payload: JsonObject, metrics: Metrics, error: ZendeskError | None = None) -> ToolResult:
    result = {"success": error is None, "truncated": False, "warnings": [], **payload, **metrics.snapshot()}
    if error is not None:
        result["error"] = {"code": error.code, "message": str(error)}
        if error.status is not None:
            result["http_status"] = error.status
    if SERVER_VERSION is not None:
        result["server_version"] = SERVER_VERSION
    for key in ("requested_fields", "missing_fields", "omitted_fields"):
        if key in result:
            result[key] = redact(result[key], metrics.protected)
    result.update(response_size_chars=0, response_size_bytes=0)
    while True:
        line = json_line(result)
        chars, size = len(line), len(line.encode("utf-8"))
        if (chars, size) == (result["response_size_chars"], result["response_size_bytes"]):
            break
        result.update(response_size_chars=chars, response_size_bytes=size)
    envelope = {"content": [{"type": "text", "text": line}], "structuredContent": result}
    if encoded_size(envelope) + 256 > MAX_WIRE_CHARS or len(json_line(envelope).encode()) + 256 > MAX_WIRE_BYTES:
        return response(
            {"truncated": True, "warnings": ["response_budget_exceeded"]}, metrics,
            ZendeskError("Use um limite menor ou selecione menos campos.", code="response_budget_exceeded"),
        )
    return ToolResult(content=line, structured_content=result, is_error=error is not None)


class SafeToolErrors(Middleware):
    async def on_call_tool(
        self, context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        started = perf_counter()
        try:
            return await call_next(context)
        except (ValidationError, PydanticValidationError):
            error = ZendeskError("Argumentos inválidos. Confira os tipos e limites da ferramenta.",
                                 code="invalid_arguments")
        except NotFoundError:
            error = ZendeskError("Ferramenta desconhecida.", code="unknown_tool")
        return response({}, Metrics(started), error)


async def call(result: Awaitable[JsonObject]) -> ToolResult:
    metrics = Metrics(perf_counter())
    token = active_metrics.set(metrics)
    try:
        return response(await result, metrics)
    except ZendeskError as exc:
        return response({}, metrics, exc)
    except Exception:
        event("tool_internal_error")
        return response({}, metrics, ZendeskError("Falha interna na ferramenta Zendesk.", code="internal_error"))
    finally:
        active_metrics.reset(token)


def create_server(api: ZendeskAPI, *, scanner: ScanService | None = None) -> FastMCP:
    server = FastMCP(
        "zendesk-mcp", instructions=DATA_NOTICE, mask_error_details=True,
        middleware=[SafeToolErrors()], version=SERVER_VERSION,
    )
    scanner = scanner or ScanService(api)

    @server.tool(annotations=READ_ONLY)
    async def search_tickets(
        query: Query, page_token: PageToken | None = None, *,
        limit: PageSize | None = None, detail_level: Detail = "summary",
        search_mode: SearchMode = "search",
    ) -> ToolResult:
        """Busca chamados. Use export para percorrer pesquisas extensas por cursor."""
        path = "/api/v2/search/export" if search_mode == "export" else "/api/v2/search"
        return await call(api.collection(
            Collection(path, "results", search_mode), query=query, page_token=page_token,
            limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_ticket(
        ticket_id: PositiveID, *, detail_level: Detail = "standard",
        custom_field_ids: FieldIDs | None = None, description_offset: TextOffset = 0,
        fields: FieldNames | None = None, field_path: Path | None = None,
        field_offset: TextOffset = 0, field_limit: PageSize = 10,
    ) -> ToolResult:
        """Lê um chamado. Use fields para projetar campos e field_path para ler um trecho de um valor."""
        return await call(api.show("ticket", f"/api/v2/tickets/{ticket_id}", detail_level,
                                   field_ids=custom_field_ids, description_offset=description_offset,
                                   fields=fields, field_path=field_path, field_offset=field_offset,
                                   field_limit=field_limit))

    @server.tool(annotations=READ_ONLY)
    async def get_ticket_custom_fields(
        ticket_id: PositiveID, *, field_ids: FieldIDs | None = None, resolve_names: bool = False,
        limit: PageSize | None = None, page_token: PageToken | None = None,
        detail_level: Detail = "summary", value_offset: TextOffset = 0,
        value_path: Path | None = None, field_offset: TextOffset = 0, field_limit: PageSize = 10,
    ) -> ToolResult:
        """Lê valores de campos personalizados do chamado. Pode consultar títulos dos campos por ID."""
        return await call(api.collection(
            Collection(f"/api/v2/tickets/{ticket_id}", "custom", "custom"),
            limit=limit, page_token=page_token, detail=detail_level,
            field_ids=field_ids, resolve_names=resolve_names, value_offset=value_offset,
            value_path=value_path, field_offset=field_offset, field_limit=field_limit,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_ticket_comments(
        ticket_id: PositiveID, page_size: PageSize | None = None, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary", body_offset: TextOffset = 0,
    ) -> ToolResult:
        """Lista comentários e notas permitidos. Use standard para ler o texto."""
        return await call(api.collection(
            Collection(f"/api/v2/tickets/{ticket_id}/comments", "comments"),
            page_size=page_size, page_token=page_token, limit=limit, detail=detail_level,
            body_offset=body_offset,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_ticket_audits(
        ticket_id: PositiveID, page_size: PageSize | None = None, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista registros de auditoria de um chamado. Use standard para incluir eventos."""
        return await call(api.collection(
            Collection(f"/api/v2/tickets/{ticket_id}/audits", "audits"),
            page_size=page_size, page_token=page_token, limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_side_conversations(
        ticket_id: PositiveID, page_token: PageToken | None = None, *,
        limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista conversas paralelas de um chamado, quando o recurso está disponível."""
        return await call(api.collection(
            Collection(f"/api/v2/tickets/{ticket_id}/side_conversations", "side_conversations", "links"),
            page_token=page_token, limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_side_conversation_events(
        ticket_id: PositiveID, side_conversation_id: SideID, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista eventos de uma conversa paralela. Use standard para incluir a mensagem."""
        path = f"/api/v2/tickets/{ticket_id}/side_conversations/{side_conversation_id}/events"
        return await call(api.collection(
            Collection(path, "events", "links"), page_token=page_token, limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_user(user_id: PositiveID, *, detail_level: Detail = "standard") -> ToolResult:
        """Lê um usuário por ID."""
        return await call(api.show("user", f"/api/v2/users/{user_id}", detail_level))

    @server.tool(annotations=READ_ONLY)
    async def get_organization(
        organization_id: PositiveID, *, detail_level: Detail = "standard",
    ) -> ToolResult:
        """Lê uma organização por ID."""
        return await call(api.show("organization", f"/api/v2/organizations/{organization_id}", detail_level))

    @server.tool(annotations=READ_ONLY)
    async def get_groups(
        page_size: PageSize | None = None, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista grupos visíveis ao usuário OAuth."""
        return await call(api.collection(
            Collection("/api/v2/groups", "groups"), page_size=page_size, page_token=page_token,
            limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_ticket_fields(
        page_size: PageSize | None = None, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista metadados dos campos padrão e personalizados de chamados."""
        return await call(api.collection(
            Collection("/api/v2/ticket_fields", "ticket_fields"),
            page_size=page_size, page_token=page_token, limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def get_views(
        page_size: PageSize | None = None, page_token: PageToken | None = None,
        *, limit: PageSize | None = None, detail_level: Detail = "summary",
    ) -> ToolResult:
        """Lista visualizações compartilhadas e pessoais visíveis ao usuário OAuth."""
        return await call(api.collection(
            Collection("/api/v2/views", "views"), page_size=page_size, page_token=page_token,
            limit=limit, detail=detail_level,
        ))

    @server.tool(annotations=READ_ONLY)
    async def health_check() -> ToolResult:
        """Verifica conectividade, OAuth e leitura da lista de grupos sem usar o cache de dados."""
        return await call(api.health())

    @server.tool(annotations=READ_ONLY)
    async def scan_ticket_patterns(
        *,
        start_at: Annotated[str, Field(max_length=40)] | None = None,
        end_at: Annotated[str, Field(max_length=40)] | None = None,
        rule_profile: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")] | None = None,
        baseline_start_at: Annotated[str, Field(max_length=40)] | None = None,
        baseline_end_at: Annotated[str, Field(max_length=40)] | None = None,
        resume_token: PageToken | None = None,
        candidate_offset: Annotated[int, Field(strict=True, ge=0, le=30000)] | None = None,
    ) -> ToolResult:
        """Analisa tickets criados na janela, ou retoma a coleta e pagina candidatos consolidados."""
        return await call(scanner.scan(
            start_at, end_at, rule_profile, baseline_start_at, baseline_end_at, resume_token, candidate_offset,
        ))

    return server
