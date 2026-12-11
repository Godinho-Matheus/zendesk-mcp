from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

READ_SCOPES = frozenset({
    "read", "tickets:read", "users:read", "organizations:read",
    "groups:read", "account_settings:read", "ticket_views:read",
    "side_conversations:read",
})


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Settings:
    subdomain: str
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    grant_type: str = "client_credentials"
    expires_in: int = 3600
    scope: str = "read side_conversations:read"
    timeout: float = 15
    connect_timeout: float = 5
    max_retries: int = 2
    max_retry_wait: float = 15
    cache_ttl: float = 60
    cache_entries: int = 64

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", self.subdomain):
            raise ConfigurationError("ZENDESK_SUBDOMAIN deve conter somente o subdomínio Zendesk.")
        for name, value in (("CLIENT_ID", self.client_id), ("CLIENT_SECRET", self.client_secret)):
            if not value.strip() or value.strip().lower().startswith("secret://"):
                raise ConfigurationError(f"ZENDESK_{name} ausente ou referência ao vault não resolvida.")
        if self.grant_type != "client_credentials":
            raise ConfigurationError("ZENDESK_GRANT_TYPE deve ser client_credentials.")
        if not 300 <= self.expires_in <= 172800:
            raise ConfigurationError("ZENDESK_TOKEN_EXPIRES_IN deve estar entre 300 e 172800.")
        scopes = set(self.scope.split())
        if not scopes or not scopes <= READ_SCOPES:
            raise ConfigurationError("ZENDESK_SCOPE deve conter somente escopos de leitura suportados.")
        object.__setattr__(self, "scope", " ".join(dict.fromkeys(self.scope.split())))
        for name, value, minimum in (
            ("TIMEOUT_SECONDS", self.timeout, 0.1),
            ("CONNECT_TIMEOUT_SECONDS", self.connect_timeout, 0.1),
            ("MAX_RETRY_WAIT_SECONDS", self.max_retry_wait, 0),
            ("CACHE_TTL_SECONDS", self.cache_ttl, 0),
        ):
            if not math.isfinite(value) or not minimum <= value <= 300:
                raise ConfigurationError(f"ZENDESK_{name} fora do intervalo permitido.")
        if not 0 <= self.max_retries <= 5:
            raise ConfigurationError("ZENDESK_MAX_RETRIES deve estar entre 0 e 5.")
        if not 0 <= self.cache_entries <= 256:
            raise ConfigurationError("ZENDESK_CACHE_MAX_ENTRIES deve estar entre 0 e 256.")

    @property
    def host(self) -> str:
        return f"{self.subdomain}.zendesk.com"

    @classmethod
    def load(cls, dotenv_path: Path | None = Path(".env")) -> Settings:
        try:
            local = (dotenv_values(dotenv_path, interpolate=False, encoding="utf-8-sig")
                     if dotenv_path is not None else {})
        except (OSError, UnicodeError):
            raise ConfigurationError("Falha ao ler o arquivo .env.") from None

        def get(name: str, fallback: str = "") -> str:
            key = f"ZENDESK_{name}"
            return os.environ.get(key, local.get(key) or fallback)

        def number(name: str, fallback: str, kind: type[int] | type[float]) -> int | float:
            try:
                return kind(get(name, fallback))
            except ValueError:
                raise ConfigurationError(f"ZENDESK_{name} deve ser numérico.") from None

        return cls(
            subdomain=get("SUBDOMAIN").strip().lower(),
            client_id=get("CLIENT_ID"),
            client_secret=get("CLIENT_SECRET"),
            grant_type=get("GRANT_TYPE", "client_credentials").strip(),
            expires_in=int(number("TOKEN_EXPIRES_IN", "3600", int)),
            scope=get("SCOPE", "read side_conversations:read"),
            timeout=float(number("TIMEOUT_SECONDS", "15", float)),
            connect_timeout=float(number("CONNECT_TIMEOUT_SECONDS", "5", float)),
            max_retries=int(number("MAX_RETRIES", "2", int)),
            max_retry_wait=float(number("MAX_RETRY_WAIT_SECONDS", "15", float)),
            cache_ttl=float(number("CACHE_TTL_SECONDS", "60", float)),
            cache_entries=int(number("CACHE_MAX_ENTRIES", "64", int)),
        )
