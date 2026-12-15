from __future__ import annotations

import asyncio
import hashlib
import math
import os
import sqlite3
from dataclasses import dataclass
from hmac import digest
from itertools import groupby
from pathlib import Path
from time import monotonic

from ..api import DATA_NOTICE, RepeatedPage, ZendeskAPI
from ..payload import json_line
from ..transport import Transport, ZendeskError, active_request_budget
from .engine import Profile, detect, iso, normalize, timestamp
from .profiles import PROFILES, profile_identity
from .state import ScanStateError, ScanStore

DAY = 86400
SLICE_SECONDS = 6 * 3600
PAGE_SIZE = 100
REPLY_BYTES = 6000
MAX_REPLY_CANDIDATES = 12
RENDER_RESERVE = 1.0


@dataclass(frozen=True, slots=True)
class Limits:
    seconds: float = 20
    pages: int = 20
    requests: int = 25
    retries: int = 2
    rows_per_call: int = 2000
    rows_total: int = 30000
    window_days: int = 7
    interval: float = 0.75

    @classmethod
    def load(cls) -> Limits:
        defaults = cls()
        bounds = {
            "seconds": (3, 45), "pages": (1, 40), "requests": (2, 50), "retries": (0, 4),
            "rows_per_call": (100, 4000), "rows_total": (100, 30000), "window_days": (1, 31),
            "interval": (0.75, 10),
        }
        values = {}
        for field, (minimum, maximum) in bounds.items():
            default = getattr(defaults, field)
            raw = os.environ.get(f"ZENDESK_SCAN_{field.upper()}", str(default))
            try:
                value = int(raw) if field not in {"seconds", "interval"} else float(raw)
                if not math.isfinite(value) or not minimum <= value <= maximum:
                    raise ValueError
            except (ValueError, OverflowError):
                raise ZendeskError("Limites da varredura inválidos.", code="invalid_scan_configuration") from None
            values[field] = value
        return cls(**values)


class Budget:
    def __init__(self, limits: Limits, store: ScanStore, http: Transport) -> None:
        self.limits = limits
        self.store = store
        self.http = http
        self.deadline = monotonic() + limits.seconds - RENDER_RESERVE
        self.requests = 0
        self.retries = 0
        self.uncommitted_rows = 0

    def remaining(self) -> float:
        return self.deadline - monotonic()

    async def before_attempt(self, retry: bool) -> None:
        if self.requests >= self.limits.requests or (retry and self.retries >= self.limits.retries):
            raise ZendeskError("Orçamento de requisições atingido.", code="request_limit")
        while self.remaining() > 0:
            delay = self.store.pace(self.http.settings.host, self.http.wall_clock(), self.limits.interval)
            if not delay:
                self.requests += 1
                self.retries += retry
                return
            if delay >= self.remaining():
                break
            await self.http.sleep(delay)
        raise ZendeskError("A espera excede o prazo da chamada.", code="deadline")

    def after_response(self, status: int, delay: float) -> None:
        self.store.pace(self.http.settings.host, self.http.wall_clock(),
                        max(self.limits.interval, delay), defer=True)

    def allows_retry(self, delay: float) -> bool:
        return (delay < self.remaining() and self.requests < self.limits.requests
                and self.retries < self.limits.retries)


def _default_store() -> ScanStore:
    local = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_STATE_HOME")
    fallback = Path.home() / ("AppData/Local" if os.name == "nt" else ".local/state")
    return ScanStore((Path(local) if local else fallback) / "zendesk-mcp" / "scans.sqlite3")


def _window(start: str, end: str, limits: Limits) -> tuple[float, float]:
    try:
        lower = timestamp(start).timestamp()
        upper = timestamp(end).timestamp()
        valid = lower < upper and upper - lower <= limits.window_days * DAY
        # Bounds align with Zendesk's documented timestamp precision.
        valid = valid and lower.is_integer() and upper.is_integer()
    except (ValueError, OverflowError, OSError):
        valid = False
    if not valid:
        raise ZendeskError("Use uma janela crescente com fuso e precisão de segundos, dentro do limite.",
                           code="invalid_scan_window")
    return lower, upper


def _slices(kind: str, start: float, end: float) -> list[tuple[str, float, float]]:
    return [(kind, float(left), min(left + SLICE_SECONDS, end))
            for left in range(int(start), int(end), SLICE_SECONDS)]


def _coverage(rows: list[sqlite3.Row], counts: dict, reason: str, resets: int) -> dict:
    def status(row: sqlite3.Row) -> str:
        return ("pending", "complete", "invalid_records")[row["status"]]

    merged = []
    ranges = {}
    for kind, slices in groupby(rows, key=lambda row: row["kind"]):
        series = list(slices)
        committed_until = series[0]["start"]
        for row in series:
            if row["status"] != 1:
                break
            committed_until = row["end"]
        unique, unclassified = counts.get(kind, (0, 0))
        received = sum(row["received"] for row in series)
        invalid = sum(row["invalid"] for row in series)
        outside = sum(row["outside"] for row in series)
        ranges[kind] = {
            "start_at": iso(series[0]["start"]), "end_at": iso(series[-1]["end"]),
            "completed_through": iso(committed_until),
            "slices_complete": sum(row["status"] == 1 for row in series), "slices_total": len(series),
            "pages_committed": sum(row["pages"] for row in series), "received_rows": received,
            "unique_tickets": unique, "unclassified_tickets": unclassified, "invalid_rows": invalid,
            "outside_slice_rows": outside, "duplicates_removed": received - invalid - outside - unique,
        }
        for flag, states in groupby(series, key=status):
            contiguous = list(states)
            merged.append({"kind": kind, "state": flag, "start_at": iso(contiguous[0]["start"]),
                           "end_at": iso(contiguous[-1]["end"])})
    return {
        "scope": "zendesk_search_index_visible_to_oauth", "index_freshness": "unknown",
        "status": "complete" if all(row["status"] == 1 for row in rows) else "partial",
        "reason": reason, "ranges": ranges, "intervals": merged[:12],
        "intervals_omitted": max(0, len(merged) - 12), "slice_replays": resets,
    }


class ScanService:
    def __init__(self, api: ZendeskAPI, *, store: ScanStore | None = None, limits: Limits | None = None) -> None:
        self.api = api
        self.store = store or _default_store()
        self.limits = limits
        settings = api.http.settings
        identity = json_line([settings.host, settings.client_id, settings.scope])
        secret = settings.client_secret.encode()
        self.key = digest(secret, b"organization:" + identity.encode(), "sha256")
        self.context = digest(secret, b"scan-context:" + identity.encode(), "sha256").hex()

    async def scan(
        self, start_at: str | None, end_at: str | None, rule_profile: str | None,
        baseline_start_at: str | None, baseline_end_at: str | None,
        resume_token: str | None, candidate_offset: int | None,
    ) -> dict:
        limits = self.limits or Limits.load()
        intervals = []
        if resume_token is None:
            if start_at is None or end_at is None or candidate_offset is not None:
                raise ZendeskError("Informe a janela para iniciar a varredura.", code="invalid_arguments")
            rule_profile = rule_profile or "argos-v1"
            if rule_profile not in PROFILES:
                raise ZendeskError("Perfil de detecção desconhecido.", code="invalid_rule_profile")
            start, end = _window(start_at, end_at, limits)
            intervals = _slices("target", start, end)
            if baseline_start_at is not None or baseline_end_at is not None:
                reference = _window(baseline_start_at or "", baseline_end_at or "", limits)
                if reference[1] > start or reference[1] - reference[0] != end - start:
                    raise ZendeskError("A referência deve ser anterior e ter a mesma duração da janela.",
                                       code="invalid_baseline")
                intervals.extend(_slices("baseline", *reference))
        elif any(value is not None for value in (start_at, end_at, rule_profile, baseline_start_at, baseline_end_at)):
            raise ZendeskError("Use resume_token sem alterar a janela ou o perfil.", code="invalid_arguments")

        budget = Budget(limits, self.store, self.api.http)
        try:
            identity = profile_identity(PROFILES[rule_profile]) if rule_profile else None
            scan, owner, profile_id, expires = self.store.acquire(
                resume_token, self.context, identity, intervals, self.api.http.wall_clock(),
            )
            try:
                profile = PROFILES.get(profile_id.partition(":")[0])
                if profile is None or profile_identity(profile) != profile_id:
                    raise ScanStateError("invalid_rule_profile")
                rows, state = self.store.intervals(scan)
                if candidate_offset is not None and state["stop"] is None:
                    raise ScanStateError("candidates_not_ready")
                reason = state["stop"]
                if reason is None:
                    reason, terminal = await self._collect(scan, owner, rows, profile, budget)
                    rows, state = self.store.intervals(scan)
                    if terminal and budget.remaining() > 0:
                        reason = self._finish(scan, owner, profile, rows, reason)
                        state = {"stop": reason, "resets": state["resets"]}
                    elif terminal:
                        reason = "deadline"
                return self._result(scan, profile, expires, rows, state, reason, candidate_offset, budget)
            finally:
                self.store.release(scan, owner)
        except ScanStateError as exc:
            raise ZendeskError("Varredura ou resultado indisponível para essa operação.", code=exc.code) from None
        except (OSError, sqlite3.Error):
            raise ZendeskError("Armazenamento da varredura indisponível.", code="scan_storage_unavailable") from None

    async def _collect(
        self, scan: str, owner: str, rows: list[sqlite3.Row], profile: Profile, budget: Budget,
    ) -> tuple[str, bool]:
        limits = budget.limits
        total = sum(row["received"] for row in rows)
        pages = received_this_call = 0
        scope = active_request_budget.set(budget)
        try:
            for row in rows:
                if row["status"]:
                    continue
                restarted = False
                while row["status"] == 0:
                    if total >= limits.rows_total:
                        return "window_record_limit", True
                    if pages >= limits.pages:
                        return "page_limit", False
                    if received_this_call >= limits.rows_per_call:
                        return "call_record_limit", False
                    if budget.remaining() <= 0:
                        return "deadline", False
                    cursor = row["cursor"]
                    now = self.api.http.wall_clock()
                    if cursor and now >= row["cursor_until"]:
                        total -= row["received"]
                        self.store.reset_slice(scan, owner, row["n"])
                        row = self.store.interval(scan, row["n"])
                        cursor = None
                        restarted = True
                    query = f"created>={iso(row['start'])} created<{iso(row['end'])}"
                    # A cursor stays tied to the original page size and query.
                    if received_this_call + PAGE_SIZE > limits.rows_per_call:
                        return "call_record_limit", False
                    try:
                        async with asyncio.timeout(budget.remaining()):
                            records, following, raw_size = await self.api.export_page(query, PAGE_SIZE, cursor)
                    except TimeoutError:
                        return "deadline", False
                    except RepeatedPage:
                        return "cursor_cycle", True
                    except ZendeskError as exc:
                        if cursor and not restarted and exc.status in (400, 410, 422):
                            total -= row["received"]
                            self.store.reset_slice(scan, owner, row["n"])
                            row = self.store.interval(scan, row["n"])
                            restarted = True
                            continue
                        return exc.code, False
                    if raw_size > PAGE_SIZE:
                        budget.uncommitted_rows += raw_size
                        return "invalid_upstream_page_size", True
                    if total + raw_size > limits.rows_total:
                        budget.uncommitted_rows += raw_size
                        return "window_record_limit", True
                    facts, invalid, outside = [], raw_size - len(records), 0
                    for record in records:
                        try:
                            fact = normalize(record, profile, self.key)
                        except (ValueError, OverflowError, OSError):
                            invalid += 1
                            continue
                        if row["start"] <= fact.created_at < row["end"]:
                            facts.append(fact)
                        else:
                            outside += 1
                    fingerprint = hashlib.sha256(following.encode()).digest() if following else None
                    if budget.remaining() <= 0:
                        budget.uncommitted_rows += raw_size
                        return "deadline", False
                    try:
                        self.store.page(scan, owner, row["n"], facts, raw_size, invalid, outside, following,
                                        fingerprint, self.api.http.wall_clock())
                    except ScanStateError as exc:
                        if exc.code != "cursor_cycle":
                            raise
                        budget.uncommitted_rows += raw_size
                        return "cursor_cycle", True
                    total += raw_size
                    pages += 1
                    received_this_call += raw_size
                    row = self.store.interval(scan, row["n"])
            return "exhausted", True
        finally:
            active_request_budget.reset(scope)

    def _finish(self, scan: str, owner: str, profile: Profile, rows: list[sqlite3.Row], reason: str) -> str:
        facts, baseline = self.store.facts(scan)
        complete = all(row["status"] == 1 for row in rows)
        comparable = complete and any(row["kind"] == "baseline" for row in rows)
        if reason == "exhausted" and not complete:
            reason = "invalid_records"
        self.store.finish(scan, owner, reason, detect(facts, profile, baseline if comparable else None))
        return reason

    def _result(
        self, scan: str, profile: Profile, expires: float, rows: list[sqlite3.Row], state: dict,
        reason: str, offset: int | None, budget: Budget,
    ) -> dict:
        coverage = _coverage(rows, self.store.counts(scan), reason, state["resets"])
        finalized = state["stop"] is not None
        offset = offset or 0
        total, available = self.store.results(scan, offset, MAX_REPLY_CANDIDATES)
        if offset and offset >= total:
            raise ScanStateError("invalid_candidate_offset")
        body = {
            "data_notice": DATA_NOTICE, "rule_profile": profile.version, "coverage": coverage,
            "candidates": [], "candidates_provisional": finalized and coverage["status"] == "partial",
            "candidate_coverage": {"status": "pending" if not finalized else "complete", "total": total if finalized else None,
                                   "offset": offset, "returned": 0, "omitted_after_page": 0,
                                   "evidence_omitted_in_returned_candidates": 0, "next_offset": None},
            "resume_token": scan, "expires_at": iso(expires), "scan_requests": budget.requests,
            "scan_retries": budget.retries, "uncommitted_rows_this_call": budget.uncommitted_rows,
            "can_resume_collection": not finalized,
        }
        for item in available:
            body["candidates"].append(item)
            if len(json_line(body).encode()) > REPLY_BYTES - 300:
                body["candidates"].pop()
                break
        if finalized:
            returned = len(body["candidates"])
            remaining = total - offset - returned
            body["candidate_coverage"].update(
                status="partial" if offset or remaining else "complete", returned=returned,
                omitted_after_page=remaining,
                evidence_omitted_in_returned_candidates=sum(row["evidence_omitted"] for row in body["candidates"]),
                next_offset=offset + returned if remaining else None,
            )
        if finalized and not body["candidate_coverage"]["next_offset"] and not offset:
            body["resume_token"] = None
        body["truncated"] = bool(body["candidate_coverage"]["omitted_after_page"])
        return body
