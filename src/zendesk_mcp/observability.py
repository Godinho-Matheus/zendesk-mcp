from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter


@dataclass(slots=True)
class Metrics:
    started: float
    requests: int = 0
    http_seconds: float = 0
    status: int | None = None
    cache_hits: int = 0
    cache_misses: int = 0
    cache_oversize: int = 0
    oauth_requests: int = 0
    metadata_requests: int = 0
    protected: tuple[str, ...] = field(default=(), repr=False)

    def protect(self, credentials: tuple[str, ...]) -> None:
        self.protected = tuple(sorted(set(self.protected).union(credentials), key=len, reverse=True))

    def snapshot(self) -> dict[str, int | float]:
        result = {
            "duration_ms": round((perf_counter() - self.started) * 1000, 2),
            "request_count": self.requests,
            "oauth_request_count": self.oauth_requests,
            "api_request_count": self.requests - self.oauth_requests,
            "metadata_request_count": self.metadata_requests,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "cache_oversize": self.cache_oversize,
        }
        if self.requests:
            result["http_duration_ms"] = round(self.http_seconds * 1000, 2)
        if self.status is not None:
            result["http_status"] = self.status
        return result


active_metrics: ContextVar[Metrics | None] = ContextVar("zendesk_tool_metrics", default=None)
