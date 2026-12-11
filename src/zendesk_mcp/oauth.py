from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .transport import Transport, ZendeskError, json_object, require_success


@dataclass(frozen=True, slots=True)
class AccessToken:
    value: str = field(repr=False)
    renew_at: float


class OAuth:
    def __init__(self, http: Transport, clock: Callable[[], float] = time.monotonic) -> None:
        self.http = http
        self.clock = clock
        self._token: AccessToken | None = None
        self._lock = asyncio.Lock()

    async def get(self, rejected: AccessToken | None = None) -> AccessToken:
        async with self._lock:
            if self._token is not None and self._token is not rejected:
                if self.clock() < self._token.renew_at:
                    return self._token
            self._token = None
            settings = self.http.settings
            start = self.clock()
            response = await self.http.request(
                "oauth", self.http.url("/oauth/tokens"),
                oauth_body={
                    "grant_type": settings.grant_type,
                    "client_id": settings.client_id,
                    "client_secret": settings.client_secret,
                    "expires_in": settings.expires_in,
                    "scope": settings.scope,
                },
            )
            require_success(response, oauth=True)
            body = json_object(response)
            value = body.get("access_token")
            kind = body.get("token_type")
            duration = body.get("expires_in", settings.expires_in)
            returned_scope = body.get("scope")
            if (
                not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value)
                or not isinstance(kind, str) or kind.lower() != "bearer"
                or type(duration) is not int or duration <= 0
                or (returned_scope is not None and (
                    not isinstance(returned_scope, str)
                    or not set(returned_scope.split()) <= set(settings.scope.split())
                ))
            ):
                raise ZendeskError("Resposta OAuth inválida ou com escopos inesperados.")
            lifetime = min(duration, settings.expires_in)
            if self.clock() >= start + lifetime:
                raise ZendeskError("Token OAuth expirou antes de poder ser utilizado.")
            self._token = AccessToken(value, start + lifetime - min(30, lifetime / 10))
            return self._token

    async def invalidate(self, rejected: AccessToken) -> None:
        async with self._lock:
            if self._token is rejected:
                self._token = None
