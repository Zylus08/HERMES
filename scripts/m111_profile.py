"""Measure authenticated NEXUS views against the same fictional SQLite snapshots."""

import argparse
import cProfile
import json
import os
import platform
import pstats
import sqlite3
import threading
import time
from collections import Counter
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

import psutil
from fastapi.testclient import TestClient

from hermes.axon import Review
from hermes.nexus import create_app
from m11_workload import SITE, TOKEN, ResourceSampler, action, bytes_on_disk, make_service, measurements, source, unlock


SIZES = (100, 500, 1000, 1600, 5000)
PLAN_SQL = {
    "applications": "SELECT id,batch,canonical,url,permission,level,state,reason,digest FROM applicant_jobs "
                    "WHERE (? IS NULL OR batch=?) AND (? IS NULL OR id=?) ORDER BY rowid",
    "job_lookup": "SELECT checklist,draft FROM applicant_jobs WHERE id=?",
    "latest_events": "SELECT app,MAX(occurred) FROM applicant_events GROUP BY app",
    "list_projection": "SELECT j.id,j.checklist,(SELECT occurred FROM applicant_events WHERE app=j.id "
                       "ORDER BY occurred DESC LIMIT 1) FROM applicant_jobs j WHERE j.state=? ORDER BY j.rowid DESC",
    "opportunity_search": "SELECT o.*,s.meta,s.created,j.level,j.state FROM axon_opportunities o JOIN axon_sources s ON s.id=o.source "
                          "LEFT JOIN applicant_jobs j ON j.id=o.application WHERE (? IS NULL OR o.route=?) "
                          "AND (NOT ? OR o.review IS NULL) ORDER BY s.created DESC,o.source_position",
}
ARGS = {"applications": (None, None, None, None), "job_lookup": ("fixture",),
        "list_projection": ("APPLICATION_PREPARED",),
        "latest_events": (), "opportunity_search": (None, None, False)}


def seed(directory, maximum):
    path = directory / "workload-build.sqlite3"
    service = make_service(path)
    count = 0
    for size in SIZES:
        if size > maximum:
            break
        for start in range(count, size, 25):
            rows = [service.axon.stage(source(index + 40_000))["opportunities"][0]["proposal"]
                    for index in range(start, min(start + 25, size))]
            service.axon.commit([Review(id=row["id"]) for row in rows])
        target = directory / f"workload-{size}.sqlite3"
        with closing(sqlite3.connect(path)) as reader, closing(sqlite3.connect(target)) as destination:
            reader.backup(destination)
            for table in ("applicant_jobs", "axon_opportunities"):
                actual = destination.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                if actual != size:
                    raise RuntimeError(f"{table} has {actual} records, expected {size}")
        print(f"Prepared fictional {size}-record snapshot", flush=True)
        count = size


def instrument(app, target, profile):
    endpoint = next(route for route in app.routes if route.path == target).dependant
    original = endpoint.call

    def profiled(*args, **kwargs):
        return profile.runcall(original, *args, **kwargs)

    endpoint.call = profiled
    return lambda: setattr(endpoint, "call", original)


def sql_plans(database):
    with closing(sqlite3.connect(database)) as db:
        return {name: [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + statement, ARGS[name])]
                for name, statement in PLAN_SQL.items()}


def query(client, endpoint, index):
    response = client.get(endpoint, params={"query": "engineer", "offset": (index % 12) * 10})
    response.raise_for_status()
    return response


def profile_request(app, client, endpoint):
    profiler = cProfile.Profile()
    disconnect = instrument(app, endpoint, profiler)
    original_connect = sqlite3.connect
    statements = Counter()
    connections = 0

    def connect(*args, **kwargs):
        nonlocal connections
        db = original_connect(*args, **kwargs)
        connections += 1
        db.set_trace_callback(lambda sql: statements.update([sql.split(None, 1)[0].upper()]))
        return db

    try:
        with patch("sqlite3.connect", side_effect=connect):
            start = time.perf_counter()
            row = query(client, endpoint, 0)
            wall = time.perf_counter() - start
    finally:
        disconnect()
    stats = pstats.Stats(profiler)
    functions = sorted(((Path(file).name, line, name, calls, round(own * 1000, 3), round(total * 1000, 3))
                        for (file, line, name), (_, calls, own, total, _) in stats.stats.items()
                        if "hermes" in file or name in {"<method 'execute' of 'sqlite3.Connection' objects>",
                                                       "<built-in method _sqlite3.connect>", "loads"}),
                       key=lambda row: -row[-1])
    return {"wall_ms": round(1000 * wall, 3), "endpoint_profiled_ms": round(1000 * stats.total_tt, 3),
            "connections": connections, "statements": dict(statements), "returned_rows": len(row.json()["items"]),
            "matching_rows": row.json()["total"], "wire_bytes": len(row.content),
            "functions": functions[:45], "function_columns": ["file", "line", "operation", "calls", "exclusive_ms", "inclusive_ms"]}


def probe(database, samples, scenario, profiles=False):
    service = make_service(database)
    app = create_app(service.store, TOKEN, services=service)
    failures = []
    counts = Counter()
    stop = threading.Event()
    endpoints = ("/api/applications", "/api/opportunities")
    with ResourceSampler() as sampler, ExitStack() as contexts:
        auxiliary = setup_auxiliary(contexts, service, scenario)
        client = contexts.enter_context(TestClient(app, base_url=SITE))
        headers = unlock(client)
        cold = {}
        for endpoint in endpoints:
            start = time.perf_counter()
            response = query(client, endpoint, 0)
            cold[endpoint] = {"elapsed_ms": round(1000 * (time.perf_counter() - start), 3),
                              "bytes": len(response.content), "matching_rows": response.json()["total"]}
        for warm in range(3):
            for endpoint in endpoints:
                query(client, endpoint, warm)

        def background():
            index = 0
            while not stop.is_set():
                try:
                    if auxiliary:
                        counts[auxiliary(index)] += 1
                    else:
                        row = action(client, headers, "intake-stage", source(60_000 + index).model_dump(mode="json"))
                        counts["stage"] += 1
                        if index % 4 == 0:
                            action(client, headers, "intake-commit", [{"id": row["opportunities"][0]["proposal"]["id"]}])
                            counts["commit"] += 1
                except Exception as error:
                    failures.append(type(error).__name__)
                index += 1
                stop.wait(.15)

        worker = threading.Thread(target=background)
        if scenario != "isolated":
            worker.start()
        try:
            timings = {endpoint: [] for endpoint in endpoints}
            start_wall = time.perf_counter()
            start_cpu = time.process_time()
            for index in range(samples):
                for endpoint in endpoints:
                    start = time.perf_counter()
                    query(client, endpoint, index)
                    timings[endpoint].append(time.perf_counter() - start)
            duration = dict(wall_seconds=time.perf_counter() - start_wall, cpu_seconds=time.process_time() - start_cpu)
        finally:
            stop.set()
            if worker.is_alive():
                worker.join()
        profile = {endpoint: profile_request(app, client, endpoint) for endpoint in endpoints} if profiles else {}
    return {"scenario": scenario, "cold": cold, "warmup_requests_per_endpoint": 3,
            "latency": {endpoint: measurements(values) for endpoint, values in timings.items()},
            "task_failures": failures, "background_operations": dict(counts), **duration,
            "database_bytes": bytes_on_disk(database), "profile": profile, "query_plans": sql_plans(database),
            "process_tree_peak_rss_bytes": sampler.peak_rss}


def setup_auxiliary(contexts, service, scenario):
    if scenario not in {"discovery", "browser-communication"}:
        return None
    if scenario == "discovery":
        from hermes.hunter import Hunter
        from m8_evaluation import api_response, enterprise, greenhouse

        employer = enterprise("fictional", "Fictional Discovery")
        hunter = Hunter(service.store, fetch=lambda _: api_response([
            greenhouse("fictional", 390001, "Infrastructure Engineer", "SQL")]))
        hunter.register(employer)

        def refresh(_):
            hunter.refresh(employer)
            return "controlled-discovery-refresh"

        return refresh

    from hermes.applicant_browser import NativeOperator
    from hermes.applicant_workflow import intake
    from hermes.gmail import Gmail
    from hermes.models import Role
    from m6_evaluation import profile
    from m47_portal import Portal
    from m7_api import MailAPI
    from test_m47 import DOCUMENT, approved
    from test_m7 import connect_test

    posting = approved("unknown", submit=False)
    document = service.store.register_resume("Fictional measurement résumé", (Role.SOFTWARE,), DOCUMENT)
    owner = profile({"name": "Fictional Measurement", "email": "measurement@example.invalid"})
    service.store.save_profile(owner.model_copy(update={"revision": 0, "resumes": (document,)}))
    service.applicant.register(posting)
    application = intake(service.applicant, [posting.posting_url])["applications"][0]["id"]
    portal = contexts.enter_context(Portal(DOCUMENT))
    mailbox = contexts.enter_context(MailAPI())
    connect_test(service.store, mailbox, "read")
    gmail = Gmail(service.store, transport=mailbox.transport)
    operator = NativeOperator(service.applicant, transport=portal.transport, visible=False)

    def overlap(index):
        if index % 2:
            operator.work(app=application)
            return "controlled-browser-preparation"
        gmail.profile()
        return "controlled-gmail-profile"

    return overlap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("seed", "probe"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sizes", type=int, choices=SIZES, nargs="+", default=SIZES)
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--scenario", choices=("isolated", "background-tasks", "discovery", "browser-communication"), default="isolated")
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if args.mode == "seed":
        seed(args.directory, max(args.sizes))
        return
    result = {"scope": "authenticated ASGI requests with fictional repeated input", "scenario": args.scenario,
              "environment": {"os": platform.platform(), "cpu": os.cpu_count(), "ram": psutil.virtual_memory().total}, "runs": {}}
    process = psutil.Process()
    with closing(sqlite3.connect(":memory:")) as scratch:
        assert scratch.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    for size in args.sizes:
        original = args.directory / f"workload-{size}.sqlite3"
        working = args.directory / f"probe-{args.scenario}-{os.getpid()}-{size}.sqlite3"
        with closing(sqlite3.connect(original)) as reader, closing(sqlite3.connect(working)) as destination:
            reader.backup(destination)
        result["runs"][size] = probe(working, args.samples, args.scenario, args.profile)
        result["rss_after_last_run_bytes"] = process.memory_info().rss
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"{size} {args.scenario}: {result['runs'][size]['latency']}", flush=True)


if __name__ == "__main__":
    main()
