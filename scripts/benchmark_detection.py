"""Compara a revisão 0.2.1 com a árvore local usando apenas HTTP simulado."""

import argparse
import asyncio
import importlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import tracemalloc
import types
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import httpx
from fastmcp import Client

ROOT = Path(__file__).resolve().parents[1]
VOLUMES = (100, 1000, 5000, 10000, 13000)
EPOCH = datetime(2026, 12, 12, tzinfo=timezone.utc)
EXPECTED = {"known:login_error", "unknown:sync.offline", "synthetic:unsupported_symptom"}
COMPONENTS = ("relatorio", "chamado", "api", "pagamento", "anexo", "sincronizacao")
SYMPTOMS = ("lento", "branco", "negado", "offline", "erro")


def when(i):
    return (EPOCH + timedelta(seconds=i * 2)).isoformat().replace("+00:00", "Z")


def tickets(size):
    for i in range(size):
        group = i % 20
        if group in (0, 1):
            title, org = "Falha de login ao autenticar", 1 + i // 20 % 3
        elif group in (2, 3):
            title, org = "Sincronização indisponível", 1 + i // 20 % 3
        elif group == 4:
            # Positive label intentionally uses a symptom outside the controlled vocabulary.
            title, org = "Tela violeta após executar o processo", 1 + i // 20 % 3
        elif group in (5, 6, 7):
            title, org = "Solicitação de recuperação de senha", None
        else:
            variant = (i * 31 + i // 20) % (len(COMPONENTS) * len(SYMPTOMS))
            component, symptom = divmod(variant, len(SYMPTOMS))
            title, org = f"{COMPONENTS[component]} {SYMPTOMS[symptom]}", 42
            if (component, symptom) == (5, 3):
                title = "Revisão administrativa"
        yield {"id": i + 1, "created_at": when(i), "updated_at": when(i),
               "subject": f"{title} protocolo {i:05d} do atendimento de suporte",
               "organization_id": org, "result_type": "ticket", "status": "open", "priority": "normal",
               "group_id": 2, "type": "question", "description": "Conteúdo sintético que não deve sair do lote."}


class Upstream:
    def __init__(self, records):
        self.records = records
        self.keys = [row["created_at"] for row in records]
        self.now = EPOCH.timestamp()
        self.requests = 0
        self.retries = 0
        self.reject_once = True

    async def sleep(self, amount):
        self.now += amount + .001

    def __call__(self, request):
        self.requests += 1
        if request.url.path == "/oauth/tokens":
            return httpx.Response(200, json={"access_token": "mock-bearer", "token_type": "bearer"})
        assert request.method == "GET" and request.url.path == "/api/v2/search/export"
        if self.reject_once:
            self.reject_once = False
            self.retries += 1
            return httpx.Response(429, headers={"Retry-After": "1"})
        params = request.url.params
        lower, upper = params["query"].split()
        start = bisect_left(self.keys, lower.removeprefix("created>="))
        end = bisect_left(self.keys, upper.removeprefix("created<"))
        offset = int(params.get("page[after]", start))
        stop = min(offset + int(params["page[size]"]), end)
        return httpx.Response(200, json={
            "results": self.records[offset:stop],
            "meta": {"has_more": stop < end, "after_cursor": str(stop) if stop < end else None},
        })


def score_legacy(records):
    # Run the same detector outside the v0.2.1 server, after collecting its exported items.
    package = types.ModuleType("bench_rules")
    package.__path__ = [str(ROOT / "src/zendesk_mcp/detection")]
    sys.modules[package.__name__] = package
    engine = importlib.import_module("bench_rules.engine")
    profiles = importlib.import_module("bench_rules.profiles")
    profile = profiles.PROFILES["argos-v1"]
    return engine.detect([engine.normalize(row, profile, b"bench") for row in records], profile)


async def measure(mode, size):
    from zendesk_mcp.api import ZendeskAPI
    from zendesk_mcp.config import Settings
    from zendesk_mcp.server import create_server
    from zendesk_mcp.transport import Transport

    logging.disable(logging.CRITICAL)
    upstream = Upstream(list(tickets(size)))
    http = Transport(Settings("mock", "mock-client", "mock-secret"), httpx.MockTransport(upstream),
                     sleep=upstream.sleep, wall_clock=lambda: upstream.now)
    api = ZendeskAPI(http)
    with tempfile.TemporaryDirectory() as directory:
        if mode == "legacy":
            server = create_server(api)
        else:
            from zendesk_mcp.detection.scan import Limits, ScanService
            from zendesk_mcp.detection.state import ScanStore
            limits = (Limits(seconds=45, pages=180, requests=190, rows_per_call=18000)
                      if mode == "single" else Limits())
            server = create_server(api, scanner=ScanService(
                api, store=ScanStore(Path(directory) / "mock.sqlite3"), limits=limits,
            ))
        rpc_calls = collected_bytes = peak_reply = 0
        candidates, items = [], []
        omitted = 0
        try:
            async with Client(server, timeout=60) as client:
                tracemalloc.start()
                started = perf_counter()

                async def invoke(name, args):
                    nonlocal rpc_calls, collected_bytes, peak_reply
                    response = await client.call_tool(name, args)
                    size = len(json.dumps({"content": [x.model_dump(exclude_none=True) for x in response.content],
                                          "structuredContent": response.structured_content},
                                          ensure_ascii=False, separators=(",", ":")).encode())
                    rpc_calls += 1
                    collected_bytes += size
                    peak_reply = max(peak_reply, size)
                    return response.structured_content

                if mode == "legacy":
                    args = {"query": f"created>={when(0)} created<{when(size)}",
                            "search_mode": "export", "limit": 100}
                    while True:
                        result = await invoke("search_tickets", args)
                        items.extend(result["items"])
                        if not result["has_more"]:
                            break
                        args["page_token"] = result["next_page_token"]
                    counted = len({row["id"] for row in items})
                    coverage = "complete" if counted == size else "partial"
                    _, high = tracemalloc.get_traced_memory()
                    elapsed = perf_counter() - started
                    tracemalloc.stop()
                    candidates = score_legacy(items)
                else:
                    args = {"start_at": when(0), "end_at": when(size)}
                    while True:
                        result = await invoke("scan_ticket_patterns", args)
                        if not result["can_resume_collection"]:
                            break
                        assert rpc_calls < 100, result["coverage"]
                        args = {"resume_token": result["resume_token"]}
                    counted = result["coverage"]["ranges"]["target"]["unique_tickets"]
                    coverage = result["coverage"]["status"]
                    token = result["resume_token"]
                    omitted = result["candidate_coverage"]["omitted_after_page"]
                    candidates.extend(result["candidates"])
                    while result["candidate_coverage"]["next_offset"] is not None:
                        result = await invoke("scan_ticket_patterns", {
                            "resume_token": token, "candidate_offset": result["candidate_coverage"]["next_offset"],
                        })
                        candidates.extend(result["candidates"])
                    _, high = tracemalloc.get_traced_memory()
                    elapsed = perf_counter() - started
                    tracemalloc.stop()
        finally:
            await http.close()
    incidents = {r["pattern_id"] for r in candidates if r["classification"] == "incident_candidate"}
    return {
        "tickets": counted, "mcp": rpc_calls, "http": upstream.requests, "retries": upstream.retries,
        "seconds": round(elapsed, 3), "peak_python_bytes": high, "max_reply_bytes": peak_reply,
        "total_reply_bytes": collected_bytes, "groups": len(candidates), "initial_omitted": omitted,
        "incident_candidates": len(incidents), "false_positive": sorted(incidents - EXPECTED),
        "false_negative": sorted(EXPECTED - incidents), "coverage": coverage,
        "candidate_results": candidates,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="9560574")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=("legacy", "batch", "single"))
    parser.add_argument("--volume", type=int, choices=VOLUMES)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(asyncio.run(measure(args.worker, args.volume))))
        return
    results = []
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        archive = temp / "baseline.zip"
        subprocess.run(["git", "archive", "--format=zip", f"--output={archive}", args.baseline, "src"],
                       cwd=ROOT, check=True)
        with ZipFile(archive) as zipped:
            zipped.extractall(temp)
        for volume in VOLUMES:
            runs = {}
            for mode in ("legacy", "batch", "single"):
                env = {k: v for k, v in os.environ.items() if not k.startswith("ZENDESK_")}
                env["PYTHONPATH"] = str((temp if mode == "legacy" else ROOT) / "src")
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                proc = subprocess.run([sys.executable, __file__, "--worker", mode, "--volume", str(volume)],
                                      cwd=temp, env=env, capture_output=True, text=True, check=True)
                runs[mode] = json.loads(proc.stdout)
            consistent = runs["batch"]["candidate_results"] == runs["single"]["candidate_results"]
            assert consistent and all(run["coverage"] == "complete" and run["tickets"] == volume
                                      for run in runs.values())
            for run in runs.values():
                del run["candidate_results"]
            result = {"volume": volume, "consistent_single_vs_resume": consistent, **runs}
            results.append(result)
            print(json.dumps(result), flush=True)
    if args.output:
        args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
