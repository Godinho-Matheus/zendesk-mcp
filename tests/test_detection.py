import asyncio
import json
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from zendesk_mcp.api import ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.detection.engine import detect, normalize, signature, timestamp
from zendesk_mcp.detection.profiles import PROFILES, profile_identity
from zendesk_mcp.detection.scan import Limits, ScanService
from zendesk_mcp.detection.state import ScanStore
from zendesk_mcp.server import create_server
from zendesk_mcp.transport import Transport, ZendeskError

START = "2026-12-12T00:00:00Z"
END = "2026-12-13T00:00:00Z"
WINDOW = {"start_at": START, "end_at": END}
PROFILE = PROFILES["argos-v1"]


def row(i, title="Falha no LOGIN", *, seconds=0, org=1):
    when = datetime.fromisoformat(START) + timedelta(seconds=seconds)
    return {"id": i, "subject": title, "organization_id": org,
            "created_at": when.isoformat(), "description": "sensitive payload fake-token", "result_type": "ticket"}


@pytest.mark.parametrize(("title", "key"), [
    ("Preciso de ajuda urgente", ""),
    ("Esqueci a senha para logar", "routine:password_recovery"),
    ("Solicitação de permissão de acesso", "routine:administrative_request"),
    ("ERRO na autenticação", "known:login_error"),
    ("Erro no login e acesso negado", "known:login_denied"),
    ("Erro ao recuperar senha", "known:password_reset_error"),
    ("Indisponível na sincronização", "unknown:sync.offline"),
    ("Erro de login para Maria maria@private.org https://privado.net/s", "known:login_error"),
])
def test_controlled_signatures(title, key):
    assert signature(title, PROFILE) == key


def test_classification_uses_comparable_growth_and_cross_org_burst():
    def analyze(records, reference=None):
        compact = lambda items: [normalize(item, PROFILE, b"fake-key") for item in items]
        return detect(compact(records), PROFILE, compact(reference) if reference is not None else None)

    concentrated = [row(i + 1, seconds=i * 10, org=1 + i % 2) for i in range(8)]
    sparse = [row(i + 1, seconds=i * 3600, org=1 + i % 2) for i in range(8)]
    prior = [row(i + 100, seconds=-i * 3600) for i in range(3)]
    assert analyze(concentrated)[0]["classification"] == "incident_candidate"
    assert analyze(sparse)[0]["classification"] == "thematic_group"
    assert analyze(sparse, prior)[0]["classification"] == "operational_anomaly"
    assert analyze(sparse, [])[0]["classification"] == "thematic_group"
    single_org = [row(i + 1, org=None if i % 2 else 1) for i in range(12)]
    assert analyze(single_org)[0]["classification"] == "thematic_group"
    assert analyze(single_org)[0]["unidentified_organization_ticket_count"] == 6
    assert analyze(single_org)[0]["organization_count"] == 1
    routine = [row(i + 1, "recuperação de senha", org=i + 1) for i in range(12)]
    assert analyze(routine)[0]["classification"] == "thematic_group"


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp()

    def time(self):
        return self.now

    async def sleep(self, delay):
        self.now += delay + 0.001
        await asyncio.sleep(0)


def fixture(tmp_path, handler, *, limits=Limits(), clock=None, account="fake-id", secret="fake-secret"):
    clock = clock or FakeClock()

    async def dispatch(request):
        if request.url.path == "/oauth/tokens":
            assert request.method == "POST"
            return httpx.Response(200, json={"access_token": "fake-token", "token_type": "bearer"})
        assert request.method == "GET" and request.url.path == "/api/v2/search/export"
        assert request.headers["Authorization"] == "Bearer fake-token"
        result = handler(request)
        return await result if asyncio.iscoroutine(result) else result

    http = Transport(Settings("sample", account, secret), httpx.MockTransport(dispatch),
                     sleep=clock.sleep, wall_clock=clock.time)
    api = ZendeskAPI(http)
    scanner = ScanService(api, store=ScanStore(tmp_path / "scans.sqlite3"), limits=limits)
    return http, scanner, clock


def page(rows, cursor=None):
    return httpx.Response(200, json={"results": rows, "meta": {"has_more": cursor is not None,
                          "after_cursor": cursor}})


async def call(scanner, **args):
    return await scanner.scan(*(args.get(k) for k in (
        "start_at", "end_at", "rule_profile", "baseline_start_at", "baseline_end_at",
        "resume_token", "candidate_offset",
    )))


async def test_resume_restart_assembles_pages_and_subintervals(tmp_path):
    visits = []

    def upstream(request):
        query = request.url.params["query"]
        cursor = request.url.params.get("page[after]")
        visits.append((query, cursor))
        if query.startswith("created>=2026-12-12T00:00"):
            if cursor:
                return page([row(2), row(3, org=None)])
            return page([row(1), row(2)], "first-cursor")
        if query.startswith("created>=2026-12-12T06:00"):
            return page([row(10, seconds=21600, org=2)])
        return page([])

    # Enough close occurrences to meet the threshold only after combining both slices.
    boundary = 21600
    def records(request):
        query = request.url.params["query"]
        if query.startswith("created>=2026-12-12T00:00"):
            repeats = [row(2, seconds=boundary - 20), row(3, seconds=boundary - 15, org=1)]
            return page(repeats) if request.url.params.get("page[after]") else page(
                [row(1, seconds=boundary - 30, org=None), repeats[0]], "private-cursor"
            )
        if query.startswith("created>=2026-12-12T06:00"):
            return page([row(4, seconds=boundary, org=2), row(5, seconds=boundary + 20, org=2), row(2)])
        return upstream(request)

    http, scanner, clock = fixture(tmp_path, records, limits=replace(Limits(), pages=1))
    result = await call(scanner, **WINDOW)
    token = result["resume_token"]
    assert result["coverage"]["ranges"]["target"]["slices_complete"] == 0
    assert result["candidate_coverage"]["status"] == "pending"
    await http.close()
    http, scanner, _ = fixture(tmp_path, records, clock=clock)
    try:
        result = await call(scanner, resume_token=token)
        assert result["coverage"]["status"] == "complete"
        counts = result["coverage"]["ranges"]["target"]
        assert counts["unique_tickets"] == 5 and counts["duplicates_removed"] == 1
        assert counts["outside_slice_rows"] == 1
        assert result["candidates"][0]["classification"] == "incident_candidate"
        assert len(visits) == 2
        assert "private-cursor" not in json.dumps(result)
        raw = (tmp_path / "scans.sqlite3").read_bytes()
        for secret in (b"Falha no LOGIN", b"sensitive payload", b"fake-secret", b"fake-token"):
            assert secret not in raw
    finally:
        await http.close()


@pytest.mark.parametrize("expire", [True, False])
async def test_expired_or_rejected_cursor_replays_unfinished_slice(tmp_path, expire):
    state = {"fresh": False}
    def upstream(request):
        if request.url.params.get("page[after]"):
            assert not expire
            return httpx.Response(422, json={"error": "expired private cursor"})
        if state["fresh"]:
            return page([row(2), row(3, org=2)])
        return page([row(1)], "old-cursor")
    http, scanner, clock = fixture(tmp_path, upstream, limits=replace(Limits(), pages=1))
    end = "2026-12-12T00:30:00Z"
    try:
        first = await call(scanner, start_at=START, end_at=end)
        if expire:
            clock.now += 3400
        state["fresh"] = True
        result = await call(scanner, resume_token=first["resume_token"])
        assert result["coverage"]["status"] == "complete"
        assert result["coverage"]["slice_replays"] == 1
        assert {e["ticket_id"] for e in result["candidates"][0]["evidence"]} == {2, 3}
    finally:
        await http.close()


@pytest.mark.parametrize(("failure", "reason"), [
    ("rate", "rate_limit"), ("timeout", "timeout"), ("cycle", "cursor_cycle"),
    ("invalid", "invalid_records"), ("record_limit", "window_record_limit"),
])
async def test_partial_coverage_never_advances_checkpoint(tmp_path, failure, reason):
    def upstream(request):
        if failure == "rate":
            return httpx.Response(429, headers={"Retry-After": "100"})
        if failure == "timeout":
            raise httpx.ReadTimeout("mock timeout")
        if failure == "invalid":
            return page([row(1), {"id": 2, "created_at": "bad"}])
        return page([row(i + 1) for i in range(100)], "cycle-cursor")

    limits = replace(Limits(), rows_total=100) if failure == "record_limit" else Limits()
    http, scanner, _ = fixture(tmp_path, upstream, limits=limits)
    try:
        result = await call(scanner, start_at=START, end_at="2026-12-12T01:00:00Z")
        coverage = result["coverage"]
        assert coverage["status"] == "partial" and coverage["reason"] == reason
        assert coverage["ranges"]["target"]["completed_through"] == START
        if failure == "rate":
            resumed = await call(scanner, resume_token=result["resume_token"])
            assert resumed["scan_requests"] == 0
    finally:
        await http.close()


async def test_retries_and_request_budget_include_oauth(tmp_path):
    attempts = 0
    def upstream(_):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return page([])

    http, scanner, _ = fixture(tmp_path, upstream, limits=replace(Limits(), requests=3, retries=1))
    try:
        result = await call(scanner, **WINDOW)
        assert result["scan_requests"] == 3 and result["scan_retries"] == 1
        assert result["coverage"]["reason"] == "request_limit"
        assert result["coverage"]["ranges"]["target"]["slices_complete"] == 1
    finally:
        await http.close()


async def test_candidate_pagination_is_bounded_and_uses_no_transport(tmp_path):
    components = ["login", "relatorio", "ticket", "api", "pagamento", "sincronizacao", "anexo"]
    symptoms = ["lento", "offline", "negado", "branco"]
    subjects = [f"{a} {b}" for a in components for b in symptoms]
    records = [row(i * 2 + j + 1, title) for i, title in enumerate(subjects) for j in range(2)]
    requests = []
    def upstream(req):
        requests.append(req)
        return page(records)

    http, scanner, _ = fixture(tmp_path, upstream)
    try:
        first = await call(scanner, start_at=START, end_at="2026-12-12T01:00:00Z")
        assert first["coverage"]["status"] == "complete"
        assert first["candidate_coverage"]["total"] == 28
        assert first["candidate_coverage"]["omitted_after_page"] > 0
        result, names = first, []
        while True:
            names.extend(item["pattern_id"] for item in result["candidates"])
            offset = result["candidate_coverage"]["next_offset"]
            if offset is None:
                break
            result = await call(scanner, resume_token=first["resume_token"], candidate_offset=offset)
            assert result["scan_requests"] == 0
            assert len(json.dumps(result, ensure_ascii=False).encode()) < 6500
        assert len(set(names)) == len(names) == 28 and len(requests) == 1
    finally:
        await http.close()


async def test_atomic_lease_context_isolation_and_cancel(tmp_path):
    async def slow(_):
        entered.set()
        await asyncio.Future()

    entered = asyncio.Event()
    http, scanner, clock = fixture(tmp_path, slow)
    key = scanner.context
    token, owner, _, _ = scanner.store.acquire(None, key, profile_identity(PROFILE), [
        ("target", timestamp(START).timestamp(), timestamp(END).timestamp()),
    ], clock.now)
    scanner.store.release(token, owner)
    other_http, other, _ = fixture(tmp_path, lambda _: page([]), clock=clock, secret="other")
    task = asyncio.create_task(call(scanner, resume_token=token))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(ZendeskError, match="indisponível") as busy:
            await call(scanner, resume_token=token)
        assert busy.value.code == "scan_busy"
        with pytest.raises(ZendeskError) as rejected:
            await call(other, resume_token=token)
        assert rejected.value.code == "invalid_resume_token"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        rows, _ = scanner.store.intervals(token)
        assert rows[0]["pages"] == 0 and rows[0]["status"] == 0
        new_http, new, _ = fixture(tmp_path, lambda _: page([]), clock=clock)
        try:
            assert (await call(new, resume_token=token))["coverage"]["status"] == "complete"
        finally:
            await new_http.close()
    finally:
        if not task.done():
            task.cancel()
        await http.close()
        await other_http.close()


async def test_detection_stdio_with_mock_pages(tmp_path: Path):
    script = """
import asyncio, sys, httpx
from pathlib import Path
from zendesk_mcp.api import ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.detection.scan import ScanService
from zendesk_mcp.detection.state import ScanStore
from zendesk_mcp.server import create_server
from zendesk_mcp.transport import Transport

def fake(request):
    if request.url.path == '/oauth/tokens':
        return httpx.Response(200, json={'access_token':'stdio-fictional-token', 'token_type':'bearer'})
    assert request.url.path == '/api/v2/search/export' and request.method == 'GET'
    data = [{'id':i, 'organization_id':1+i%2, 'subject':'Erro na abertura de chamado',
             'created_at':'2026-12-12T00:01:00Z'} for i in range(1, 7)]
    return httpx.Response(200, json={'results': data, 'meta': {'has_more':False}})

async def main():
    http = Transport(Settings('sample', 'stdio-fictional-id', 'stdio-fictional-secret'), httpx.MockTransport(fake))
    api = ZendeskAPI(http)
    try:
        await create_server(api, scanner=ScanService(api, store=ScanStore(Path(sys.argv[1])))).run_async(
            transport='stdio', show_banner=False)
    finally:
        await http.close()
asyncio.run(main())
"""
    transport = StdioTransport(command=sys.executable, args=["-c", script, str(tmp_path / "stdio.sqlite3")])
    async with Client(transport, timeout=15) as client:
        assert len(await client.list_tools()) == 14
        result = await client.call_tool("scan_ticket_patterns", {**WINDOW, "end_at": "2026-12-12T01:00:00Z"})
        body = result.structured_content
        assert body["success"] and body["coverage"]["status"] == "complete"
        assert body["candidates"][0]["classification"] == "incident_candidate"
        assert "stdio-fictional" not in json.dumps(body)


async def test_comparable_baseline_collected_and_applied(tmp_path):
    def upstream(request):
        prior = "created>=2026-12-11" in request.url.params["query"]
        count = 3 if prior else 8
        records = [row((100 if prior else 0) + i, seconds=(-86400 if prior else 0) + i * 900)
                   for i in range(1, count + 1)]
        return page(records)

    http, scanner, _ = fixture(tmp_path, upstream)
    try:
        args = {
            "start_at": START, "end_at": "2026-12-12T03:00:00Z",
            "baseline_start_at": "2026-12-11T00:00:00Z", "baseline_end_at": "2026-12-11T03:00:00Z",
        }
        result = await call(scanner, **args)
        assert result["coverage"]["ranges"]["baseline"]["unique_tickets"] == 3
        assert result["candidates"][0]["classification"] == "operational_anomaly"
        assert result["candidates"][0]["baseline_ticket_count"] == 3
        with pytest.raises(ZendeskError) as invalid:
            await call(scanner, **{**args, "baseline_end_at": "2026-12-11T03:00:01Z"})
        assert invalid.value.code == "invalid_baseline"
    finally:
        await http.close()


async def test_monotonic_deadline_interrupts_waiting_page(tmp_path):
    async def hanging(_):
        await asyncio.Future()
    http, scanner, _ = fixture(tmp_path, hanging, limits=replace(Limits(), seconds=1.1))
    try:
        result = await asyncio.wait_for(call(scanner, **WINDOW), 2)
        assert result["coverage"]["reason"] == "deadline"
        assert result["coverage"]["ranges"]["target"]["pages_committed"] == 0
        assert result["can_resume_collection"]
    finally:
        await http.close()


async def test_incompatible_profile_revision_and_expired_scan(tmp_path):
    http, scanner, clock = fixture(tmp_path, lambda _: page([]))
    token, owner, _, _ = scanner.store.acquire(None, scanner.context, "argos-v1:old-profile", [
        ("target", timestamp(START).timestamp(), timestamp(END).timestamp()),
    ], clock.now)
    scanner.store.release(token, owner)
    try:
        with pytest.raises(ZendeskError) as old:
            await call(scanner, resume_token=token)
        assert old.value.code == "invalid_rule_profile"
        clock.now += 86401
        with pytest.raises(ZendeskError) as expired:
            await call(scanner, resume_token=token)
        assert expired.value.code == "invalid_resume_token"
    finally:
        await http.close()
