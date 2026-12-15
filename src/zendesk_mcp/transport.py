from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

import httpx

from .config import Settings
from .logging import event
from .observability import active_metrics

JsonObject = dict[str, Any]
MAX_UPSTREAM_BYTES = 16 * 1024 * 1024


class RequestBudget(Protocol):
    async def before_attempt(self, retry: bool) -> None: ...

    def after_response(self, status: int, delay: float) -> None: ...

    def allows_retry(self, delay: float) -> bool: ...


active_request_budget: ContextVar[RequestBudget | None] = ContextVar("zendesk_request_budget", default=None)


class ZendeskError(Exception):
    def __init__(self, message: str, status: int | None = None, *, code: str = "zendesk_error") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def json_object(response: httpx.Response) -> JsonObject:
    try:
        value = response.json()
    except (ValueError, UnicodeError, RecursionError):
        raise ZendeskError("Zendesk retornou JSON inválido.") from None
    if not isinstance(value, dict):
        raise ZendeskError("Zendesk retornou um formato inesperado.")
    return value


def retry_after(value: str | None, now: float) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0, when.timestamp() - now)
        except (ValueError, TypeError, OverflowError, OSError):
            return None


class Transport:
    def __init__(
        self,
        settings: Settings,
        http_transport: httpx.AsyncBaseTransport | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.sleep = sleep
        self.wall_clock = wall_clock
        self.origin = httpx.URL(f"https://{settings.host}")
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.timeout, connect=settings.connect_timeout),
            follow_redirects=False,
            trust_env=False,
            transport=http_transport,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        )

    async def _receive(
        self, method: str, url: httpx.URL, headers: dict[str, str], oauth_body: JsonObject | None,
    ) -> httpx.Response:
        async with self.client.stream(method, url, headers=headers, json=oauth_body) as response:
            status = response.status_code
            if not 200 <= status < 300:
                # Error handling uses status and Retry-After only.
                return httpx.Response(status, headers=response.headers)

            content = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                if len(content) + len(chunk) > MAX_UPSTREAM_BYTES:
                    raise ZendeskError(
                        "Resposta do Zendesk excede o limite de leitura. Reduza o tamanho da página quando possível.",
                        status, code="upstream_response_too_large",
                    )
                content.extend(chunk)
            return httpx.Response(status, content=bytes(content))

    def url(self, path: str, params: dict[str, int | str] | None = None) -> httpx.URL:
        url = self.origin.copy_with(path=path)
        return url.copy_merge_params(params) if params else url

    def continuation(self, link: str, expected_path: str) -> httpx.URL:
        try:
            url = self.origin.join(link)
        except (httpx.InvalidURL, ValueError):
            raise ZendeskError("Link de paginação inválido.") from None
        if (
            url.scheme != "https" or url.host != self.settings.host
            or url.port not in (None, 443) or url.userinfo or url.fragment
            or url.raw_path.split(b"?", 1)[0] not in (
                expected_path.encode("ascii"), f"{expected_path}.json".encode("ascii")
            )
        ):
            raise ZendeskError("Link de paginação fora da rota permitida.")
        return url

    async def request(
        self, operation: str, url: httpx.URL, *,
        token: str | None = None, oauth_body: JsonObject | None = None,
    ) -> httpx.Response:
        if (
            url.scheme != "https" or url.host != self.settings.host
            or url.port not in (None, 443) or url.userinfo or url.fragment
            or (oauth_body is not None and url != self.url("/oauth/tokens"))
            or (oauth_body is None and not url.path.startswith("/api/v2/"))
        ):
            raise ZendeskError("Destino HTTP fora da origem permitida.")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        method = "POST" if oauth_body is not None else "GET"
        budget = active_request_budget.get()
        for attempt in range(self.settings.max_retries + 1):
            if budget is not None:
                await budget.before_attempt(attempt > 0)
            metrics = active_metrics.get()
            started = time.perf_counter()
            if metrics is not None:
                metrics.requests += 1
                metrics.oauth_requests += oauth_body is not None
                metrics.metadata_requests += operation == "ticket_field_names"
                metrics.status = None
            try:
                response = await self._receive(method, url, headers, oauth_body)
            except httpx.TimeoutException:
                raise ZendeskError("Tempo limite ao acessar o Zendesk.", code="timeout") from None
            except (httpx.RequestError, httpx.InvalidURL, ValueError):
                raise ZendeskError("Falha de comunicação com o Zendesk.", code="network_error") from None
            finally:
                elapsed = time.perf_counter() - started
                if metrics is not None:
                    metrics.http_seconds += elapsed
            status = response.status_code
            if metrics is not None:
                metrics.status = status
            event("zendesk_http", operation=operation, status=status, attempt=attempt + 1,
                  duration_ms=round(elapsed * 1000, 2))
            retryable = status == 429 or (method == "GET" and status in (500, 502, 503, 504))
            if budget is not None and status == 429:
                rate_delay = retry_after(response.headers.get("Retry-After"), self.wall_clock())
                budget.after_response(status, 2 ** attempt if rate_delay is None else rate_delay)
            if not retryable or attempt == self.settings.max_retries:
                return response
            delay = retry_after(response.headers.get("Retry-After"), self.wall_clock())
            if delay is None:
                delay = 2 ** attempt
            if delay > self.settings.max_retry_wait or (budget is not None and not budget.allows_retry(delay)):
                return response
            event("zendesk_retry", operation=operation, status=status, wait_seconds=delay)
            await self.sleep(delay)
        raise AssertionError("Retry loop exhausted")

    async def close(self) -> None:
        await self.client.aclose()


def require_success(response: httpx.Response, *, oauth: bool = False) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    if status == 429:
        message = "Limite de requisições do Zendesk atingido. Tente novamente mais tarde."
    elif oauth and status in (400, 401, 403):
        message = "OAuth recusado. Confira cliente confidencial, credenciais e escopos."
    else:
        message = {
            400: "Parâmetros recusados pelo Zendesk.",
            401: "Zendesk recusou a autenticação.",
            403: "Acesso insuficiente. Confira o escopo e as permissões do usuário OAuth.",
            404: "Recurso indisponível. Confira o ID e os recursos habilitados na conta.",
            422: "Zendesk não conseguiu processar a consulta ou o limite de paginação foi atingido.",
            500: "Zendesk temporariamente indisponível.",
            502: "Zendesk temporariamente indisponível.",
            503: "Zendesk temporariamente indisponível.",
            504: "Zendesk temporariamente indisponível.",
        }.get(status, "O Zendesk retornou um erro HTTP.")
    code = {
        400: "invalid_parameters", 401: "authentication", 403: "forbidden",
        404: "not_found", 422: "unprocessable", 429: "rate_limit",
    }.get(status, "service_unavailable" if status >= 500 else "upstream_http_error")
    if oauth and status in (400, 401, 403):
        code = "oauth_rejected"
    raise ZendeskError(f"{message} (HTTP {status})", status, code=code)
